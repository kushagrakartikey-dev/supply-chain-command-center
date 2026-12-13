"""PO compliance and maverick-buying detection (Output 4, Module 1).

Six named policy rules, each auditable to a clause, each priced as policy leakage in INR:

R1 missing quotes   - PO above the 3-quote threshold with fewer than 3 quotes
R2 off-contract     - bought off contract, or price above contract price + tolerance
R3 non-preferred    - category has a preferred supplier but the PO went elsewhere
R4 split PO         - same buyer + supplier, POs inside the split window, each priced just under the
                      approval limit (>= split floor), together above it
R5 single source    - PO above the single-source threshold placed on a single quote
R6 late payment     - paid after terms + 5 days (statutory compound interest for MSMEs)

The same ``check_pos`` function audits the replenishment engine's auto-generated POs (Output 5 ->
Output 4), so automated buying is held to the same policy as people.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

RULES = ["missing_quotes", "off_contract", "non_preferred", "split_po", "single_source", "late_payment"]


def check_pos(po: pd.DataFrame, suppliers: pd.DataFrame, pol: dict) -> pd.DataFrame:
    p = po.copy()
    s = suppliers.set_index("supplier_id")
    tol = pol["off_contract_tolerance"]
    p["missing_quotes"] = (p.po_value > pol["three_quote_threshold_inr"]) & (p.quotes < 3)
    p["off_contract"] = (~p.on_contract) | (p.unit_price > p.contract_price * (1 + tol))
    has_pref = suppliers.groupby("category_id").preferred.any()
    p["non_preferred"] = (~p.preferred_supplier) & p.category_id.map(has_pref).fillna(False).astype(bool)
    p["single_source"] = (p.po_value > pol["single_source_threshold_inr"]) & (p.quotes <= 1)
    # split POs: rolling window per buyer-supplier
    p = p.sort_values("po_date").reset_index(drop=True)
    p["split_po"] = False
    lim, win = pol["approval_limit_inr"], pd.Timedelta(days=pol["split_window_days"])
    near = p[(p.po_value < lim) & (p.po_value >= pol["split_floor_share"] * lim)]  # priced just under the limit
    for _, g in near.groupby(["buyer_id", "supplier_id"]):
        if len(g) < 2:
            continue
        dates, vals, idx = g.po_date.to_numpy(), g.po_value.to_numpy(), g.index.to_numpy()
        j = 0
        for i in range(len(g)):
            while dates[i] - dates[j] > win:
                j += 1
            if i > j and vals[j : i + 1].sum() > lim:
                p.loc[idx[j : i + 1], "split_po"] = True
    if "paid_date" in p:
        days_late = (p.paid_date - p.invoice_date).dt.total_seconds() / 86400 - p.payment_terms_days
        p["days_late"] = days_late.clip(lower=0).fillna(0)
        p["late_payment"] = p.days_late > 5
    else:
        p["days_late"] = 0.0
        p["late_payment"] = False

    rates = pol["leakage_rates"]
    msme = p.supplier_id.map(s.msme).fillna(False).astype(bool)
    interest = np.where(msme, pol["late_payment_interest"]["msme"], pol["late_payment_interest"]["other"])
    premium = np.clip(p.unit_price - p.contract_price, 0, None) * p.quantity
    p["leak_off_contract"] = np.where(p.off_contract, premium, 0.0)
    p["leak_missing_quotes"] = np.where(p.missing_quotes, p.po_value * rates["missing_quotes"], 0.0)
    p["leak_split_po"] = np.where(p.split_po, p.po_value * rates["split_po"], 0.0)
    p["leak_non_preferred"] = np.where(p.non_preferred & ~p.off_contract, p.po_value * rates["non_preferred"], 0.0)
    p["leak_late_payment"] = np.where(p.late_payment, p.po_value * ((1 + interest / 12) ** (p.days_late / 30.4) - 1), 0.0)
    p["leakage_inr"] = p[[c for c in p.columns if c.startswith("leak_")]].sum(axis=1)
    sev = pol["compliance_severity"]
    p["severity"] = np.clip(sum(p[r].astype(float) * sev[r] for r in RULES), 0, 1)
    p["any_violation"] = p[RULES].any(axis=1)
    return p


def compliance_scores(flags: pd.DataFrame, by: str) -> pd.DataFrame:
    """Value-weighted compliance score 0-100: 100 x (1 - severity-weighted share of spend in violation)."""
    g = (
        flags.assign(w=flags.po_value * flags.severity)
        .groupby(by)
        .agg(
            spend=("po_value", "sum"),
            weighted=("w", "sum"),
            pos=("po_id", "count"),
            violations=("any_violation", "sum"),
            leakage_inr=("leakage_inr", "sum"),
            off_contract_share=("off_contract", "mean"),
        )
        .reset_index()
    )
    g["score"] = 100 * (1 - g.weighted / g.spend)
    g["band"] = np.select([g.score >= 90, g.score >= 80], ["Compliant", "Watch"], "Non-compliant")
    return g.drop(columns="weighted").sort_values("score")


def leakage_summary(flags: pd.DataFrame) -> pd.DataFrame:
    rows = [
        {
            "rule": r,
            "pos": int(flags[r].sum()),
            "spend_inr": float(flags.loc[flags[r], "po_value"].sum()),
            "leakage_inr": float(flags[f"leak_{r}"].sum()) if f"leak_{r}" in flags else 0.0,
        }
        for r in RULES
    ]
    return pd.DataFrame(rows).sort_values("leakage_inr", ascending=False)
