"""Statistical demand forecasting with a weighted ensemble (Output 2, Module 1).

Four members, all forecasting 12 weeks from a fixed origin with no look-ahead:

* ``seasonal_holt`` - damped Holt level/trend on the deseasonalised SKU series, with seasonality,
  festival and promotion effects estimated once per product family (pooled, so a 104-week history is
  enough for a 52-week season);
* ``xgboost``       - one global gradient-boosted model over all SKUs (lags, rolling levels, Fourier
  week-of-year terms, festival uplift, known promotions, horizon), predicting the ratio to the SKU level;
* ``croston_sba``   - Syntetos-Boylan corrected Croston for intermittent demand;
* ``seasonal_naive``- same week last year, rescaled to the current level.

The comparator is the ``planner`` baseline: an 8-week moving average, which is what the spreadsheet
process does today. Ensemble weights are inverse-WMAPE per SKU on a validation window (shrunk toward
family weights), and accuracy is reported on a separate, later test window that includes Diwali 2025.
Stockout-censored weeks are imputed before fitting and excluded from accuracy.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

MODELS = ["seasonal_holt", "xgboost", "croston_sba", "seasonal_naive"]


@dataclass
class Panel:
    sku: np.ndarray  # sku ids (n)
    family: np.ndarray  # family per sku (n)
    y: np.ndarray  # (n, T) sales with censored weeks imputed
    raw: np.ndarray  # (n, T) observed sales
    censored: np.ndarray  # (n, T) bool
    promo: np.ndarray  # (n, T + h) bool (history + known future promotions)
    fest: np.ndarray  # (T + h,) festival uplift
    woy: np.ndarray  # (T + h,) week of year


def build_panel(demand: pd.DataFrame, skus: pd.DataFrame, calendar: pd.DataFrame, future_promos: pd.DataFrame) -> Panel:
    hist = demand.pivot(index="sku_id", columns="week_idx", values="sales").sort_index()
    cens = demand.pivot(index="sku_id", columns="week_idx", values="stockout_flag").sort_index().to_numpy(bool)
    promo_h = demand.pivot(index="sku_id", columns="week_idx", values="promo_flag").sort_index()
    promo_f = future_promos.pivot(index="sku_id", columns="week_idx", values="promo_flag").sort_index()
    promo = pd.concat([promo_h, promo_f], axis=1).to_numpy(bool)
    raw = hist.to_numpy(float)
    y = raw.copy()
    # impute censored weeks with the median of the surrounding uncensored weeks (+-4)
    n, T = y.shape
    for i, t in zip(*np.where(cens), strict=True):
        lo, hi = max(0, t - 4), min(T, t + 5)
        window = raw[i, lo:hi][~cens[i, lo:hi]]
        y[i, t] = max(raw[i, t], float(np.median(window)) if len(window) else raw[i, t])
    fam = skus.set_index("sku_id").loc[hist.index, "family"].to_numpy()
    cal = calendar.sort_values("week_idx")
    return Panel(
        sku=hist.index.to_numpy(),
        family=fam,
        y=y,
        raw=raw,
        censored=cens,
        promo=promo,
        fest=cal.festival_uplift.to_numpy(float),
        woy=cal.week_of_year.to_numpy(int),
    )


# ----------------------------------------------------------------------------- pooled effects
def _fourier(woy: np.ndarray, k: int = 3) -> np.ndarray:
    w = 2 * np.pi * woy / 52.18
    return np.column_stack([f(j * w) for j in range(1, k + 1) for f in (np.sin, np.cos)])


def family_effects(p: Panel, origin: int) -> dict[str, dict[str, np.ndarray | float]]:
    """Per family: seasonal index for every calendar week, festival elasticity and promo uplift."""
    out: dict[str, dict[str, np.ndarray | float]] = {}
    T_all = len(p.woy)
    X_all = _fourier(p.woy)
    for fam in np.unique(p.family):
        idx = p.family == fam
        Y = p.y[idx, :origin]
        norm = Y / np.maximum(Y.mean(axis=1, keepdims=True), 1e-9)
        promo_share = p.promo[idx, :origin].mean(axis=0)
        level = norm.mean(axis=0)
        t = np.arange(origin)
        X = np.column_stack([np.ones(origin), t / 52.0, X_all[:origin], np.log(p.fest[:origin]), promo_share])
        beta, *_ = np.linalg.lstsq(X, np.log(np.maximum(level, 1e-3)), rcond=None)
        season = np.exp(X_all @ beta[2 : 2 + X_all.shape[1]])
        season = season / season[:origin].mean()
        # promo uplift estimated from SKU-weeks with and without promotions
        promo_mask = p.promo[idx, :origin]
        ratio = norm / np.maximum(season[None, :origin] * p.fest[None, :origin] ** beta[-2], 1e-9)
        uplift = float(np.clip(ratio[promo_mask].mean() / max(ratio[~promo_mask].mean(), 1e-9), 1.0, 2.0)) if promo_mask.any() else 1.0
        out[fam] = {"season": season[:T_all], "fest_beta": float(np.clip(beta[-2], 0.3, 1.6)), "promo": uplift}
    return out


def _multipliers(p: Panel, eff, rows: np.ndarray, weeks: np.ndarray) -> np.ndarray:
    m = np.empty((len(rows), len(weeks)))
    for j, r in enumerate(rows):
        e = eff[p.family[r]]
        m[j] = e["season"][weeks] * p.fest[weeks] ** e["fest_beta"] * np.where(p.promo[r, weeks], e["promo"], 1.0)
    return m


# ----------------------------------------------------------------------------- members
def planner_ma(p: Panel, origin: int, h: int) -> np.ndarray:
    return np.repeat(p.raw[:, origin - 8 : origin].mean(axis=1, keepdims=True), h, axis=1)


def seasonal_holt(p: Panel, origin: int, h: int, eff, alpha: float = 0.25, beta: float = 0.05, phi: float = 0.9) -> np.ndarray:
    rows = np.arange(len(p.sku))
    weeks = np.arange(origin)
    m_hist = _multipliers(p, eff, rows, weeks)
    z = p.y[:, :origin] / np.maximum(m_hist, 1e-6)
    level = z[:, :8].mean(axis=1)
    trend = np.zeros(len(rows))
    for t in range(8, origin):
        prev = level
        level = alpha * z[:, t] + (1 - alpha) * (prev + phi * trend)
        trend = beta * (level - prev) + (1 - beta) * phi * trend
    steps = np.cumsum(phi ** np.arange(1, h + 1))
    base = np.maximum(level[:, None] + trend[:, None] * steps[None, :], 0)
    return base * _multipliers(p, eff, rows, np.arange(origin, origin + h))


def croston_sba(p: Panel, origin: int, h: int, alpha: float = 0.15) -> np.ndarray:
    y = p.y[:, :origin]
    n = y.shape[0]
    z = np.zeros(n)
    x = np.ones(n)
    q = np.ones(n)
    init = np.zeros(n, dtype=bool)
    for t in range(origin):
        nz = y[:, t] > 0
        first = nz & ~init
        z = np.where(first, y[:, t], z)
        x = np.where(first, q, x)
        upd = nz & init
        z = np.where(upd, alpha * y[:, t] + (1 - alpha) * z, z)
        x = np.where(upd, alpha * q + (1 - alpha) * x, x)
        init = init | nz
        q = np.where(nz, 1, q + 1)
    f = (1 - alpha / 2) * z / np.maximum(x, 1e-9)
    return np.repeat(f[:, None], h, axis=1)


def seasonal_naive(p: Panel, origin: int, h: int) -> np.ndarray:
    ly = p.y[:, origin - 52 : origin - 52 + h]
    scale = p.y[:, origin - 13 : origin].mean(axis=1) / np.maximum(p.y[:, origin - 65 : origin - 52].mean(axis=1), 1e-6)
    return ly * np.clip(scale, 0.5, 2.0)[:, None]


def _season_curve(p: Panel, eff) -> np.ndarray:
    """(n, T + h) family seasonal x festival multiplier per SKU (no promotions)."""
    out = np.empty((len(p.sku), len(p.woy)))
    for fam in np.unique(p.family):
        e = eff[fam]
        out[p.family == fam] = e["season"] * p.fest ** e["fest_beta"]
    return out


def _xgb_features(p: Panel, origin: int, h: int, rows: np.ndarray, curve: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Feature matrix for targets origin+1..origin+h (0-based: origin..origin+h-1) of the given rows."""
    y = p.y
    lvl13 = y[rows, origin - 13 : origin].mean(axis=1)
    base_curve = curve[rows, origin - 13 : origin].mean(axis=1)
    feats = []
    for k in range(h):
        t = origin + k
        f = np.column_stack(
            [
                curve[rows, t] / np.maximum(base_curve, 1e-6),
                np.full(len(rows), k + 1),
                y[rows, origin - 1] / np.maximum(lvl13, 1e-6),
                y[rows, origin - 2] / np.maximum(lvl13, 1e-6),
                y[rows, origin - 4 : origin].mean(axis=1) / np.maximum(lvl13, 1e-6),
                y[rows, origin - 26 : origin].mean(axis=1) / np.maximum(lvl13, 1e-6),
                (y[rows, t - 52] if t - 52 >= 0 else y[rows, origin - 1]) / np.maximum(lvl13, 1e-6),
                np.log1p(lvl13),
                y[rows, origin - 26 : origin].std(axis=1) / np.maximum(lvl13, 1e-6),
                (y[rows, origin - 26 : origin] == 0).mean(axis=1),
                np.repeat(_fourier(np.array([p.woy[t]])), len(rows), axis=0),
                np.full(len(rows), p.fest[t]),
                p.promo[rows, t].astype(float),
                pd.factorize(p.family)[0][rows],
            ]
        )
        feats.append(f)
    return np.vstack(feats), np.tile(lvl13, h)


