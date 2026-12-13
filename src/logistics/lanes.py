"""Inbound lane model: transit lead time, freight and carbon per supplier lane (Output 6 -> 4, 5).

Transit time is measured from advance shipping notice (dispatch) to goods receipt at Bhiwandi DC on
the last 12 months of purchase orders; DC receiving and put-away dwell (config) is added on top.
Freight is road tonne-km for domestic lanes and sea freight + port-to-DC drayage for imports; carbon
uses a road emission factor per tonne-km and a sea factor per tonne-km.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

SEA_KM_PER_DAY = 480.0
SEA_KG_CO2_PER_TKM = 0.012
DWELL_MEAN_DAYS, DWELL_SD_DAYS = 0.6, 0.3


def lane_model(
    po: pd.DataFrame,
    suppliers: pd.DataFrame,
    countries: pd.DataFrame,
    cfg: dict,
    as_of: pd.Timestamp,
    dwell_mean: float = DWELL_MEAN_DAYS,
    dwell_sd: float = DWELL_SD_DAYS,
) -> pd.DataFrame:
    recent = po[po.po_date >= as_of - pd.Timedelta(days=365)].copy()
    recent["transit_days"] = (recent.receipt_date - recent.dispatch_date).dt.total_seconds() / 86400
    recent["dispatch_days"] = (recent.dispatch_date - recent.po_date).dt.total_seconds() / 86400
    g = (
        recent.groupby("supplier_id")
        .agg(
            transit_mean_days=("transit_days", "mean"),
            transit_sd_days=("transit_days", "std"),
            dispatch_mean_days=("dispatch_days", "mean"),
            dispatch_sd_days=("dispatch_days", "std"),
            receipts=("po_id", "count"),
        )
        .reset_index()
    )
    s = suppliers.merge(countries[["code", "transit"]], left_on="country", right_on="code", how="left").merge(g, on="supplier_id", how="left")
    s["transit_mean_days"] = s.transit_mean_days.fillna(s.transit_days_nominal)
    s["transit_sd_days"] = s.transit_sd_days.fillna(0.25 * s.transit_mean_days)
    s["dispatch_mean_days"] = s.dispatch_mean_days.fillna(s.base_lead_time_days)
    s["dispatch_sd_days"] = s.dispatch_sd_days.fillna(s.base_lead_time_days * s.lead_time_cv)
    s["dwell_mean_days"] = dwell_mean
    s["dwell_sd_days"] = dwell_sd
    s["lane_mean_days"] = s.transit_mean_days + s.dwell_mean_days
    s["lane_sd_days"] = np.sqrt(s.transit_sd_days**2 + s.dwell_sd_days**2)
    domestic = s.country == "IN"
    road_km = np.where(domestic, s.road_km_to_dc, 40.0)
    sea_km = np.where(domestic, 0.0, s.transit.fillna(0) * SEA_KM_PER_DAY)
    s["freight_inr_per_kg"] = road_km * cfg["inbound_cost_per_tkm"] / 1000 + np.where(domestic, 0.0, cfg["sea_cost_per_kg"])
    s["carbon_kg_per_kg"] = road_km * cfg["carbon_kg_per_tkm"] / 1000 + sea_km * SEA_KG_CO2_PER_TKM / 1000
    s["mode"] = np.where(domestic, "Road", "Sea + road")
    return s[
        [
            "supplier_id",
            "country",
            "mode",
            "road_km_to_dc",
            "dispatch_mean_days",
            "dispatch_sd_days",
            "transit_mean_days",
            "transit_sd_days",
            "dwell_mean_days",
            "dwell_sd_days",
            "lane_mean_days",
            "lane_sd_days",
            "freight_inr_per_kg",
            "carbon_kg_per_kg",
            "receipts",
        ]
    ]
