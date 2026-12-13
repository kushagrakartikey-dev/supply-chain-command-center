"""Cross-module flow ledger: every interface that crosses a module boundary, with the INR value it carries.

This is what the dependency Sankey draws. Each value is computed from published tables, never typed in.
"""

from __future__ import annotations

import pandas as pd

from src.shared.kpi import ModuleResult


def ledger(results: dict[str, ModuleResult]) -> pd.DataFrame:
    inv, pro, src = results["inventory"], results["procurement"], results["sourcing"]
    p = inv.tables["sku_policy"]
    tco = pro.tables["tco"]
    spend = tco.annual_spend_inr.sum()
    brk = pro.extras["tco_breakdown"]
    route = inv.tables["sku_routing"]
    auto = inv.tables["auto_pos"]
    kj = src.tables["kraljic"]
    review = pro.tables.get("auto_po_review", pd.DataFrame())
    lt_share = inv.kpi("ss_lt_variability_share").value
    blocked_cogs = float((p.cogs_week * 52)[p.routing_reason.str.startswith("primary blocked")].sum())
    rows = [
        (
            "planning",
            "inventory",
            "Forecast mean + error sigma -> safety stock & ROP",
            float(p.ss_value.sum() * (1 - lt_share)),
            f"{len(p)} SKUs; ensemble sigma sizes {1 - lt_share:.0%} of safety stock",
        ),
        (
            "logistics",
            "inventory",
            "Lane transit + dwell variability -> safety stock",
            float(p.ss_value.sum() * lt_share),
            f"lead-time variability drives {lt_share:.0%} of safety stock",
        ),
        (
            "logistics",
            "procurement",
            "Inbound freight & carbon per lane -> TCO",
            float((brk["freight_duty"] + brk["carbon"]) / brk["price"] * spend),
            "freight, duty and carbon components of supplier TCO",
        ),
        (
            "process",
            "procurement",
            "Incoming Cpk -> quality failure cost in TCO",
            float(brk["quality"] / brk["price"] * spend),
            "expected nonconformance cost from supplier Cpk",
        ),
        (
            "procurement",
            "inventory",
            "Supplier risk + grade -> replenishment routing",
            blocked_cogs,
            f"{int(route.routing_reason.str.startswith('primary blocked').sum())} SKUs moved off blocked suppliers (annual COGS)",
        ),
        (
            "procurement",
            "sourcing",
            "Failure probability -> Kraljic supply-risk axis",
            float(kj.loc[kj.moved_by_risk_feed, "annual_spend"].sum()),
            f"{int(kj.moved_by_risk_feed.sum())} categories change quadrant (annual spend)",
        ),
        ("procurement", "sourcing", "TCO -> award LP re-allocation", float(src.kpi("l4_tco_cr").value * 1e7), "TCO-driven savings lever"),
        (
            "inventory",
            "procurement",
            "ROP breaches -> auto-POs audited by policy engine",
            float(auto.po_value.sum()) if len(auto) else 0.0,
            f"{len(auto)} auto-POs; {review.policy_ok.mean():.0%} pass" if len(review) else "no auto-POs",
        ),
        (
            "inventory",
            "sourcing",
            "Auto-POs to uncontracted suppliers -> contract pipeline",
            float(src.kpi("auto_po_uncontracted_cr").value * 1e7),
            "contracting gap surfaced by automation",
        ),
        (
            "planning",
            "procurement",
            "Capacity breaches -> supplier review",
            float(results["planning"].tables["capacity_alerts"].shortfall_units.sum() * p.unit_cost.median()),
            "shortfall valued at median unit cost",
        ),
    ]
    return pd.DataFrame(rows, columns=["source", "target", "interface", "value_inr", "detail"])
