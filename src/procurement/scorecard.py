"""Quarterly supplier scorecards (Output 4, Module 2).

Quality 30% - incoming-inspection Cpk per quarter (Output 3 method); in-full rate for indirect suppliers
Delivery 25% - inbound OTIF per quarter from PO receipts
Cost 25%    - price paid versus the category median for the same month
Service 10% - responsiveness index (synthetic survey score)
ESG 10%     - ESG rating
Grades A (>=85), B (>=70), C (>=55), D (<55); D triggers a supplier review. Trend = slope of the last
four quarterly scores (improving / declining beyond +-3 points a quarter, else stable).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.process.capability import _x, capability
from src.shared.stats import clamp_score


def _q(dates: pd.Series) -> pd.Series:
    return dates.dt.year.astype(str) + "-Q" + dates.dt.quarter.astype(str)


def quarterly_scorecards(po_flags: pd.DataFrame, inspection: pd.DataFrame, suppliers: pd.DataFrame, pol: dict, seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed + 11)
    p = po_flags.copy()
    p["quarter"] = _q(p.po_date)
    p["month"] = p.po_date.dt.to_period("M")
    p["rel_price"] = p.unit_price / p.groupby(["category_id", "month"]).unit_price.transform("median")
    deliv = (
        p.groupby(["supplier_id", "quarter"])
        .agg(otif=("otif", "mean"), in_full=("in_full", "mean"), rel_price=("rel_price", "median"), spend=("po_value", "sum"))
        .reset_index()
    )
    ins = inspection.copy()
    ins["quarter"] = _q(ins.lot_month)
    quarters = sorted(ins.quarter.unique())
    qrows = []
    for sid, gs in ins.groupby("supplier_id"):
        for i, q in enumerate(quarters):  # Cpk on a rolling two-quarter window of lots (6 lots x 5 parts)
            g = gs[gs.quarter.isin(quarters[max(0, i - 1) : i + 1])]
            if len(g) >= 2:
                qrows.append({"supplier_id": sid, "quarter": q, "cpk_q": capability(_x(g), float(g.lsl.iloc[0]), float(g.usl.iloc[0]))["cpk"]})
    qual = pd.DataFrame(qrows)
    sc = deliv.merge(qual, on=["supplier_id", "quarter"], how="left").merge(
        suppliers[["supplier_id", "supplier_name", "category_id", "service_score", "esg_score"]], on="supplier_id"
    )
    sc["quality"] = np.where(
        sc.cpk_q.notna(), [clamp_score(x, 0.5, 1.5) if pd.notna(x) else 0 for x in sc.cpk_q], [clamp_score(x, 0.85, 0.99) for x in sc.in_full]
    )
    sc["delivery"] = [clamp_score(x, 0.60, 0.96) for x in sc.otif]
    sc["cost"] = [clamp_score(-x, -1.12, -0.94) for x in sc.rel_price]
    sc["service"] = np.clip(sc.service_score + rng.normal(0, 4, len(sc)), 0, 100)
    sc["esg"] = sc.esg_score
    w = pol["scorecard_weights"]
    sc["score"] = sum(sc[k] * v for k, v in w.items())
    bands = pol["grade_bands"]
    sc["grade"] = np.select([sc.score >= bands["A"], sc.score >= bands["B"], sc.score >= bands["C"]], ["A", "B", "C"], "D")
    sc = sc.sort_values(["supplier_id", "quarter"])

    def slope(v: pd.Series) -> float:
        y = v.to_numpy()[-4:]
        return float(np.polyfit(np.arange(len(y)), y, 1)[0]) if len(y) >= 3 else 0.0

    tr = sc.groupby("supplier_id").score.apply(slope).rename("trend_slope")
    sc = sc.merge(tr, on="supplier_id")
    sc["trend"] = np.select([sc.trend_slope > 3.0, sc.trend_slope < -3.0], ["Improving", "Declining"], "Stable")
    return sc.drop(columns=["service_score", "esg_score"])


def latest_scorecard(sc: pd.DataFrame) -> pd.DataFrame:
    """Each active supplier's most recent scored quarter (within the last four) and the one before it."""
    quarters = sorted(sc.quarter.unique())
    recent = sc[sc.quarter.isin(quarters[-4:])].sort_values(["supplier_id", "quarter"])
    cur = recent.groupby("supplier_id").tail(1).copy()
    prev = recent.groupby("supplier_id").nth(-2)[["supplier_id", "score", "grade"]].rename(columns={"score": "score_prev", "grade": "grade_prev"})
    cur = cur.merge(prev, on="supplier_id", how="left")
    cur["rank"] = cur.score.rank(ascending=False, method="min").astype(int)
    cur["review_flag"] = cur.grade == "D"
    return cur.sort_values("rank")
