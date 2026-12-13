"""Output 4 - Procurement analytics engine (two phases).

Phase 1 (``run``) consumes ``process.supplier_quality`` (quality cost in TCO, quality dimension of the
scorecard) and ``logistics.lane_lead_times`` (freight, carbon, carrying cost in TCO) and publishes:

* ``supplier_risk``      -> sourcing (Kraljic supply-risk axis) and inventory (blocks / reroutes auto-POs);
* ``scorecard_latest``   -> sourcing (negotiation leverage) and inventory (grade-D suppliers blocked);
* ``tco``                -> inventory (lowest-TCO eligible supplier for each replenishment PO);
* ``check_pos``          -> the PO policy engine itself, reused on the auto-generated POs.

Phase 2 (``review_auto_pos``) runs after inventory and audits its auto-POs against the same policy
(Output 5 -> Output 4 feedback loop).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.planning.otif import inbound_otif
from src.shared.config import Settings
from src.shared.contracts import Contract, ContractBus
from src.shared.kpi import ModuleResult
from src.shared.master_data import MasterData
from src.shared.stats import clamp_score

from .compliance import check_pos, compliance_scores, leakage_summary
from .eudr import assess
from .risk import build_panel, classify, train_and_score
from .scorecard import latest_scorecard, quarterly_scorecards
from .tco import compute_tco, kg_per_inr, spend_weighted_breakdown, tornado


def run(md: MasterData, s: Settings, bus: ContractBus) -> ModuleResult:
    pol = s["procurement_policy"]
    sq = bus.interface("process", "supplier_quality")
    lanes = bus.interface("logistics", "lane_lead_times")

    flags = check_pos(md.po_lines, md.suppliers, pol)
    flags = inbound_otif(flags)
    year = flags[flags.po_date >= s.as_of - pd.Timedelta(days=365)]
    overall = compliance_scores(year.assign(all="all"), "all").iloc[0]
    q4 = flags[flags.po_date >= "2025-10-01"]
    q3 = flags[(flags.po_date >= "2025-07-01") & (flags.po_date < "2025-10-01")]
    score_q4 = compliance_scores(q4.assign(all="all"), "all").iloc[0].score
    score_q3 = compliance_scores(q3.assign(all="all"), "all").iloc[0].score
    by_buyer = compliance_scores(year.merge(md.buyers[["buyer_id", "buyer_name"]], on="buyer_id"), ["buyer_id", "buyer_name", "department"])
    by_dept = compliance_scores(year, "department")
    leak = leakage_summary(year)
    monthly = (
        year.assign(month=year.po_date.dt.to_period("M").dt.to_timestamp())
        .groupby("month", as_index=False)
        .agg(spend=("po_value", "sum"), leakage=("leakage_inr", "sum"), violations=("any_violation", "mean"))
    )

    sc = quarterly_scorecards(flags, md.inspection, md.suppliers, pol, s.seed)
    latest = latest_scorecard(sc)
    panel = build_panel(flags, md.inspection, md.supplier_monthly, md.suppliers, md.countries, md.supplier_events)
    snap, metrics, shap, importance, detection = train_and_score(panel, md.supplier_events, s.as_of, int(s.budget["xgb_rounds"]), s.seed)
    risk = classify(snap, shap, pol["risk_block_probability"], pol["risk_watch_probability"])
    risk = risk.merge(md.suppliers[["supplier_id", "supplier_name", "category_id", "country"]], on="supplier_id")
    risk = risk.merge(latest[["supplier_id", "grade", "score"]], on="supplier_id", how="left")
    risk = risk.merge(latest[["supplier_id", "trend"]], on="supplier_id", how="left")
    risk["blocked"] = (risk.p_fail >= pol["risk_block_probability"]) | ((risk.grade == "D") & (risk.trend == "Declining"))

    spend = year.groupby("supplier_id").po_value.sum()
    density = kg_per_inr(md.skus, md.categories, pol["default_kg_per_kinr"])
    tco = compute_tco(md.suppliers, md.countries, lanes, sq, risk, density, spend, pol, float(s["inventory"]["holding_rate"]))
    torn = tornado(tco)
    brk = spend_weighted_breakdown(tco)
    eudr, graph, eudr_sum = assess(md.eudr_chains, md.suppliers, md.countries, spend, s.as_of, pol)

    hidden = md.supplier_events[~md.supplier_events.observed].supplier_id
    top10 = risk.head(10).supplier_id
    ab_share = float(spend.reindex(latest[latest.grade.isin(["A", "B"])].supplier_id).fillna(0).sum() / spend.sum())
    high_spend = float(spend.reindex(risk[risk.band == "High"].supplier_id).fillna(0).sum() / spend.sum())

    r = ModuleResult("procurement")
    r.add(
        "compliance_score",
        "PO policy compliance score",
        overall.score,
        unit="score",
        fmt="dec1",
        target=90.0,
        prior=score_q3,
        prior_label="vs Q3 2025",
        headline=True,
        description="Value-weighted, severity-weighted share of 12-month spend without a policy breach.",
    )
    r.add(
        "compliance_score_q4", "Compliance score (Q4 2025)", score_q4, unit="score", fmt="dec1", target=90.0, prior=score_q3, prior_label="vs Q3 2025"
    )
    r.add("policy_leakage_cr", "Policy leakage (12 months)", overall.leakage_inr / 1e7, unit="INR Cr", fmt="inr_cr", higher_is_better=False)
    r.add(
        "off_contract_share",
        "Off-contract spend share",
        float(year.loc[year.off_contract, "po_value"].sum() / year.po_value.sum()),
        unit="%",
        fmt="pct1",
        higher_is_better=False,
        target=0.10,
    )
    r.add("annual_spend_cr", "Addressable spend (12 months)", float(year.po_value.sum() / 1e7), unit="INR Cr", fmt="inr_cr")
    active = year.supplier_id.unique()
    r.add(
        "scorecard_coverage",
        "Active suppliers with automated scorecard",
        float(np.isin(active, latest.supplier_id).mean()),
        unit="%",
        fmt="pct0",
        target=1.0,
    )
    r.add(
        "suppliers_grade_d",
        "Suppliers graded D (review)",
        int((latest.grade == "D").sum()),
        unit="count",
        fmt="int",
        higher_is_better=False,
        prior=int((latest.grade_prev == "D").sum()),
        prior_label="vs Q3 2025",
    )
    r.add(
        "suppliers_declining",
        "Suppliers with declining trend",
        int((latest.trend == "Declining").sum()),
        unit="count",
        fmt="int",
        higher_is_better=False,
    )
    r.add("spend_ab_share", "Spend with A/B-graded suppliers", ab_share, unit="%", fmt="pct1", target=0.80)
    r.add("tco_uplift", "TCO above purchase price (spend-weighted)", brk["tco"] / brk["price"] - 1, unit="%", fmt="pct1", higher_is_better=False)
    r.add(
        "suppliers_tco_20",
        "Suppliers with TCO >= 20% above price",
        int((tco.tco_uplift >= 0.20).sum()),
        unit="count",
        fmt="int",
        higher_is_better=False,
    )
    r.add("cheapest_not_tco", "Cheapest-on-price but not on TCO", int(tco.cheapest_price_not_tco.sum()), unit="count", fmt="int")
    r.add(
        "tco_gap_cr",
        "TCO gap to category best (theoretical, annual)",
        float(tco.switch_saving_inr.sum() / 1e7),
        unit="INR Cr",
        fmt="inr_cr",
        description="Upper bound if all spend moved to each category's lowest-TCO supplier; Output 1's award LP prices the feasible share.",
    )
    r.add(
        "high_risk_suppliers",
        "Suppliers at high failure risk",
        int((risk.band == "High").sum()),
        unit="count",
        fmt="int",
        higher_is_better=False,
        target=0,
    )
    r.add(
        "medium_risk_suppliers",
        "Suppliers at medium failure risk",
        int((risk.band == "Medium").sum()),
        unit="count",
        fmt="int",
        higher_is_better=False,
    )
    r.add("high_risk_spend_share", "Spend with high-risk suppliers", high_spend, unit="%", fmt="pct1", higher_is_better=False, target=0.02)
    r.add("risk_auc", "Risk model ROC-AUC (out-of-time)", metrics["roc_auc"], fmt="dec2", target=0.80)
    r.add(
        "risk_failures_flagged",
        "Test-period failures flagged in advance",
        metrics["failures_flagged"],
        unit="count",
        fmt="int",
        prior=metrics["failures_in_test"],
        prior_label="of failures in test window",
    )
    r.add("risk_median_lead_days", "Median warning before failure", metrics["median_lead_days"], unit="days", fmt="int", target=60)
    r.add(
        "risk_hidden_in_top10",
        "Hidden deteriorating suppliers in top-10 risk list",
        int(top10.isin(hidden).sum()),
        unit="count",
        fmt="int",
        prior=int(len(hidden)),
        prior_label="of planted",
    )
    r.add("eudr_compliant_share", "EUDR chain volume fully compliant", eudr_sum["compliant_share"], unit="%", fmt="pct1", target=1.0)
    r.add("eudr_geolocated_share", "EUDR volume geolocated to plot", eudr_sum["geolocated_share"], unit="%", fmt="pct1", target=1.0)
    r.add("eudr_gaps", "EUDR / HREDD chain gaps", eudr_sum["gaps"], unit="count", fmt="int", higher_is_better=False, target=0)
    r.add("eudr_expiring_90d", "Certificates expiring within 90 days", eudr_sum["expiring_90d"], unit="count", fmt="int", higher_is_better=False)

    r.score_parts = {
        "compliance": clamp_score(overall.score, 70, 95),
        "supplier_base": clamp_score(ab_share, 0.5, 0.9),
        "risk": clamp_score(-high_spend, -0.10, 0.0),
        "eudr": clamp_score(eudr_sum["compliant_share"], 0.5, 1.0),
    }
    r.score = 0.35 * r.score_parts["compliance"] + 0.25 * r.score_parts["supplier_base"] + 0.25 * r.score_parts["risk"] + 0.15 * r.score_parts["eudr"]
    # plan: maverick leakage captured at the configured rate lifts compliance; blocked suppliers leave the risk exposure
    plan_comp = overall.score + (100 - overall.score) * float(s["sourcing"]["maverick_capture"])
    plan_risk = clamp_score(-float(spend.reindex(risk[(risk.band == "High") & ~risk.blocked].supplier_id).fillna(0).sum() / spend.sum()), -0.10, 0.0)
    r.score_today = r.score
    r.score = 0.35 * clamp_score(plan_comp, 70, 95) + 0.25 * r.score_parts["supplier_base"] + 0.25 * plan_risk + 0.15 * r.score_parts["eudr"]
    r.tables = {
        "po_flags": flags,
        "compliance_buyer": by_buyer,
        "compliance_department": by_dept,
        "leakage": leak,
        "compliance_monthly": monthly,
        "scorecards": sc,
        "scorecard_latest": latest,
        "risk_panel": panel,
        "supplier_risk": risk,
        "shap": shap,
        "risk_importance": importance,
        "risk_detection": detection,
        "tco": tco,
        "tco_tornado": torn,
        "eudr_chains": eudr,
    }
    r.extras = {"risk_metrics": metrics, "tco_breakdown": brk, "eudr_summary": eudr_sum, "eudr_graph": graph}
    bus.publish(
        Contract(
            "procurement",
            {k.id: k.value for k in r.kpis},
            {"supplier_risk": risk, "scorecard_latest": latest, "tco": tco, "check_pos": check_pos, "eudr_summary": eudr_sum, "annual_spend": spend},
        )
    )
    return r


def review_auto_pos(r: ModuleResult, md: MasterData, s: Settings, bus: ContractBus) -> ModuleResult:
    """Phase 2: audit replenishment auto-POs (Output 5) with the PO policy engine (Output 4)."""
    pol = s["procurement_policy"]
    auto = bus.interface("inventory", "auto_pos")
    risk = bus.interface("procurement", "supplier_risk")
    if auto.empty:
        r.tables["auto_po_review"] = auto
        return r
    contracts = md.contracts[(md.contracts.end_date >= s.as_of)]
    has_ctr = set(contracts.supplier_id)
    a = auto.copy()
    a["po_date"] = pd.to_datetime(a.po_date)
    a["buyer_id"] = "AUTO-REPLEN"
    a["department"] = "Aftermarket"
    a["on_contract"] = a.supplier_id.isin(has_ctr)
    a["contract_price"] = a.unit_price
    a["preferred_supplier"] = a.supplier_id.map(md.suppliers.set_index("supplier_id").preferred).fillna(False).astype(bool)
    a["quotes"] = np.where(a.on_contract, 3, 1)  # contract call-offs carry the tender's quotes
    a["payment_terms_days"] = a.supplier_id.map(md.suppliers.set_index("supplier_id").payment_terms_days)
    chk = check_pos(a.drop(columns=[c for c in ("paid_date",) if c in a]), md.suppliers, pol)
    blocked = set(risk[risk.blocked].supplier_id)
    chk["blocked_supplier"] = chk.supplier_id.isin(blocked)
    chk["needs_approval"] = chk.po_value > pol["auto_approve_limit_inr"]
    chk["policy_ok"] = ~(chk.any_violation | chk.blocked_supplier)
    ok_share = float(chk.policy_ok.mean())
    r.add("auto_po_compliance", "Auto-POs passing policy checks", ok_share, unit="%", fmt="pct1", target=0.95)
    r.add("auto_po_split_flags", "Auto-POs flagged as split (consolidate)", int(chk.split_po.sum()), unit="count", fmt="int", higher_is_better=False)
    r.add("auto_po_needs_approval", "Auto-POs above auto-approval limit", int(chk.needs_approval.sum()), unit="count", fmt="int")
    r.tables["auto_po_review"] = chk
    env = bus.get("procurement")
    env.kpis.update({k.id: k.value for k in r.kpis})
    env.interfaces["auto_po_review"] = chk
    bus.publish(env)
    return r