def xgboost_global(p: Panel, origin: int, h: int, rounds: int, seed: int, eff) -> np.ndarray:
    import xgboost as xgb

    rows = np.arange(len(p.sku))
    curve = _season_curve(p, eff)
    X_tr, y_tr = [], []
    for o in range(56, origin - h + 1, 2):
        X, lvl = _xgb_features(p, o, h, rows, curve)
        target = np.concatenate([p.y[rows, o + k] for k in range(h)]) / np.maximum(lvl, 1e-6)
        keep = ~np.concatenate([p.censored[rows, o + k] for k in range(h)])
        X_tr.append(X[keep])
        y_tr.append(np.clip(target[keep], 0, 8))
    model = xgb.XGBRegressor(
        n_estimators=rounds,
        max_depth=6,
        learning_rate=0.06,
        subsample=0.8,
        colsample_bytree=0.8,
        min_child_weight=5,
        objective="reg:squarederror",
        tree_method="hist",
        n_jobs=2,
        random_state=seed,
    )
    model.fit(np.vstack(X_tr), np.concatenate(y_tr))
    X, lvl = _xgb_features(p, origin, h, rows, curve)
    pred = np.clip(model.predict(X), 0, None) * lvl
    return pred.reshape(h, len(rows)).T


def run_members(p: Panel, origin: int, h: int, rounds: int, seed: int) -> dict[str, np.ndarray]:
    eff = family_effects(p, origin)
    return {
        "planner": planner_ma(p, origin, h),
        "seasonal_holt": seasonal_holt(p, origin, h, eff),
        "xgboost": xgboost_global(p, origin, h, rounds, seed, eff),
        "croston_sba": croston_sba(p, origin, h),
        "seasonal_naive": seasonal_naive(p, origin, h),
    }


