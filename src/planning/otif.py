"""OTIF tracking with Six Sigma control limits (Output 2, Module 4).

Outbound OTIF (customer orders) by month and channel on an individuals chart; months more than
2 sigma below the 12-month mean are flagged for root-cause review. Inbound OTIF per supplier comes
from purchase-order receipts and feeds the procurement scorecard (delivery dimension).
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def classify(otif: float, targets: dict[str, float]) -> str:
    if otif >= targets["world_class"]:
        return "World class"
    return "Acceptable" if otif >= targets["acceptable"] else "At risk"


def outbound_otif(orders: pd.DataFrame, targets: dict[str, float]) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, float]]:
    o = orders.copy()
    o["otif"] = o.on_time & o.in_full
    o["month"] = o.order_date.dt.to_period("M").dt.to_timestamp()
    monthly = o.groupby("month", as_index=False).agg(
        orders=("order_id", "count"), otif=("otif", "mean"), on_time=("on_time", "mean"), in_full=("in_full", "mean")
    )
    mean, sd = monthly.otif.mean(), monthly.otif.std(ddof=1)
    monthly["center"] = mean
    monthly["lcl_2s"] = mean - 2 * sd
    monthly["lcl_3s"] = mean - 3 * sd
    monthly["ucl_3s"] = min(1.0, mean + 3 * sd)
    monthly["flag"] = monthly.otif < monthly.lcl_2s
    monthly["band"] = [classify(x, targets) for x in monthly.otif]
    by_channel = o.groupby("channel", as_index=False).agg(orders=("order_id", "count"), otif=("otif", "mean"))
    q = o.order_date.dt.quarter
    summary = {
        "otif_12m": float(o.otif.mean()),
        "otif_q4": float(o[q == 4].otif.mean()),
        "otif_q3": float(o[q == 3].otif.mean()),
        "flagged_months": int(monthly.flag.sum()),
        "sigma": float(sd),
    }
    return monthly, by_channel, summary


def inbound_otif(po: pd.DataFrame, grace_days: float = 1.0) -> pd.DataFrame:
    p = po.copy()
    p["on_time"] = (p.receipt_date - p.promised_date).dt.total_seconds() / 86400 <= grace_days
    p["in_full"] = p.received_qty >= 0.98 * p.quantity
    p["otif"] = p.on_time & p.in_full
    p["lead_days"] = (p.receipt_date - p.po_date).dt.total_seconds() / 86400
    p["quarter"] = p.po_date.dt.year.astype(str) + "-Q" + p.po_date.dt.quarter.astype(str)
    return p


def supplier_lead_times(po_flags: pd.DataFrame, as_of: pd.Timestamp, window_days: int = 365) -> pd.DataFrame:
    recent = po_flags[po_flags.po_date >= as_of - pd.Timedelta(days=window_days)]
    g = (
        recent.groupby("supplier_id")
        .lead_days.agg(["mean", "std", "count"])
        .rename(columns={"mean": "lt_mean_days", "std": "lt_sd_days", "count": "receipts"})
    )
    g["lt_sd_days"] = g.lt_sd_days.fillna(g.lt_mean_days * 0.2)
    return g.reset_index()


def x_bar_limits(values: np.ndarray) -> dict[str, float]:
    mr = np.abs(np.diff(values))
    sigma = mr.mean() / 1.128 if len(mr) else 0.0
    c = float(values.mean())
    return {"center": c, "ucl": c + 3 * sigma, "lcl": c - 3 * sigma, "sigma": float(sigma)}
