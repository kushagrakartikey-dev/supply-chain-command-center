"""Consensus demand planning and supply-capacity constraints (Output 2, Modules 2-3).

Three input streams: the statistical ensemble baseline, commercial overrides, and supplier capacity.
Overrides deviating more than the threshold from the statistical forecast need a justification; the
configured rule (conservative / balanced / aggressive) decides how much of each is accepted. Supplier
weekly capacity acts as a ceiling; any week where planned demand exceeds it raises an alert with the
number of weeks of warning before the shortfall.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

REASONS = [
    "Dealer network expansion",
    "Fleet-operator tender",
    "E-commerce campaign",
    "Competitor stock-out",
    "Price increase pre-buy",
    "Monsoon readiness push",
    "Regional distributor onboarding",
]


def commercial_overrides(forecast: pd.DataFrame, skus: pd.DataFrame, seed: int, n: int = 45) -> pd.DataFrame:
    rng = np.random.default_rng(seed + 7)
    pick = skus.sample(n, random_state=seed + 7).sku_id.tolist()
    rows = []
    for sku in pick:
        dev = float(np.clip(rng.normal(0.16, 0.17), -0.3, 0.7))
        weeks = int(rng.integers(4, 13))
        rows.append(
            {
                "sku_id": sku,
                "override_pct": round(dev, 4),
                "from_horizon": int(rng.integers(1, 4)),
                "weeks": weeks,
                "reason": str(rng.choice(REASONS)),
                "justified": bool(rng.random() < 0.55),
            }
        )
    return pd.DataFrame(rows)


def accepted_share(dev: float, justified: bool, threshold: float, rule: str) -> float:
    if abs(dev) <= threshold:
        return 1.0
    if rule == "aggressive":
        return 1.0
    if rule == "conservative":
        return 0.5 if justified else threshold / abs(dev)
    return 1.0 if justified else threshold / abs(dev)  # balanced: unjustified overrides capped at threshold


def build_consensus(
    forecast: pd.DataFrame,
    overrides: pd.DataFrame,
    skus: pd.DataFrame,
    suppliers: pd.DataFrame,
    supplier_monthly: pd.DataFrame,
    demand: pd.DataFrame,
    threshold: float,
    rule: str,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, dict[str, float]]:
    fc = forecast[["sku_id", "week_idx", "week_start", "horizon", "forecast"]].copy()
    ov = overrides.copy()
    ov["flagged"] = ov.override_pct.abs() > threshold
    ov["accepted_share"] = [accepted_share(d, j, threshold, rule) for d, j in zip(ov.override_pct, ov.justified, strict=True)]
    ov["applied_pct"] = ov.override_pct * ov.accepted_share
    fc = fc.merge(ov[["sku_id", "override_pct", "applied_pct", "from_horizon", "weeks"]], on="sku_id", how="left")
    active = fc.horizon.between(fc.from_horizon.fillna(99), fc.from_horizon.fillna(99) + fc.weeks.fillna(0) - 1)
    fc["requested"] = fc.forecast * (1 + np.where(active, fc.override_pct.fillna(0), 0))
    fc["after_override"] = fc.forecast * (1 + np.where(active, fc.applied_pct.fillna(0), 0))

    # supplier capacity: historical average weekly units supplied x headroom implied by utilisation
    sk = skus[["sku_id", "primary_supplier_id", "unit_cost"]]
    hist = demand[demand.week_idx >= demand.week_idx.max() - 25].groupby("sku_id").sales.mean().rename("hist_units")
    sk = sk.merge(hist, on="sku_id")
    util = supplier_monthly.sort_values("month_end").groupby("supplier_id").capacity_utilisation.last()
    sup_hist = sk.groupby("primary_supplier_id").hist_units.sum()
    headroom = ((1 - util) / util).reindex(sup_hist.index).fillna(0.3).clip(0.05, 0.9)
    capacity = (sup_hist * (1 + headroom)).rename("capacity_units")
    fc = fc.merge(sk[["sku_id", "primary_supplier_id", "unit_cost"]], on="sku_id")
    load = fc.groupby(["primary_supplier_id", "week_idx", "week_start", "horizon"], as_index=False).after_override.sum()
    load = load.merge(capacity, left_on="primary_supplier_id", right_index=True)
    load["utilisation"] = load.after_override / load.capacity_units
    load["cap_factor"] = np.minimum(1.0, load.capacity_units / np.maximum(load.after_override, 1e-9))
    fc = fc.merge(load[["primary_supplier_id", "week_idx", "cap_factor"]], on=["primary_supplier_id", "week_idx"])
    fc["consensus"] = fc.after_override * fc.cap_factor
    for c in ("requested", "after_override", "consensus"):
        fc[c] = fc[c].round(2)

    alerts = load[load.utilisation > 1.0].copy()
    alerts["shortfall_units"] = (alerts.after_override - alerts.capacity_units).round(1)
    alerts = alerts.merge(suppliers[["supplier_id", "supplier_name", "category_id"]], left_on="primary_supplier_id", right_on="supplier_id")
    first = alerts.groupby("supplier_id").horizon.min().rename("first_breach_week")
    alerts = alerts.merge(first, on="supplier_id")
    alerts = alerts[
        [
            "supplier_id",
            "supplier_name",
            "category_id",
            "week_start",
            "horizon",
            "first_breach_week",
            "after_override",
            "capacity_units",
            "utilisation",
            "shortfall_units",
        ]
    ].sort_values(["horizon", "supplier_id"])

    v = lambda col: float((fc[col] * fc.unit_cost).sum())  # noqa: E731 - value at cost (INR)
    rejected = float(((fc.requested - fc.after_override) * fc.unit_cost).sum())
    waterfall = {
        "statistical": v("forecast"),
        "override_requested": v("requested") - v("forecast"),
        "override_rejected": -rejected,
        "supply_cap": -(v("after_override") - v("consensus")),
        "consensus": v("consensus"),
    }
    plan = fc[["sku_id", "week_idx", "week_start", "horizon", "forecast", "requested", "after_override", "consensus"]]
    return plan, ov, alerts, waterfall