# ----------------------------------------------------------------------------- accuracy & ensemble
def wmape(actual: np.ndarray, fc: np.ndarray, mask: np.ndarray | None = None, axis=None) -> np.ndarray | float:
    m = np.ones_like(actual, dtype=bool) if mask is None else mask
    err = np.where(m, np.abs(actual - fc), 0).sum(axis=axis)
    den = np.where(m, actual, 0).sum(axis=axis)
    return err / np.maximum(den, 1e-9)


def ensemble_weights(p: Panel, runs: list[tuple[int, dict[str, np.ndarray]]], h: int, shrink: float = 0.35) -> np.ndarray:
    """Inverse squared WMAPE per SKU, pooled over rolling validation origins, shrunk toward family means."""
    err = np.zeros((len(p.sku), len(MODELS)))
    for origin, members in runs:
        actual = p.raw[:, origin : origin + h]
        mask = ~p.censored[:, origin : origin + h]
        err += np.column_stack([wmape(actual, members[m], mask, axis=1) for m in MODELS]) / len(runs)
    inv = 1.0 / np.maximum(err, 0.03) ** 2
    w_sku = inv / inv.sum(axis=1, keepdims=True)
    w = np.empty_like(w_sku)
    for fam in np.unique(p.family):
        idx = p.family == fam
        w[idx] = shrink * w_sku[idx] + (1 - shrink) * w_sku[idx].mean(axis=0)
    return w


def combine(members: dict[str, np.ndarray], w: np.ndarray) -> np.ndarray:
    return sum(w[:, [i]] * members[m] for i, m in enumerate(MODELS))


@dataclass
class ForecastResult:
    accuracy: pd.DataFrame  # model x window metrics
    sku_accuracy: pd.DataFrame  # per SKU test metrics
    weights: pd.DataFrame  # per SKU ensemble weights
    forecast: pd.DataFrame  # final 12-week forecast with intervals
    backtest: pd.DataFrame  # test-window actual vs forecast (per SKU-week)
    sku_stats: pd.DataFrame  # mu / sigma per SKU (interface to inventory)


