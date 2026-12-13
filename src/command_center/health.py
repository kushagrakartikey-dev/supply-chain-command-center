"""Cross-module Health Score (0-100) and the business-impact alert ranker.

Every alert carries an expected annual INR impact on a stated basis, so alerts from different modules
can be ranked on one scale.
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from src.shared.kpi import ModuleResult
from src.shared.style import MODULE_LABELS


def health(results: dict[str, ModuleResult], weights: dict[str, float]) -> dict[str, Any]:
    plan = {m: float(results[m].score) for m in weights}
    today = {m: float(results[m].score_today) for m in weights}
    w = sum(weights.values())
    return {
        "weights": weights,
        "domain_plan": plan,
        "domain_today": today,
        "score_plan": sum(plan[m] * weights[m] for m in weights) / w,
        "score_today": sum(today[m] * weights[m] for m in weights) / w,
        "parts": {m: results[m].score_parts for m in weights},
    }


def band(score: float) -> str:
    return "Healthy" if score >= 75 else ("Watch" if score >= 55 else "At risk")


def alerts(results: dict[str, ModuleResult], s) -> pd.DataFrame:
    """Candidate alerts from every module, each priced in INR, ranked; at most two per module in the top 5."""
    pol = s["procurement_policy"]
    out: list[dict[str, Any]] = []
    inv, pro, proc, src, pln = (results[m] for m in ("inventory", "procurement", "process", "sourcing", "planning"))

    so = inv.tables["stockout_risk"]
    if len(so):
        top = so.head(3)
        out.append(
            {
                "module": "inventory",
                "type": "Stockout risk",
                "severity": "Critical",
                "title": f"{len(so)} SKUs stock out within 4 weeks",
                "detail": "Largest exposure: " + ", ".join(f"{r.sku_id} ({r.family})" for r in top.itertuples()),
                "impact_inr": float(so.lost_margin_inr.sum()) * 4,
                "impact_basis": "lost gross margin, 90-day simulation annualised",
                "action": "Expedite open POs; release safety stock from the DC to the MFCs",
                "owner": "Replenishment planner",
            }
        )
    risk = pro.tables["supplier_risk"]
    spend = pro.tables["tco"].set_index("supplier_id").annual_spend_inr
    for r in risk[risk.band == "High"].head(2).itertuples():
        exp = float(r.p_fail * pol["disruption_cost_share"] * spend.get(r.supplier_id, 0.0))
        out.append(
            {
                "module": "procurement",
                "type": "At-risk supplier",
                "severity": "Critical" if r.p_fail >= 0.5 else "High",
                "title": f"{r.supplier_name}: {r.p_fail:.0%} failure risk in 60-180 days",
                "detail": f"Grade {r.grade}; drivers: {r.top_drivers}",
                "impact_inr": exp,
                "impact_basis": "failure probability x disruption cost share x annual spend",
                "action": r.action + ("; auto-POs already rerouted to backup" if r.blocked else ""),
                "owner": "Category manager",
            }
        )
    spc = proc.tables["spc_alerts"]
    recent = spc[(spc.date >= s.as_of - pd.Timedelta(days=30)) & (spc.rule == 1)] if len(spc) else spc
    if len(recent):
        cap = proc.tables["capability"].set_index("step")
        steps = recent.step.unique()
        par_cost = proc.extras["copq_month"]
        share = float(cap.loc[steps, "defects"].sum() / max(cap.defects.sum(), 1))
        worst = recent.groupby(["step_name", "machine"]).size().sort_values(ascending=False)
        out.append(
            {
                "module": "process",
                "type": "SPC violation",
                "severity": "High",
                "title": f"{len(recent)} points beyond 3-sigma in 30 days on {len(steps)} steps",
                "detail": "Most frequent: " + "; ".join(f"{a} ({b}) x{c}" for (a, b), c in worst.head(2).items()),
                "impact_inr": share * par_cost * 12,
                "impact_basis": "annual cost of poor quality on the affected steps",
                "action": "Contain output; re-centre; tool change on Machine 5; Shift C set-up audit on Machine 3",
                "owner": "Quality lead",
            }
        )
    pipe = src.tables["contract_pipeline"]
    crit = pipe[pipe.urgency.isin(["Expired", "Critical"])]
    if len(crit):
        out.append(
            {
                "module": "sourcing",
                "type": "Contract expiry",
                "severity": "High",
                "title": f"{len(crit)} contracts expired or expiring within 90 days",
                "detail": f"{int((crit.urgency == 'Expired').sum())} already expired; top: {crit.iloc[0].supplier_name} ({crit.iloc[0].contract_id})",
                "impact_inr": float(crit.savings_opportunity_inr.sum()),
                "impact_basis": "price-to-benchmark savings at stake (capture-adjusted)",
                "action": "Launch renewals now; renegotiate to benchmark; re-source high-risk suppliers",
                "owner": "Sourcing lead",
            }
        )
    eu = pro.extras["eudr_summary"]
    if eu["gaps"]:
        out.append(
            {
                "module": "procurement",
                "type": "Compliance gap",
                "severity": "High",
                "title": f"{eu['gaps']} EUDR/HREDD chain gaps ({eu['compliant_share']:.0%} of volume compliant)",
                "detail": (
                    f"{eu['expiring_90d']} certificates expire within 90 days; {eu['expired']} expired; "
                    f"{eu['edd_chains']} chains need enhanced due diligence"
                ),
                "impact_inr": eu["spend_at_risk_inr"] * pol["eudr_hold_cost_share"],
                "impact_basis": "expected hold / requalification cost on spend through non-compliant chains",
                "action": "Collect plot geolocation and due-diligence statements; renew certificates",
                "owner": "Compliance manager",
            }
        )
    buyers = pro.tables["compliance_buyer"]
    worst_b = buyers.iloc[0]
    out.append(
        {
            "module": "procurement",
            "type": "Policy leakage",
            "severity": "Medium",
            "title": f"Policy leakage INR {pro.kpi('policy_leakage_cr').value:.1f} Cr over 12 months",
            "detail": f"Lowest compliance: {worst_b.buyer_name} ({worst_b.department}) score {worst_b.score:.0f}",
            "impact_inr": pro.kpi("policy_leakage_cr").value * 1e7,
            "impact_basis": "priced leakage (off-contract premium, quotes, splits, late payment)",
            "action": "Buyer coaching; catalogue + contract call-offs; block off-contract POs above limit",
            "owner": "Procurement head",
        }
    )
    cap = pln.tables["capacity_alerts"]
    if len(cap):
        sk = results["inventory"].tables["sku_policy"]
        margin = float(((sk.unit_price - sk.unit_cost) / sk.unit_cost).median())
        unit_cost = float(sk.unit_cost.median())
        out.append(
            {
                "module": "planning",
                "type": "Capacity breach",
                "severity": "Medium",
                "title": f"{cap.supplier_id.nunique()} suppliers short of capacity in the 12-week plan",
                "detail": f"First breach in week {int(cap.first_breach_week.min())}; {cap.shortfall_units.sum():,.0f} units short",
                "impact_inr": float(cap.shortfall_units.sum() * unit_cost * margin),
                "impact_basis": "shortfall units x median margin",
                "action": "Pull forward orders; split volume to backup supplier",
                "owner": "Supply planner",
            }
        )
    df = pd.DataFrame(out).sort_values("impact_inr", ascending=False).reset_index(drop=True)
    df["module_label"] = df.module.map(MODULE_LABELS)
    # War Room top 5 = the highest-impact alert of each blueprint type, ranked by expected annual INR impact
    core = ["Stockout risk", "At-risk supplier", "SPC violation", "Contract expiry", "Compliance gap"]
    first = df[df.type.isin(core)].groupby("type", sort=False).head(1)
    ranked = pd.concat([first, df.drop(index=first.index)]).reset_index(drop=True)
    ranked["rank"] = range(1, len(ranked) + 1)
    ranked["top5"] = ranked["rank"] <= len(first)
    return ranked
