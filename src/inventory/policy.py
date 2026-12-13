"""SKU segmentation and inventory policy (Output 5, Modules 1-3).

Cross-module inputs (no number re-estimated here):
* mean weekly demand and forecast-error sigma per SKU  <- Output 2 (consensus plan, ensemble RMSE)
* supplier dispatch lead time mean / sigma              <- Output 4 PO receipts (via the lane table)
* inbound transit + DC dwell mean / sigma               <- Output 6 lane model
* which supplier replenishes each SKU                   <- Output 4 risk + scorecard (blocked -> backup) and TCO

SS = Z x sqrt(LT x sigma_d^2 + mu_d^2 x sigma_LT^2); ROP = mu_d x LT + SS; Q = max(EOQ, MOQ) in case packs.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.shared.solvers import get_lp_solver, new_var, solve, value
from src.shared.stats import fill_rate, norm_ppf, safety_stock


def classify(demand: pd.DataFrame, skus: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    last52 = demand[demand.week_idx >= demand.week_idx.max() - 51]
    g = (
        last52.groupby("sku_id")
        .sales.agg(["sum", "mean", "std", lambda v: (v > 0).mean()])
        .rename(columns={"sum": "units_52w", "mean": "mean_w", "std": "std_w", "<lambda_0>": "active_weeks"})
    )
    out = skus[["sku_id", "family", "category_id", "unit_cost", "unit_price"]].merge(g, on="sku_id")
    out["revenue_52w"] = out.units_52w * out.unit_price
    out = out.sort_values("revenue_52w", ascending=False)
    out["cum_share"] = out.revenue_52w.cumsum() / out.revenue_52w.sum()
    a, b = cfg["abc_cutoffs"]
    out["abc"] = np.select([out.cum_share.shift(fill_value=0) < a, out.cum_share.shift(fill_value=0) < b], ["A", "B"], "C")
    out["cv"] = out.std_w / out.mean_w.replace(0, np.nan)
    x, y = cfg["xyz_cutoffs"]
    out["xyz"] = np.select([out.cv < x, out.cv <= y], ["X", "Y"], "Z")
    turns = out.units_52w / out.mean_w.replace(0, np.nan)
    out["fsn"] = np.select([(out.active_weeks >= 0.85) & (turns > 0), out.active_weeks >= 0.4], ["Fast", "Slow"], "Non-moving")
    out["segment"] = out.abc + out.xyz
    return out.drop(columns=["cum_share"]).reset_index(drop=True)


def choose_suppliers(skus: pd.DataFrame, risk: pd.DataFrame, tco: pd.DataFrame, contracted: set[str], switch_margin: float = 0.05) -> pd.DataFrame:
    """Replenishment routing. The primary keeps the SKU unless it is blocked by procurement (high failure
    risk, or grade D and declining), or a contracted backup is cheaper on TCO by more than the switch
    margin. A blocked backup is never chosen; an uncontracted backup is used only to escape a blocked primary."""
    blocked = set(risk[risk.blocked].supplier_id)
    t = tco.set_index("supplier_id").tco
    rows = []
    for r in skus.itertuples():
        prim, back = r.primary_supplier_id, r.backup_supplier_id
        if prim in blocked and back not in blocked:
            best, reason = back, "primary blocked (risk / grade D declining)"
        elif back not in blocked and back in contracted and t.get(back, 9.0) < (1 - switch_margin) * t.get(prim, 9.0):
            best, reason = back, f"contracted backup TCO lower by >{switch_margin:.0%}"
        elif prim in blocked:  # no unblocked source: keep supplying, but escalate the dual-sourcing gap
            best, reason = prim, "primary and backup both blocked - escalate to sourcing"
        else:
            best, reason = prim, "primary"
        rows.append(
            {
                "sku_id": r.sku_id,
                "supplier_id": best,
                "rerouted": best != r.primary_supplier_id,
                "routing_reason": reason,
                "tco_multiple": float(t.get(best, 1.0)),
            }
        )
    return pd.DataFrame(rows)


def build_policy(
    seg: pd.DataFrame, stats: pd.DataFrame, route: pd.DataFrame, lanes: pd.DataFrame, skus: pd.DataFrame, snapshot: pd.DataFrame, cfg: dict
) -> pd.DataFrame:
    p = (
        seg.merge(stats[["sku_id", "mu_weekly", "sigma_weekly", "hist_mean_weekly"]], on="sku_id")
        .merge(route, on="sku_id")
        .merge(lanes[["supplier_id", "dispatch_mean_days", "dispatch_sd_days", "lane_mean_days", "lane_sd_days"]], on="supplier_id")
        .merge(skus[["sku_id", "moq", "case_pack", "weight_kg"]], on="sku_id")
        .merge(snapshot, on="sku_id")
    )
    sl = cfg["service_levels"]
    p["service_target"] = p.abc.map(sl)
    p["z"] = norm_ppf(p.service_target.to_numpy())
    p["lt_weeks"] = (p.dispatch_mean_days + p.lane_mean_days) / 7
    p["lt_sd_weeks"] = np.sqrt(p.dispatch_sd_days**2 + p.lane_sd_days**2) / 7
    p["sigma_ltd"] = np.sqrt(p.lt_weeks * p.sigma_weekly**2 + p.mu_weekly**2 * p.lt_sd_weeks**2)
    p["ss_units"] = safety_stock(p.z.to_numpy(), p.mu_weekly.to_numpy(), p.sigma_weekly.to_numpy(), p.lt_weeks.to_numpy(), p.lt_sd_weeks.to_numpy())
    p["ss_demand_only"] = p.z * np.sqrt(p.lt_weeks) * p.sigma_weekly  # what SS would be ignoring lead-time variability
    p["rop_units"] = p.mu_weekly * p.lt_weeks + p.ss_units
    annual = 52 * p.mu_weekly
    h = cfg["holding_rate"] * p.unit_cost
    p["eoq_units"] = np.sqrt(2 * annual * cfg["ordering_cost_inr"] / np.maximum(h, 1e-9))
    q = np.maximum(p.eoq_units, p.moq)
    p["order_qty"] = np.maximum(np.ceil(q / p.case_pack) * p.case_pack, p.case_pack)
    p["order_up_to"] = p.rop_units + p.order_qty
    p["fill_rate_opt"] = fill_rate(p.z.to_numpy(), p.sigma_ltd.to_numpy(), p.order_qty.to_numpy())
    # current practice: monthly review (R = 4 weeks), order up to (cover + order) weeks of the recent average,
    # regardless of lead time or variability. Protection interval = LT + R.
    R = cfg["baseline_order_weeks"]
    p["review_weeks_base"] = R
    p["ss_base_units"] = cfg["baseline_cover_weeks"] * p.hist_mean_weekly  # the planner's notional buffer
    p["order_up_to_base"] = (cfg["baseline_cover_weeks"] + R) * p.hist_mean_weekly
    p["order_qty_base"] = np.maximum(R * p.mu_weekly, p.case_pack)  # average order per review
    sig_pi = np.sqrt((p.lt_weeks + R) * p.sigma_weekly**2 + p.mu_weekly**2 * p.lt_sd_weeks**2)
    p["sigma_pi_base"] = sig_pi
    ss_eff = p.order_up_to_base - p.mu_weekly * (p.lt_weeks + R)
    p["z_base"] = ss_eff / np.maximum(sig_pi, 1e-9)
    p["fill_rate_base"] = fill_rate(p.z_base.to_numpy(), sig_pi.to_numpy(), p.order_qty_base.to_numpy())
    # forward presentation stock at the MFC and hub for the 2-hour promise (both policies hold it)
    fwd = p.abc.map(cfg["forward_cover_weeks"]).fillna(0) * p.mu_weekly
    p["forward_units"] = fwd
    p["avg_inv_opt_units"] = p.ss_units + p.order_qty / 2 + fwd
    p["avg_inv_base_units"] = np.maximum(ss_eff, 0) + p.order_qty_base / 2 + fwd
    for c in ("ss_units", "ss_base_units", "avg_inv_opt_units", "avg_inv_base_units", "on_hand_units"):
        p[c.replace("_units", "_value")] = p[c] * p.unit_cost
    p["revenue_week"] = p.mu_weekly * p.unit_price
    p["cogs_week"] = p.mu_weekly * p.unit_cost
    return p


def service_curve(p: pd.DataFrame, levels: np.ndarray) -> pd.DataFrame:
    rows = []
    for s in levels:
        z = norm_ppf(np.full(len(p), s))
        ss = z * p.sigma_ltd.to_numpy()
        fr = fill_rate(z, p.sigma_ltd.to_numpy(), p.order_qty.to_numpy())
        w = p.revenue_week.to_numpy()
        rows.append(
            {"service_level": float(s), "ss_value_inr": float((np.maximum(ss, 0) * p.unit_cost).sum()), "fill_rate": float((fr * w).sum() / w.sum())}
        )
    return pd.DataFrame(rows)


def multi_echelon(p: pd.DataFrame, ech: dict, holding_rate: float) -> pd.DataFrame:
    """Place each ABC class's safety stock across DC / regional hub / MFC (PuLP LP).

    Minimise holding cost subject to: placed SS covers the class requirement, a demand-weighted
    response-time ceiling, and tier capacity shares. Downstream stock serves faster but costs more.
    """
    tiers, hm, resp, cap = ech["tiers"], ech["holding_mult"], ech["response_hours"], ech["capacity_share"]
    need = p.groupby("abc").ss_value.sum()
    prob = pulp_problem()
    x = {(c, t): new_var(prob, f"x_{c}_{i}", 0) for c in need.index for i, t in enumerate(tiers)}
    prob += sum(x[c, t] * holding_rate * hm[i] for c in need.index for i, t in enumerate(tiers))
    total = float(need.sum())
    for c in need.index:
        prob += sum(x[c, t] for t in tiers) == float(need[c])
    for i, t in enumerate(tiers):
        prob += sum(x[c, t] for c in need.index) <= cap[i] * total * 1.6
    prob += sum(x[c, t] * resp[i] for c in need.index for i, t in enumerate(tiers)) <= ech["max_response_hours"] * total
    # A items must keep at least 30% forward (MFC + hub) to protect 2-hour promises
    if "A" in need.index:
        prob += x["A", tiers[1]] + x["A", tiers[2]] >= 0.3 * float(need["A"])
    status = solve(prob, get_lp_solver())
    rows = [
        {"abc": c, "tier": t, "ss_value_inr": value(x[c, t]), "holding_cost_inr": value(x[c, t]) * holding_rate * hm[i], "status": status}
        for c in need.index
        for i, t in enumerate(tiers)
    ]
    return pd.DataFrame(rows)


def pulp_problem():
    import pulp

    return pulp.LpProblem("multi_echelon", pulp.LpMinimize)