def run_forecasting(p: Panel, calendar: pd.DataFrame, h: int, valid_weeks: int, rounds: int, seed: int) -> ForecastResult:
    T = p.y.shape[1]
    o_val, o_test = T - h - valid_weeks, T - h
    val0 = run_members(p, o_val - valid_weeks, valid_weeks, rounds, seed)
    val = run_members(p, o_val, valid_weeks, rounds, seed)
    w = ensemble_weights(p, [(o_val - valid_weeks, val0), (o_val, val)], valid_weeks)
    val["ensemble"] = combine(val, w)
    test = run_members(p, o_test, h, rounds, seed)
    test["ensemble"] = combine(test, w)

    rows = []
    for window, origin, mem in (("validation", o_val, val), ("test", o_test, test)):
        actual = p.raw[:, origin : origin + h]
        mask = ~p.censored[:, origin : origin + h]
        for m, fc in mem.items():
            e = np.where(mask, fc - actual, 0)
            rows.append(
                {
                    "window": window,
                    "model": m,
                    "wmape": float(wmape(actual, fc, mask)),
                    "bias": float(e.sum() / np.where(mask, actual, 0).sum()),
                    "mae": float(np.abs(e).sum() / mask.sum()),
                    "family_month_wmape": _family_month_wmape(p, actual, fc, mask, calendar, origin),
                }
            )
    accuracy = pd.DataFrame(rows)

    actual = p.raw[:, o_test : o_test + h]
    mask = ~p.censored[:, o_test : o_test + h]
    resid = np.where(mask, actual - test["ensemble"], np.nan)
    resid_v = np.where(~p.censored[:, o_val : o_val + valid_weeks], p.raw[:, o_val : o_val + valid_weeks] - val["ensemble"], np.nan)
    rmse = np.sqrt(np.nanmean(np.concatenate([resid, resid_v], axis=1) ** 2, axis=1))
    sku_acc = pd.DataFrame(
        {
            "sku_id": p.sku,
            "family": p.family,
            "wmape_ensemble": wmape(actual, test["ensemble"], mask, axis=1),
            "wmape_planner": wmape(actual, test["planner"], mask, axis=1),
            "rmse": rmse,
        }
    )
    weights = pd.DataFrame(w, columns=MODELS)
    weights.insert(0, "sku_id", p.sku)

    final = run_members(p, T, h, rounds, seed)
    point = combine(final, w)
    weeks = calendar.sort_values("week_idx").week_start.to_numpy()[T : T + h]
    # interval width grows slowly with horizon
    sig = rmse[:, None] * np.sqrt(1 + 0.04 * np.arange(h))[None, :]
    recs = []
    for k in range(h):
        recs.append(
            pd.DataFrame(
                {
                    "sku_id": p.sku,
                    "week_idx": T + k,
                    "week_start": weeks[k],
                    "horizon": k + 1,
                    "forecast": point[:, k],
                    "lo80": np.maximum(point[:, k] - 1.2816 * sig[:, k], 0),
                    "hi80": point[:, k] + 1.2816 * sig[:, k],
                    "lo95": np.maximum(point[:, k] - 1.96 * sig[:, k], 0),
                    "hi95": point[:, k] + 1.96 * sig[:, k],
                }
            )
        )
    forecast = pd.concat(recs, ignore_index=True)
    bt = []
    tw = calendar.sort_values("week_idx").week_start.to_numpy()[o_test : o_test + h]
    for k in range(h):
        bt.append(
            pd.DataFrame(
                {
                    "sku_id": p.sku,
                    "week_start": tw[k],
                    "actual": actual[:, k],
                    "censored": ~mask[:, k],
                    **{m: test[m][:, k] for m in ["planner", "ensemble", *MODELS]},
                }
            )
        )
    backtest = pd.concat(bt, ignore_index=True)
    stats = pd.DataFrame(
        {
            "sku_id": p.sku,
            "mu_weekly": point.mean(axis=1),
            "sigma_weekly": rmse,
            "hist_mean_weekly": p.y[:, -26:].mean(axis=1),
            "hist_cv": p.y.std(axis=1) / np.maximum(p.y.mean(axis=1), 1e-9),
        }
    )
    return ForecastResult(accuracy, sku_acc, weights, forecast, backtest, stats)


def _family_month_wmape(p: Panel, actual, fc, mask, calendar: pd.DataFrame, origin: int) -> float:
    months = calendar.sort_values("week_idx").week_start.dt.to_period("M").to_numpy()[origin : origin + actual.shape[1]]
    df = pd.DataFrame(
        {
            "family": np.repeat(p.family, actual.shape[1]),
            "month": np.tile(months, actual.shape[0]),
            "a": np.where(mask, actual, 0).ravel(),
            "f": np.where(mask, fc, 0).ravel(),
        }
    )
    g = df.groupby(["family", "month"])[["a", "f"]].sum()
    return float((g.a - g.f).abs().sum() / max(g.a.sum(), 1e-9))
