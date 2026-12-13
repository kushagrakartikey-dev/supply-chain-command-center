"""Output 1 - Strategic sourcing engine.

Consumes ``procurement.supplier_risk`` / ``scorecard_latest`` / ``tco`` / ``annual_spend`` and
``inventory.auto_pos`` and publishes the sourcing contract (addressable savings levers, Kraljic map,
contract pipeline). Addressable savings are built from four independently priced levers:

L1 contract price-to-benchmark (renewals in the next 12 months, at the configured capture rate)
L2 maverick elimination (Output 4 policy leakage, at the capture rate)
L3 tail consolidation (tail-supplier spend x consolidation rate)
L4 TCO-driven re-allocation (award LP on Output 4 TCO)
"""

from __future__ import annotations

import pandas as pd

from src.shared.config import Settings
from src.shared.contracts import Contract, ContractBus
from src.shared.kpi import ModuleResult
from src.shared.master_data import MasterData
from src.shared.stats import clamp_score

from .analysis import award_lp, contract_pipeline, hhi, kraljic, leverage, pvm, spend_cube, tail_spend


def run(md: MasterData, s: Settings, bus: ContractBus) -> ModuleResult:
    cfg = s["sourcing"]
    risk = bus.interface("procurement", "supplier_risk")
    latest = bus.interface("procurement", "scorecard_latest")
    tco = bus.interface("procurement", "tco")
    spend = bus.interface("procurement", "annual_spend")
    leak = bus.get("procurement").kpis["procurement.policy_leakage_cr"] * 1e7
    auto = bus.interface("inventory", "auto_pos")
    sku_pol = bus.interface("inventory", "sku_policy")

    po = md.po_lines
    cube = spend_cube(po, md.suppliers, s.as_of)
    hh = hhi(po, s.as_of, cfg["hhi_threshold"])
    decomposition = pvm(po)
    tail = tail_spend(po, s.as_of, cfg["tail_share"])
    sku_cogs = (sku_pol.cogs_week * 52).groupby(sku_pol.category_id).sum()
    kj = kraljic(md.categories, hh, risk, spend, md.suppliers, md.countries, sku_cogs)
    lev = leverage(md.suppliers, latest, risk, kj, spend, md.contracts, md.supplier_monthly, s.as_of)
    pipe = contract_pipeline(md.contracts, md.suppliers, risk, s.as_of, cfg["renegotiation_capture"])
    award = award_lp(tco, risk, md.supplier_monthly, cfg["award_max_shift"], cfg["award_concentration_cap"])

    total = float(spend.sum())
    l1 = float(pipe[pipe.days_to_expiry <= 365].savings_opportunity_inr.sum())
    l2 = leak * cfg["maverick_capture"]
    l3 = float(tail[tail.is_tail].spend_12m.sum()) * cfg["tail_consolidation_rate"]
    l4 = float(award.groupby("category_id").category_saving_inr.first().clip(lower=0).sum())
    levers = pd.DataFrame(
        [
            {"lever": "L1 Contract price-to-benchmark", "saving_inr": l1},
            {"lever": "L2 Maverick spend elimination", "saving_inr": l2},
            {"lever": "L3 Tail-spend consolidation", "saving_inr": l3},
            {"lever": "L4 TCO-driven re-allocation", "saving_inr": l4},
        ]
    )
    levers["share_of_spend"] = levers.saving_inr / total
    addressable = float(levers.saving_inr.sum())
    active = md.contracts[md.contracts.end_date >= s.as_of]
    covered = float(spend.reindex(active.supplier_id.unique()).fillna(0).sum() / total)
    auto_off = auto[~auto.supplier_id.isin(set(active.supplier_id))] if len(auto) else auto
    by_q = pipe.groupby("expiry_quarter", as_index=False).savings_opportunity_inr.sum()

    r = ModuleResult("sourcing")
    r.add(
        "addressable_savings_pct",
        "Addressable savings identified",
        addressable / total,
        unit="%",
        fmt="pct1",
        target=cfg["savings_target"],
        headline=True,
        description="Four independently priced levers over 12-month addressable spend.",
    )
    r.add("addressable_savings_cr", "Addressable savings (annual)", addressable / 1e7, unit="INR Cr", fmt="inr_cr")
    for i, (k, lab) in enumerate(
        (
            ("l1_contract_cr", "Contract renegotiation (12 months)"),
            ("l2_maverick_cr", "Maverick elimination"),
            ("l3_tail_cr", "Tail consolidation"),
            ("l4_tco_cr", "TCO-driven re-allocation"),
        )
    ):
        r.add(k, lab, levers.saving_inr.iat[i] / 1e7, unit="INR Cr", fmt="inr_cr")
    r.add("categories_mapped", "Categories with Kraljic strategy", float(kj.quadrant.notna().mean()), unit="%", fmt="pct0", target=1.0)
    r.add("hhi_flagged", "Categories above HHI 0.25", int(kj.concentration_flag.sum()), unit="count", fmt="int", higher_is_better=False)
    r.add("strategic_categories", "Strategic categories", int((kj.quadrant == "Strategic").sum()), unit="count", fmt="int")
    r.add("quadrant_moves", "Categories moved by live supplier-risk feed", int(kj.moved_by_risk_feed.sum()), unit="count", fmt="int")
    r.add("kmeans_agreement", "K-means audit agreement with rule quadrants", kj.attrs["kmeans_agreement"], unit="%", fmt="pct0")
    r.add("contract_coverage", "Spend with suppliers under active contract", covered, unit="%", fmt="pct1", target=0.85)
    r.add(
        "contracts_critical",
        "Contracts expired or expiring in 90 days",
        int(pipe.urgency.isin(["Expired", "Critical"]).sum()),
        unit="count",
        fmt="int",
        higher_is_better=False,
    )
    r.add("buyer_favourable", "Top suppliers where buyer holds leverage", int((lev.position == "Buyer-favourable").sum()), unit="count", fmt="int")
    r.add(
        "supplier_favourable",
        "Top suppliers where supplier holds leverage",
        int((lev.position == "Supplier-favourable").sum()),
        unit="count",
        fmt="int",
        higher_is_better=False,
    )
    r.add(
        "auto_po_uncontracted_cr",
        "Auto-PO value to uncontracted suppliers (90 days)",
        float(auto_off.po_value.sum() / 1e7) if len(auto_off) else 0.0,
        unit="INR Cr",
        fmt="inr_cr",
        higher_is_better=False,
    )

    r.score_parts = {
        "savings": clamp_score(addressable / total, 0.02, cfg["savings_target"]),
        "coverage": clamp_score(covered, 0.5, 0.85),
        "concentration": clamp_score(-int(((kj.quadrant == "Strategic") & kj.concentration_flag).sum()), -6, 0),
    }
    r.score = 0.45 * r.score_parts["savings"] + 0.35 * r.score_parts["coverage"] + 0.20 * r.score_parts["concentration"]
    r.score_today = 0.45 * 0.0 + 0.35 * r.score_parts["coverage"] + 0.20 * r.score_parts["concentration"]  # nothing captured yet
    r.tables = {
        "spend_cube": cube,
        "hhi": hh,
        "pvm": decomposition,
        "tail_spend": tail,
        "kraljic": kj,
        "negotiation": lev,
        "contract_pipeline": pipe,
        "pipeline_by_quarter": by_q,
        "award_lp": award,
        "savings_levers": levers,
    }
    r.extras = {"addressable_inr": addressable, "spend_inr": total}
    bus.publish(Contract("sourcing", {k.id: k.value for k in r.kpis}, {"kraljic": kj, "levers": levers, "contract_pipeline": pipe}))
    return r
