"""What-if cascade engine. Mirrored line-for-line in docs/assets/scenario.js (parity-tested).

Two readings of every scenario: *exposure* - today's plan parameters (ROP, order quantity) held while
the new reality hits (this drives the Health Score) - and *re-plan* - the policy re-optimised for the
scenario, which prices the working capital needed to protect service.

Levers: demand surge (%), supplier disruption (supplier, capacity loss %, lead-time increase days),
service-level target (% or class-based), freight cost shock (%). One change cascades through:

demand / disruption -> lead-time demand sigma -> safety stock, ROP, EOQ -> fill rate, inventory, DIO, WC
disruption >= reroute threshold -> backup supplier lane + TCO -> procurement cost delta
demand -> fleet curve (vehicles, cost per delivery) ; freight shock -> last-mile and inbound freight cost
disruption -> Kraljic supply risk of the category ; everything -> domain scores -> Health Score.

With all levers at zero the engine reproduces the published inventory KPIs and domain scores exactly.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from src.shared.kpi import ModuleResult
from src.shared.stats import clamp_score, norm_ppf, normal_loss

R6 = 6


def _r(a) -> list[float]:
    return [round(float(x), R6) for x in np.asarray(a, dtype=float)]


def build_base(results: dict[str, ModuleResult], md, s) -> dict[str, Any]:
    inv, pro, log, pln, src = (results[m] for m in ("inventory", "procurement", "logistics", "planning", "sourcing"))
    p = inv.tables["sku_policy"].reset_index(drop=True)
    lanes = log.tables["lane_lead_times"].set_index("supplier_id")
    tco = pro.tables["tco"].set_index("supplier_id")
    risk = pro.tables["supplier_risk"].set_index("supplier_id")
    skus = md.skus.set_index("sku_id")
    sup_ids = sorted(set(p.supplier_id) | set(skus.loc[p.sku_id, "backup_supplier_id"]) | set(skus.loc[p.sku_id, "primary_supplier_id"]))
    idx = {sid: i for i, sid in enumerate(sup_ids)}
    md_sup = md.suppliers.set_index("supplier_id")
    util = md.supplier_monthly.sort_values("month_end").groupby("supplier_id").capacity_utilisation.last()
    other = [
        skus.at[k, "backup_supplier_id"] if skus.at[k, "primary_supplier_id"] == sup else skus.at[k, "primary_supplier_id"]
        for k, sup in zip(p.sku_id, p.supplier_id, strict=True)
    ]
    lb = lanes.loc[other]
    lt_b = (lb.dispatch_mean_days + lb.lane_mean_days).to_numpy() / 7
    lt_sd_b = np.sqrt(lb.dispatch_sd_days**2 + lb.lane_sd_days**2).to_numpy() / 7
    cfg = s["inventory"]
    fwd = p.abc.map(cfg["forward_cover_weeks"]).fillna(0).to_numpy()
    spend = tco.annual_spend_inr
    sku_cogs = (p.cogs_week * 52).groupby(p.supplier_id).sum()
    choice = (sku_cogs * (1 + risk.p_fail.reindex(sku_cogs.index).fillna(0))).sort_values(ascending=False).index[:12]
    hr = risk[(risk.band == "High") & ~risk.blocked].index
    fc = log.tables["fleet_curve"].sort_values("multiplier")
    plan, base_plan = log.extras["plan_opt"], log.extras["plan_base"]
    rs = log.tables["routes_opt"]
    km_share = float((rs.km * rs.vehicle_type.map({f["type"]: f["cost_km"] for f in s["logistics"]["fleet"]})).sum() / rs.cost_inr.sum())
    kj = src.tables["kraljic"]
    brk = pro.extras["tco_breakdown"]
    proc_parts = pro.score_parts
    plan_comp = pro.kpi("compliance_score").value + (100 - pro.kpi("compliance_score").value) * float(s["sourcing"]["maverick_capture"])
    return {
        "skus": {
            "id": p.sku_id.tolist(),
            "family": p.family.tolist(),
            "abc": p.abc.tolist(),
            "cost": _r(p.unit_cost),
            "price": _r(p.unit_price),
            "mu": _r(p.mu_weekly),
            "sigma": _r(p.sigma_weekly),
            "lt": _r(p.lt_weeks),
            "lt_sd": _r(p.lt_sd_weeks),
            "z": _r(p.z),
            "moq": _r(p.moq),
            "case": _r(p.case_pack),
            "fwd": _r(fwd),
            "sup": [idx[x] for x in p.supplier_id],
            "alt": [idx[x] for x in other],
            "lt_b": _r(lt_b),
            "lt_sd_b": _r(lt_sd_b),
            "tco": _r(tco.tco.reindex(p.supplier_id)),
            "tco_b": _r(tco.tco.reindex(other)),
        },
        "suppliers": [
            {
                "id": sid,
                "name": str(md_sup.at[sid, "supplier_name"]),
                "category_id": str(md_sup.at[sid, "category_id"]),
                "p_fail": round(float(risk.p_fail.get(sid, 0.0)), R6),
                "spend": round(float(spend.get(sid, 0.0)), 2),
                "headroom": round(float(max(0.0, (1 - util.get(sid, 0.8)) / util.get(sid, 0.8))), R6),
            }
            for sid in sup_ids
        ],
        "disruption_choices": [idx[x] for x in choice],
        "params": {
            "holding_rate": cfg["holding_rate"],
            "ordering_cost": cfg["ordering_cost_inr"],
            "dio_target": cfg["dio_target_days"],
            "reroute_threshold": s["scenario"]["reroute_capacity_loss_pct"] / 100,
            "excess_value": round(inv.extras["wc"]["excess_value"], 2),
            "inventory_now": round(inv.extras["wc"]["inventory_now"], 2),
            "stockout_fill": 0.97,
            "anchors": cfg["score_anchors"],
        },
        "logistics": {
            "multiplier": _r(fc.multiplier),
            "vehicles": _r(fc.vehicles),
            "cpd": _r(fc.cost_per_delivery),
            "cpd_base": round(base_plan["cost_per_delivery"], R6),
            "on_time": round(plan["on_time_all"], R6),
            "orders_day": plan["orders"],
            "fleet_size": int(log.kpi("fleet_size").value),
            "km_share": round(km_share, R6),
            "util_part": round(log.score_parts["utilisation"], R6),
            "dc_part": round(
                clamp_score(
                    -log.kpi("dc_p95_optimized").value, -s["logistics"]["score_anchors"]["dc_p95"][0], -s["logistics"]["score_anchors"]["dc_p95"][1]
                ),
                R6,
            ),
            "days_year": 312,
            "anchors": s["logistics"]["score_anchors"],
        },
        "procurement": {
            "spend_total": round(float(spend.sum()), 2),
            "freight_share": round((brk["freight_duty"] + brk["carbon"]) / brk["tco"], R6),
            "hr_spend": round(float(spend.reindex(hr).fillna(0).sum()), 2),
            "comp_part": round(clamp_score(plan_comp, 70, 95), R6),
            "sb_part": round(proc_parts["supplier_base"], R6),
            "eudr_part": round(proc_parts["eudr"], R6),
        },
        "planning": {
            "fc_part": round(pln.score_parts["forecast"], R6),
            "otif_part": round(pln.score_parts["otif"], R6),
            "cap_alerts": int(pln.kpi("capacity_alerts").value),
        },
        "fixed_scores": {"process": round(float(results["process"].score), R6), "sourcing": round(float(src.score), R6)},
        "weights": s["health_weights"],
        "kraljic": [
            {
                "category_id": r.category_id,
                "category": r.category,
                "risk": round(float(r.supply_risk), R6),
                "impact": round(float(r.profit_impact), R6),
                "quadrant": r.quadrant,
            }
            for r in kj.itertuples()
        ],
    }


def _interp(x: float, xs: list[float], ys: list[float]) -> float:
    if x <= xs[0]:
        return ys[0] + (ys[1] - ys[0]) * (x - xs[0]) / (xs[1] - xs[0])
    for i in range(1, len(xs)):
        if x <= xs[i]:
            return ys[i - 1] + (ys[i] - ys[i - 1]) * (x - xs[i - 1]) / (xs[i] - xs[i - 1])
    return ys[-2] + (ys[-1] - ys[-2]) * (x - xs[-2]) / (xs[-1] - xs[-2])


def _quadrant(risk: float, impact: float) -> str:
    if risk >= 50 and impact >= 50:
        return "Strategic"
    if impact >= 50:
        return "Leverage"
    return "Bottleneck" if risk >= 50 else "Non-critical"


def _eoq_q(mu, cost, moq, case, P) -> np.ndarray:
    eoq = np.sqrt(2 * 52 * mu * P["ordering_cost"] / np.maximum(P["holding_rate"] * cost, 1e-9))
    q = np.maximum(eoq, moq)
    return np.maximum(np.ceil(q / case) * case, case)


def compute(base: dict[str, Any], levers: dict[str, Any]) -> dict[str, Any]:
    sk = {k: np.asarray(v, dtype=float) if k not in ("id", "family", "abc") else v for k, v in base["skus"].items()}
    P, L, PR, PL = base["params"], base["logistics"], base["procurement"], base["planning"]
    IA, LA = P["anchors"], L["anchors"]
    surge = float(levers.get("demand_surge_pct", 0) or 0) / 100
    shock = float(levers.get("freight_shock_pct", 0) or 0) / 100
    sl = levers.get("service_level_pct")
    d = int(levers.get("disrupt_supplier", -1) if levers.get("disrupt_supplier") is not None else -1)
    loss = float(levers.get("capacity_loss_pct", 0) or 0) / 100
    lt_add = float(levers.get("lead_time_add_days", 0) or 0) / 7
    n = len(sk["mu"])
    mu = sk["mu"] * (1 + surge)
    sd = sk["sigma"] * (1 + surge)
    has_sl = sl is not None and sl != ""
    z_pol = np.full(n, float(norm_ppf(np.array([float(sl) / 100]))[0])) if has_sl else sk["z"]
    lt, ltsd, tcov = sk["lt"].copy(), sk["lt_sd"].copy(), sk["tco"].copy()
    capf = np.ones(n)
    rer = np.zeros(n, dtype=bool)
    sup = sk["sup"].astype(int)
    hit = (sup == d) & (d >= 0) & ((loss > 0) | (lt_add > 0))
    reroute = loss >= P["reroute_threshold"]
    if d >= 0 and hit.any():
        if reroute:
            lt[hit], ltsd[hit], tcov[hit] = sk["lt_b"][hit], sk["lt_sd_b"][hit], sk["tco_b"][hit]
            rer = hit
        else:
            lt[hit] = lt[hit] + lt_add
            ltsd[hit] = ltsd[hit] + 0.5 * lt_add
            capf[hit] = min(1.0, (1 - loss) * (1 + base["suppliers"][d]["headroom"]))
    sig = np.sqrt(lt * sd**2 + mu**2 * ltsd**2)
    # re-plan: policy re-optimised for the scenario
    q_r = _eoq_q(mu, sk["cost"], sk["moq"], sk["case"], P)
    ss_r = z_pol * sig
    fill_r = np.clip(1 - sig * normal_loss(z_pol) / np.maximum(q_r, 1e-9), 0, 1) * capf
    inv_r = float(((ss_r + q_r / 2 + sk["fwd"] * mu) * sk["cost"]).sum())
    # exposure: today's plan parameters held (service lever, if set, applies to the plan)
    sig_b = np.sqrt(sk["lt"] * sk["sigma"] ** 2 + sk["mu"] ** 2 * sk["lt_sd"] ** 2)
    q_b = _eoq_q(sk["mu"], sk["cost"], sk["moq"], sk["case"], P)
    rop_f = sk["mu"] * sk["lt"] + z_pol * sig_b
    z_eff = (rop_f - mu * lt) / np.maximum(sig, 1e-9)
    fill_i = np.clip(1 - sig * normal_loss(z_eff) / np.maximum(q_b, 1e-9), 0, 1) * capf
    inv_f = float(((np.maximum(rop_f - mu * lt, 0) + q_b / 2 + sk["fwd"] * sk["mu"]) * sk["cost"]).sum())
    inv_base = float(((sk["z"] * sig_b + q_b / 2 + sk["fwd"] * sk["mu"]) * sk["cost"]).sum())
    rev = mu * sk["price"]
    fill = float((fill_i * rev).sum() / rev.sum())
    cogs_day = float((mu * sk["cost"]).sum() / 7)
    dio = inv_f / cogs_day
    stockout = int((fill_i < P["stockout_fill"]).sum())
    reroute_cost = float((52 * mu * sk["cost"] * (tcov - sk["tco"]) / np.maximum(sk["tco"], 1e-9))[rer].sum())
    proc_delta = reroute_cost + PR["spend_total"] * (1 + surge) * PR["freight_share"] * shock
    m = 1 + surge
    vehicles = _interp(m, L["multiplier"], L["vehicles"])
    cpd = _interp(m, L["multiplier"], L["cpd"]) * (1 + shock * L["km_share"])
    on_time = L["on_time"] * (min(1.0, L["fleet_size"] / vehicles) if vehicles > 0 else 1.0)
    log_annual = cpd * L["orders_day"] * m * L["days_year"]
    kr = []
    cat_d = base["suppliers"][d]["category_id"] if d >= 0 else None
    for c in base["kraljic"]:
        risk_after = min(100.0, c["risk"] + 25 * loss) if c["category_id"] == cat_d else c["risk"]
        kr.append(
            {
                "category_id": c["category_id"],
                "category": c["category"],
                "risk": risk_after,
                "impact": c["impact"],
                "quadrant": _quadrant(risk_after, c["impact"]),
                "quadrant_base": c["quadrant"],
            }
        )
    s_inv = (
        0.5 * clamp_score(fill, IA["fill"][0], IA["fill"][1])
        + 0.3 * clamp_score(-dio, -IA["dio"][0], -IA["dio"][1])
        + 0.2 * clamp_score(-P["excess_value"] / P["inventory_now"], -IA["excess"][0], -IA["excess"][1])
    )
    s_log = (
        0.35 * clamp_score(1 - cpd / L["cpd_base"], LA["cost_saving"][0], LA["cost_saving"][1])
        + 0.35 * clamp_score(on_time, LA["on_time"][0], LA["on_time"][1])
        + 0.15 * L["util_part"]
        + 0.15 * L["dc_part"]
    )
    exposed = PR["hr_spend"] + (base["suppliers"][d]["spend"] * min(1.0, 2 * loss) if (d >= 0 and loss > 0 and not reroute) else 0.0)
    s_pro = 0.35 * PR["comp_part"] + 0.25 * PR["sb_part"] + 0.25 * clamp_score(-exposed / PR["spend_total"], -0.10, 0.0) + 0.15 * PR["eudr_part"]
    extra_alert = 1 if (d >= 0 and loss > 0 and not reroute) else 0
    s_pln = 0.5 * PL["fc_part"] + 0.35 * PL["otif_part"] + 0.15 * clamp_score(-(PL["cap_alerts"] + extra_alert), -10, 0)
    scores = {
        "sourcing": base["fixed_scores"]["sourcing"],
        "planning": s_pln,
        "process": base["fixed_scores"]["process"],
        "procurement": s_pro,
        "inventory": s_inv,
        "logistics": s_log,
    }
    w = base["weights"]
    health = sum(scores[k] * w[k] for k in w) / sum(w.values())
    fam: dict[str, list[float]] = {}
    for f, fi, fr, rv in zip(sk["family"], fill_i, fill_r, rev, strict=True):
        a = fam.setdefault(f, [0.0, 0.0, 0.0])
        a[0] += fi * rv
        a[1] += fr * rv
        a[2] += rv
    return {
        "fill_rate": fill,
        "fill_rate_replan": float((fill_r * rev).sum() / rev.sum()),
        "ss_value_replan": float((ss_r * sk["cost"]).sum()),
        "avg_inventory": inv_f,
        "avg_inventory_replan": inv_r,
        "wc_to_protect": inv_r - inv_base,
        "dio": dio,
        "dio_replan": inv_r / cogs_day,
        "stockout_skus": stockout,
        "rerouted_skus": int(rer.sum()),
        "affected_skus": int(hit.sum()),
        "procurement_cost_delta": proc_delta,
        "vehicles": vehicles,
        "cost_per_delivery": cpd,
        "on_time": on_time,
        "logistics_annual": log_annual,
        "kraljic": kr,
        "scores": scores,
        "health": health,
        "family_fill": {f: v[0] / v[2] for f, v in sorted(fam.items())},
        "family_fill_replan": {f: v[1] / v[2] for f, v in sorted(fam.items())},
    }


def presets(base: dict[str, Any]) -> list[dict[str, Any]]:
    top = base["disruption_choices"][0]
    name = base["suppliers"][top]["name"]
    return [
        {"name": "Base plan", "levers": {}},
        {"name": "Diwali demand surge +40%", "levers": {"demand_surge_pct": 40}},
        {"name": f"{name}: -45% capacity, +10 days", "levers": {"disrupt_supplier": top, "capacity_loss_pct": 45, "lead_time_add_days": 10}},
        {"name": f"{name} exits: reroute to backups", "levers": {"disrupt_supplier": top, "capacity_loss_pct": 80, "lead_time_add_days": 0}},
        {"name": "Service target 99% on every SKU", "levers": {"service_level_pct": 99}},
        {"name": "Fuel shock +30% freight", "levers": {"freight_shock_pct": 30}},
        {
            "name": "Perfect storm",
            "levers": {"demand_surge_pct": 30, "disrupt_supplier": top, "capacity_loss_pct": 40, "lead_time_add_days": 12, "freight_shock_pct": 20},
        },
    ]


def preset_table(base: dict[str, Any]) -> pd.DataFrame:
    rows = []
    for ps in presets(base):
        r = compute(base, ps["levers"])
        rows.append(
            {
                "scenario": ps["name"],
                "health": r["health"],
                "fill_rate": r["fill_rate"],
                "fill_rate_replan": r["fill_rate_replan"],
                "dio": r["dio"],
                "wc_to_protect_inr": r["wc_to_protect"],
                "stockout_skus": r["stockout_skus"],
                "vehicles": r["vehicles"],
                "cost_per_delivery": r["cost_per_delivery"],
                "procurement_cost_delta_inr": r["procurement_cost_delta"],
            }
        )
    return pd.DataFrame(rows)
