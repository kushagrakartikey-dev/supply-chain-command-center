"""Seven-component total cost of ownership per supplier (Output 4, Module 3).

All components are expressed per INR 1 of category-benchmark price so suppliers in a category are
directly comparable:

1 purchase price     supplier price index (1.00 = category benchmark)
2 freight & duty     inbound INR/kg from the lane model (Output 6) x kg per INR + import duty
3 quality failure    expected ppm from incoming Cpk (Output 3) x cost multiple of a nonconformance
4 inventory carrying pipeline + lead-time-variability buffer days (Output 6 lanes) x holding rate
5 working capital    credit-term benefit versus a 30-day baseline at WACC (negative = benefit)
6 risk premium       60-180 day failure probability (risk model) x disruption cost share
7 carbon             kg CO2 per kg (Output 6 lanes) x kg per INR x internal carbon price

TCO-rank versus price-rank divergence marks negotiation (or switching) opportunities; the tornado
swings each driver +-20% and records the change in spend-weighted TCO.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

COMPONENTS = ["price", "freight_duty", "quality", "carrying", "working_capital", "risk", "carbon"]
LABELS = {
    "price": "Purchase price",
    "freight_duty": "Freight & duty",
    "quality": "Quality failure",
    "carrying": "Inventory carrying",
    "working_capital": "Working capital",
    "risk": "Risk premium",
    "carbon": "Carbon",
}


def kg_per_inr(skus: pd.DataFrame, categories: pd.DataFrame, default_per_k: float) -> pd.Series:
    dens = (skus.weight_kg / skus.unit_cost).groupby(skus.category_id).median()
    ids = categories.category_id
    return pd.Series(ids.map(dens).fillna(default_per_k / 1000).to_numpy(), index=ids.to_numpy())


def compute_tco(
    suppliers: pd.DataFrame,
    countries: pd.DataFrame,
    lanes: pd.DataFrame,
    quality: pd.DataFrame,
    risk: pd.DataFrame,
    density: pd.Series,
    spend: pd.Series,
    pol: dict,
    holding_rate: float,
) -> pd.DataFrame:
    s = (
        suppliers.merge(countries[["code", "duty"]], left_on="country", right_on="code")
        .merge(
            lanes[
                ["supplier_id", "dispatch_mean_days", "dispatch_sd_days", "lane_mean_days", "lane_sd_days", "freight_inr_per_kg", "carbon_kg_per_kg"]
            ],
            on="supplier_id",
        )
        .merge(quality[["supplier_id", "quality_cost_rate", "incoming_cpk"]], on="supplier_id", how="left")
        .merge(risk[["supplier_id", "p_fail"]], on="supplier_id", how="left")
    )
    s["kg_per_inr"] = s.category_id.map(density)
    p = s.price_index
    s["price"] = p
    s["freight_duty"] = s.freight_inr_per_kg * s.kg_per_inr + s.duty * p
    s["quality"] = s.quality_cost_rate.fillna(0.0) * p
    lt_days = s.dispatch_mean_days + s.lane_mean_days
    lt_sd = np.sqrt(s.dispatch_sd_days**2 + s.lane_sd_days**2)
    s["carrying"] = holding_rate * (lt_days + 1.65 * lt_sd) / 365 * p
    s["working_capital"] = (30 - s.payment_terms_days) / 365 * pol["wacc"] * p
    s["risk"] = s.p_fail.fillna(0.0) * pol["disruption_cost_share"] * p
    s["carbon"] = s.carbon_kg_per_kg * s.kg_per_inr * pol["carbon_price_inr_per_t"] / 1000 * p
    s["tco"] = s[COMPONENTS].sum(axis=1)
    s["tco_uplift"] = s.tco / s.price - 1
    s["annual_spend_inr"] = s.supplier_id.map(spend).fillna(0.0)
    s["price_rank"] = s.groupby("category_id").price.rank(method="min").astype(int)
    s["tco_rank"] = s.groupby("category_id").tco.rank(method="min").astype(int)
    s["rank_divergence"] = s.price_rank - s.tco_rank
    s["cheapest_price_not_tco"] = (s.price_rank == 1) & (s.tco_rank > 1)
    cat_best = s.groupby("category_id").tco.transform("min")
    s["switch_saving_inr"] = (s.tco - cat_best) / s.tco * s.annual_spend_inr
    return s[
        [
            "supplier_id",
            "supplier_name",
            "category_id",
            "country",
            *COMPONENTS,
            "tco",
            "tco_uplift",
            "incoming_cpk",
            "p_fail",
            "annual_spend_inr",
            "price_rank",
            "tco_rank",
            "rank_divergence",
            "cheapest_price_not_tco",
            "switch_saving_inr",
        ]
    ]


def tornado(tco: pd.DataFrame, swing: float = 0.20) -> pd.DataFrame:
    w = tco.annual_spend_inr / tco.annual_spend_inr.sum()
    base = float((tco.tco * w).sum())
    rows = []
    for c in COMPONENTS:
        comp = float((tco[c] * w).sum())
        rows.append(
            {
                "component": c,
                "label": LABELS[c],
                "low": base - swing * abs(comp),
                "high": base + swing * abs(comp),
                "base": base,
                "swing": 2 * swing * abs(comp),
            }
        )
    return pd.DataFrame(rows).sort_values("swing", ascending=False).reset_index(drop=True)


def spend_weighted_breakdown(tco: pd.DataFrame) -> dict[str, float]:
    w = tco.annual_spend_inr / tco.annual_spend_inr.sum()
    return {c: float((tco[c] * w).sum()) for c in [*COMPONENTS, "tco"]}
