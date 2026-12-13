"""Output 5 - Inventory optimization & replenishment engine.

Consumes ``planning.sku_demand_stats`` / ``planning.consensus_plan`` (demand mean and forecast-error sigma),
``logistics.lane_lead_times`` (transit + dwell), ``procurement.supplier_risk`` and ``procurement.tco``
(supplier routing). Publishes:

* ``auto_pos``       -> procurement phase 2 (PO policy audit of automated buying);
* ``sku_policy``     -> sourcing (spend under replenishment) and the scenario engine;
* ``stockout_risk``  -> command center alerts.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.shared.config import Settings
from src.shared.contracts import Contract, ContractBus
from src.shared.kpi import ModuleResult
from src.shared.master_data import MasterData
from src.shared.stats import clamp_score

from .policy import build_policy, choose_suppliers, classify, multi_echelon, service_curve
from .simulation import replenish, run_monte_carlo


def working_capital(p: pd.DataFrame, cfg: dict) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, float]]:
    cogs_day = float(p.cogs_week.sum() / 7)
    fwd = cfg["eo_forward_days"] / 7 * p.mu_weekly
    keep = np.maximum(fwd, p.rop_units + p.order_qty)
    p = p.assign(excess_units=np.maximum(p.on_hand_units - keep, 0))
    p["excess_value"] = p.excess_units * p.unit_cost
    fam = (
        p.groupby("family")
        .agg(
            on_hand_value=("on_hand_value", "sum"),
            avg_inv_opt_value=("avg_inv_opt_value", "sum"),
            cogs_week=("cogs_week", "sum"),
            excess_value=("excess_value", "sum"),
        )
        .reset_index()
    )
    fam["dio_current"] = fam.on_hand_value / (fam.cogs_week / 7)
    fam["dio_optimized"] = fam.avg_inv_opt_value / (fam.cogs_week / 7)
    liq = []
    ex = p[p.excess_units > 0]
    for dsc in cfg["liquidation_discounts"]:
        cash = float((ex.excess_units * ex.unit_price * (1 - dsc)).sum())
        book = float(ex.excess_value.sum())
        liq.append({"discount": dsc, "excess_value_inr": book, "cash_released_inr": cash, "margin_impact_inr": cash - book})
    summary = {
        "cogs_day": cogs_day,
        "inventory_now": float(p.on_hand_value.sum()),
        "inventory_opt": float(p.avg_inv_opt_value.sum()),
        "inventory_base_policy": float(p.avg_inv_base_value.sum()),
        "dio_now": float(p.on_hand_value.sum() / cogs_day),
        "dio_opt": float(p.avg_inv_opt_value.sum() / cogs_day),
        "excess_value": float(p.excess_value.sum()),
        "excess_skus": int((p.excess_units > 0).sum()),
    }
    summary["wc_release"] = summary["inventory_now"] - summary["inventory_opt"]
    return fam, pd.DataFrame(liq), summary | {"_p": p}


def run(md: MasterData, s: Settings, bus: ContractBus) -> ModuleResult:
    cfg, pol = s["inventory"], s["procurement_policy"]
    stats = bus.interface("planning", "sku_demand_stats")
    plan = bus.interface("planning", "consensus_plan")
    lanes = bus.interface("logistics", "lane_lead_times")
    risk = bus.interface("procurement", "supplier_risk")
    tco = bus.interface("procurement", "tco")

    seg = classify(md.demand, md.skus, cfg)
    contracted = set(md.contracts[md.contracts.end_date >= s.as_of].supplier_id)
    route = choose_suppliers(md.skus, risk, tco, contracted, float(cfg["tco_switch_margin"]))
    p = build_policy(seg, stats, route, lanes, md.skus, md.inventory_snapshot, cfg)
    curve = service_curve(p, np.array([0.85, 0.88, 0.90, 0.92, 0.94, 0.95, 0.96, 0.97, 0.98, 0.99, 0.995]))
    ech = multi_echelon(p, cfg["echelon"], cfg["holding_rate"])
    mc_sum, mc_runs = run_monte_carlo(p, int(s.budget["mc_iterations"]), s.seed, cfg["holding_rate"], cfg["ordering_cost_inr"])
    sim_opt, auto_pos = replenish(p, plan, s.as_of, int(cfg["replenishment_days"]), s.seed, cfg, pol, "optimized")
    sim_base, _ = replenish(p, plan, s.as_of, int(cfg["replenishment_days"]), s.seed, cfg, pol, "current")
    fam, liq, wc = working_capital(p, cfg)
    p = wc.pop("_p")

    w = p.revenue_week
    fr_opt = float((p.fill_rate_opt * w).sum() / w.sum())
    fr_base = float((p.fill_rate_base * w).sum() / w.sum())
    mc = mc_sum.set_index("policy")
    opt_name, base_name = "Optimized (A99 / B95 / C90)", "Current practice (monthly, 8-week cover)"
    horizon = cfg["stockout_margin_weeks"] * 7
    so = sim_opt.merge(p[["sku_id", "family", "abc", "supplier_id", "unit_price", "unit_cost"]], on="sku_id")
    so_risk = so[(so.first_stockout_day >= 0) & (so.first_stockout_day < horizon)].sort_values("lost_margin_inr", ascending=False)
    sim_fill = lambda df: float((df.fill_rate * df.sku_id.map(w.set_axis(p.sku_id))).sum() / w.sum())  # noqa: E731
    lt_share = float(1 - p.ss_demand_only.mul(p.unit_cost).sum() / p.ss_value.sum())

    r = ModuleResult("inventory")
    r.add(
        "fill_rate",
        "Expected fill rate (optimized policy)",
        fr_opt,
        unit="%",
        fmt="pct1",
        target=0.92,
        prior=fr_base,
        prior_label="vs current practice (monthly, 8-week cover)",
        headline=True,
        description="Revenue-weighted (s, Q) fill rate from forecast-error sigma and lane lead-time variability.",
    )
    r.add(
        "mc_fill_p50",
        "Monte Carlo fill rate P50 (optimized)",
        mc.loc[opt_name, "fill_p50"],
        unit="%",
        fmt="pct1",
        target=0.92,
        prior=mc.loc[base_name, "fill_p50"],
        prior_label="vs current practice",
    )
    r.add("mc_fill_p10", "Monte Carlo fill rate P10 (optimized)", mc.loc[opt_name, "fill_p10"], unit="%", fmt="pct1", target=0.92)
    r.add(
        "ss_value_cr",
        "Safety stock value (optimized)",
        p.ss_value.sum() / 1e7,
        unit="INR Cr",
        fmt="inr_cr",
        higher_is_better=False,
        prior=p.ss_base_value.sum() / 1e7,
        prior_label="vs current 4-week buffer",
    )
    r.add(
        "ss_reduction", "Safety stock reduction vs current practice", 1 - p.ss_value.sum() / p.ss_base_value.sum(), unit="%", fmt="pct1", target=0.15
    )
    r.add("ss_lt_variability_share", "Share of safety stock driven by lead-time variability", lt_share, unit="%", fmt="pct1")
    r.add(
        "dio_current",
        "Days inventory outstanding (today)",
        wc["dio_now"],
        unit="days",
        fmt="dec1",
        higher_is_better=False,
        target=cfg["dio_target_days"],
    )
    r.add(
        "dio_optimized",
        "Days inventory outstanding (optimized)",
        wc["dio_opt"],
        unit="days",
        fmt="dec1",
        higher_is_better=False,
        target=cfg["dio_target_days"],
        prior=wc["dio_now"],
        prior_label="vs today",
    )
    r.add("turns_current", "Inventory turns (today)", 365 / wc["dio_now"], unit="x", fmt="dec1", target=8.0)
    r.add(
        "turns_optimized",
        "Inventory turns (optimized)",
        365 / wc["dio_opt"],
        unit="x",
        fmt="dec1",
        target=8.0,
        prior=365 / wc["dio_now"],
        prior_label="vs today",
    )
    r.add("wc_release_cr", "Working capital release", wc["wc_release"] / 1e7, unit="INR Cr", fmt="inr_cr")
    r.add("inventory_value_cr", "Inventory on hand (today)", wc["inventory_now"] / 1e7, unit="INR Cr", fmt="inr_cr", higher_is_better=False)
    r.add("eo_value_cr", "Excess & obsolete stock (>90 days)", wc["excess_value"] / 1e7, unit="INR Cr", fmt="inr_cr", higher_is_better=False)
    r.add("eo_skus", "SKUs carrying excess stock", wc["excess_skus"], unit="count", fmt="int", higher_is_better=False)
    r.add(
        "sim_fill_rate",
        "90-day replenishment fill rate (optimized)",
        sim_fill(sim_opt),
        unit="%",
        fmt="pct1",
        target=0.92,
        prior=sim_fill(sim_base),
        prior_label="vs current policy, same demand",
    )
    r.add(
        "sim_stockout_days",
        "90-day SKU stockout days (optimized)",
        float(sim_opt.stockout_days.sum()),
        unit="days",
        fmt="int",
        higher_is_better=False,
        prior=float(sim_base.stockout_days.sum()),
        prior_label="vs current policy",
    )
    r.add("auto_pos", "Auto-generated POs (90 days)", len(auto_pos), unit="count", fmt="int")
    r.add("auto_po_value_cr", "Auto-PO value (90 days)", float(auto_pos.po_value.sum() / 1e7) if len(auto_pos) else 0.0, unit="INR Cr", fmt="inr_cr")
    r.add(
        "auto_po_escalations",
        "Auto-POs escalated (lead time > 21 days)",
        int(auto_pos.escalate_lead_time.sum()) if len(auto_pos) else 0,
        unit="count",
        fmt="int",
        higher_is_better=False,
    )
    r.add("skus_rerouted", "SKUs rerouted away from primary supplier", int(route.rerouted.sum()), unit="count", fmt="int")
    r.add("stockout_risk_skus", "SKUs at stockout risk (next 4 weeks)", len(so_risk), unit="count", fmt="int", higher_is_better=False)

    A = cfg["score_anchors"]
    r.score_parts = {
        "service": clamp_score(fr_opt, *A["fill"]),
        "dio": clamp_score(-wc["dio_opt"], -A["dio"][0], -A["dio"][1]),
        "excess": clamp_score(-wc["excess_value"] / wc["inventory_now"], -A["excess"][0], -A["excess"][1]),
    }
    r.score = 0.5 * r.score_parts["service"] + 0.3 * r.score_parts["dio"] + 0.2 * r.score_parts["excess"]
    r.score_today = (
        0.5 * clamp_score(fr_base, *A["fill"]) + 0.3 * clamp_score(-wc["dio_now"], -A["dio"][0], -A["dio"][1]) + 0.2 * r.score_parts["excess"]
    )
    r.tables = {
        "sku_policy": p,
        "sku_routing": route,
        "service_curve": curve,
        "multi_echelon": ech,
        "monte_carlo_summary": mc_sum,
        "monte_carlo_runs": mc_runs,
        "replenishment_optimized": sim_opt,
        "replenishment_current": sim_base,
        "auto_pos": auto_pos,
        "dio_by_family": fam,
        "liquidation": liq,
        "stockout_risk": so_risk,
    }
    r.extras = {"wc": wc}
    bus.publish(
        Contract(
            "inventory", {k.id: k.value for k in r.kpis}, {"auto_pos": auto_pos, "sku_policy": p, "stockout_risk": so_risk, "working_capital": wc}
        )
    )
    return r
