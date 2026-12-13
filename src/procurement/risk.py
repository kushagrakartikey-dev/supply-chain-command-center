"""Supplier failure prediction with TreeSHAP explanations (Output 4, Module 4).

Monthly supplier snapshots; label = an observed failure event 60-180 days after the snapshot. Features
use only information available at the snapshot date: OTD and in-full trends from PO receipts, incoming
Cpk trend (Output 3 method), financial-health level and 3-month change, capacity utilisation and its
change, lead-time variability, country risk, single-source exposure and ESG.

Validation is out-of-time: train on snapshots up to Dec 2024, test on Jan-Jun 2025 (the last months
whose 180-day label window is fully observed). The production model is refit on every labelled month
and scores the Dec 2025 snapshot. SHAP values are exact TreeSHAP from XGBoost (``pred_contribs``).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.process.capability import _x

FEATURES = [
    "otd_3m",
    "otd_trend",
    "infull_3m",
    "cpk_3m",
    "cpk_trend",
    "fin_health",
    "fin_trend",
    "cap_util",
    "cap_trend",
    "lt_cv_6m",
    "country_risk",
    "single_source",
    "esg",
]
LABELS = {
    "otd_3m": "On-time delivery (3m)",
    "otd_trend": "OTD trend",
    "infull_3m": "In-full rate (3m)",
    "cpk_3m": "Incoming Cpk",
    "cpk_trend": "Cpk trend",
    "fin_health": "Financial health",
    "fin_trend": "Financial health trend",
    "cap_util": "Capacity utilisation",
    "cap_trend": "Utilisation trend",
    "lt_cv_6m": "Lead-time variability",
    "country_risk": "Country risk",
    "single_source": "Single-source share",
    "esg": "ESG score",
}


def build_panel(
    po_flags: pd.DataFrame, inspection: pd.DataFrame, monthly: pd.DataFrame, suppliers: pd.DataFrame, countries: pd.DataFrame, events: pd.DataFrame
) -> pd.DataFrame:
    p = po_flags.copy()
    p["month"] = p.po_date.dt.to_period("M").dt.to_timestamp("M")
    m_otd = (
        p.groupby(["supplier_id", "month"])
        .agg(otd=("on_time", "mean"), infull=("in_full", "mean"), n=("po_id", "count"), lt_mean=("lead_days", "mean"), lt_sdev=("lead_days", "std"))
        .reset_index()
    )
    ins = inspection.copy()
    ins["month"] = ins.lot_month
    cpk = []
    for (sid, m), g in ins.groupby(["supplier_id", "month"]):
        x = _x(g)
        sd = x.std(ddof=1)
        mu = x.mean()
        lsl, usl = float(g.lsl.iloc[0]), float(g.usl.iloc[0])
        cpk.append({"supplier_id": sid, "month": m, "cpk": min(usl - mu, mu - lsl) / (3 * max(sd, 1e-9))})
    cpk = pd.DataFrame(cpk)
    rows = []
    months = sorted(monthly.month_end.unique())
    cr = suppliers.merge(countries[["code", "country_risk"]], left_on="country", right_on="code")
    cat_spend = po_flags.groupby(["category_id", "supplier_id"]).po_value.sum()
    share = (cat_spend / cat_spend.groupby(level=0).transform("sum")).droplevel(0)
    for sid, g in monthly.groupby("supplier_id"):
        o = m_otd[m_otd.supplier_id == sid].set_index("month").reindex(months)
        c = cpk[cpk.supplier_id == sid].set_index("month").reindex(months) if len(cpk) else None
        g = g.set_index("month_end").reindex(months)
        otd = o.otd.rolling(3, min_periods=1).mean()
        inf = o.infull.rolling(3, min_periods=1).mean()
        ltcv = (o["lt_sdev"] / o["lt_mean"]).rolling(6, min_periods=1).mean()
        cp = c.cpk.rolling(3, min_periods=1).mean() if c is not None else pd.Series(np.nan, index=months)
        meta = cr[cr.supplier_id == sid].iloc[0]
        frame = pd.DataFrame(
            {
                "supplier_id": sid,
                "month_end": months,
                "otd_3m": otd.values,
                "otd_trend": (otd - otd.shift(3)).values,
                "infull_3m": inf.values,
                "cpk_3m": cp.values,
                "cpk_trend": (cp - cp.shift(3)).values,
                "fin_health": g.financial_health.values,
                "fin_trend": (g.financial_health - g.financial_health.shift(3)).values,
                "cap_util": g.capacity_utilisation.values,
                "cap_trend": (g.capacity_utilisation - g.capacity_utilisation.shift(3)).values,
                "lt_cv_6m": ltcv.values,
                "country_risk": meta.country_risk,
                "single_source": float(share.get(sid, 0.0)),
                "esg": meta.esg_score,
            }
        )
        rows.append(frame)
    panel = pd.concat(rows, ignore_index=True)
    ev = events[events.observed]
    panel["label"] = 0
    for e in ev.itertuples():
        win = (
            (panel.supplier_id == e.supplier_id)
            & (panel.month_end + pd.Timedelta(days=60) <= e.failure_date)
            & (panel.month_end + pd.Timedelta(days=180) >= e.failure_date)
        )
        panel.loc[win, "label"] = 1
    # snapshots inside a failure's 60-day blackout are neither positive nor clean negatives
    for e in ev.itertuples():
        black = (
            (panel.supplier_id == e.supplier_id)
            & (panel.month_end < e.failure_date + pd.Timedelta(days=90))
            & (panel.month_end + pd.Timedelta(days=60) > e.failure_date)
        )
        panel.loc[black, "label"] = -1
    return panel


def _model(rounds: int, seed: int):
    """Unweighted log-loss objective so predicted probabilities stay calibrated: they price the TCO risk
    premium, not just rank suppliers."""
    import xgboost as xgb

    return xgb.XGBClassifier(
        n_estimators=rounds,
        max_depth=3,
        learning_rate=0.05,
        subsample=0.8,
        colsample_bytree=0.8,
        min_child_weight=2,
        reg_lambda=2.0,
        eval_metric="logloss",
        tree_method="hist",
        n_jobs=2,
        random_state=seed,
    )


def _auc(y: np.ndarray, s: np.ndarray) -> float:
    pos, neg = s[y == 1], s[y == 0]
    if len(pos) == 0 or len(neg) == 0:
        return float("nan")
    order = np.argsort(np.r_[pos, neg])
    ranks = np.empty(len(order))
    ranks[order] = np.arange(1, len(order) + 1)
    return float((ranks[: len(pos)].sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg)))


def train_and_score(
    panel: pd.DataFrame, events: pd.DataFrame, as_of: pd.Timestamp, rounds: int, seed: int
) -> tuple[pd.DataFrame, dict, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    import xgboost as xgb

    labelled = panel[(panel.label >= 0) & (panel.month_end + pd.Timedelta(days=180) <= as_of)]
    train = labelled[labelled.month_end <= "2024-12-31"]
    test = labelled[labelled.month_end > "2024-12-31"]
    m = _model(rounds, seed)
    m.fit(train[FEATURES], train.label)
    s_test = m.predict_proba(test[FEATURES])[:, 1]
    auc = _auc(test.label.to_numpy(), s_test)
    # detection lead time: first month a later-failing supplier crosses the block threshold (0.30)
    tested = test.assign(score=s_test)
    ev = events[events.observed & (events.failure_date > "2025-01-31")]
    det = []
    for e in ev.itertuples():
        h = tested[(tested.supplier_id == e.supplier_id) & (tested.month_end < e.failure_date)]
        hit = h[h.score >= 0.30]
        det.append(
            {
                "supplier_id": e.supplier_id,
                "event_type": e.event_type,
                "failure_date": e.failure_date,
                "flagged": bool(len(hit)),
                "lead_days": float((e.failure_date - hit.month_end.min()).days) if len(hit) else np.nan,
            }
        )
    det = pd.DataFrame(det)
    thr = 0.30
    tp = int(((s_test >= thr) & (test.label == 1)).sum())
    fp = int(((s_test >= thr) & (test.label == 0)).sum())
    fn = int(((s_test < thr) & (test.label == 1)).sum())
    metrics = {
        "roc_auc": auc,
        "precision": tp / max(tp + fp, 1),
        "recall": tp / max(tp + fn, 1),
        "test_rows": int(len(test)),
        "test_positives": int(test.label.sum()),
        "train_rows": int(len(train)),
        "failures_flagged": int(det.flagged.sum()) if len(det) else 0,
        "failures_in_test": int(len(det)),
        "median_lead_days": float(det.lead_days.median()) if len(det) and det.flagged.any() else float("nan"),
        "flagged_60d_plus": int((det.lead_days >= 60).sum()) if len(det) else 0,
    }

    final = _model(rounds, seed)
    final.fit(labelled[FEATURES], labelled.label)
    snap = panel[panel.month_end == panel.month_end.max()].reset_index(drop=True)
    snap["p_fail"] = final.predict_proba(snap[FEATURES])[:, 1]
    contrib = final.get_booster().predict(xgb.DMatrix(snap[FEATURES]), pred_contribs=True)
    shap = pd.DataFrame(contrib[:, :-1], columns=FEATURES)
    shap["base_value"] = contrib[:, -1]
    shap.insert(0, "supplier_id", snap.supplier_id)
    gain = pd.Series(final.get_booster().get_score(importance_type="gain")).reindex(FEATURES).fillna(0)
    importance = pd.DataFrame(
        {"feature": FEATURES, "label": [LABELS[f] for f in FEATURES], "gain": gain.values, "mean_abs_shap": np.abs(contrib[:, :-1]).mean(axis=0)}
    ).sort_values("mean_abs_shap", ascending=False)
    return snap, metrics, shap, importance, det


def classify(snap: pd.DataFrame, shap: pd.DataFrame, block: float, watch: float) -> pd.DataFrame:
    out = snap[["supplier_id", "p_fail", *FEATURES]].copy()
    out["band"] = np.select([out.p_fail >= block, out.p_fail >= watch], ["High", "Medium"], "Low")
    out["action"] = np.select(
        [out.p_fail >= block, out.p_fail >= watch], ["Qualify alternative / dual-source now", "Dual-source plan + extra safety stock"], "Monitor"
    )
    sv = shap.set_index("supplier_id")[FEATURES]
    tops = []
    for sid in out.supplier_id:
        row = sv.loc[sid].sort_values(ascending=False)
        tops.append([f"{LABELS[f]} (+{v:.2f})" for f, v in row.head(3).items() if v > 0])
    out["top_drivers"] = ["; ".join(t) for t in tops]
    return out.sort_values("p_fail", ascending=False).reset_index(drop=True)
