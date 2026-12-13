"""Statistical process control (Output 3, Module 4): X-bar/R charts, Western Electric rules, CUSUM.

Control limits are estimated on a Phase I baseline (calendar 2024) and applied to the monitored
period. Every rule violation produces an alert with a recommended corrective action.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .capability import D2, _x

A2 = {5: 0.577}
D3, D4 = {5: 0.0}, {5: 2.114}
ACTIONS = {
    1: "Stop and contain: point beyond 3-sigma. Quarantine the subgroup's output and check the machine set-up.",
    2: "Process shift: 9 points one side of centre. Re-centre the process and check material lot / offset.",
    3: "Trend: 6 points steadily rising or falling. Inspect tool wear and schedule the tool change.",
    4: "Instability: 2 of 3 points beyond 2-sigma. Review operator method and fixture clamping on this shift.",
}


def limits(base: np.ndarray, n: int) -> dict[str, float]:
    xbar = base.mean(axis=1)
    r = base.max(axis=1) - base.min(axis=1)
    xbb, rbar = float(xbar.mean()), float(r.mean())
    sigma_xbar = rbar / D2[n] / np.sqrt(n)
    return {
        "center": xbb,
        "ucl": xbb + A2[n] * rbar,
        "lcl": xbb - A2[n] * rbar,
        "sigma": sigma_xbar,
        "r_center": rbar,
        "r_ucl": D4[n] * rbar,
        "r_lcl": D3[n] * rbar,
    }


def western_electric(x: np.ndarray, c: float, s: float) -> list[tuple[int, int]]:
    """Return (index, rule) for violations of WE rules 1-4 (rule 3 = 6-point trend)."""
    out: list[tuple[int, int]] = []
    z = (x - c) / s
    for i in range(len(x)):
        if abs(z[i]) > 3:
            out.append((i, 1))
        if i >= 8 and (np.all(z[i - 8 : i + 1] > 0) or np.all(z[i - 8 : i + 1] < 0)):
            out.append((i, 2))
        if i >= 5:
            d = np.diff(x[i - 5 : i + 1])
            if np.all(d > 0) or np.all(d < 0):
                out.append((i, 3))
        if i >= 2:
            w = z[i - 2 : i + 1]
            if (w > 2).sum() >= 2 or (w < -2).sum() >= 2:
                out.append((i, 4))
    return out


def cusum(x: np.ndarray, target: float, sigma: float, k: float = 0.5, h: float = 5.0) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    cp = np.zeros(len(x))
    cm = np.zeros(len(x))
    for i in range(len(x)):
        prev_p = cp[i - 1] if i else 0.0
        prev_m = cm[i - 1] if i else 0.0
        cp[i] = max(0.0, prev_p + (x[i] - target) / sigma - k)
        cm[i] = max(0.0, prev_m - (x[i] - target) / sigma - k)
    return cp, cm, (cp > h) | (cm > h)


def run_spc(
    sub: pd.DataFrame, steps: pd.DataFrame, base_end: pd.Timestamp, monitor_days: int, as_of: pd.Timestamp
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Charts (per step, monitored subgroups), violation log, CUSUM series for the tool-wear step."""
    n = 5
    charts, alerts, cus = [], [], []
    mon_start = as_of - pd.Timedelta(days=monitor_days)
    for _, st in steps.iterrows():
        g = sub[sub.step == st.step].sort_values(["date", "shift"])
        lim = limits(_x(g[g.date < base_end]), n)
        m = g[g.date >= mon_start]
        x = _x(m)
        xbar = x.mean(axis=1)
        rng = x.max(axis=1) - x.min(axis=1)
        v = western_electric(xbar, lim["center"], lim["sigma"])
        rule_at = {}
        for i, rule in v:
            rule_at.setdefault(i, []).append(rule)
        charts.append(
            pd.DataFrame(
                {
                    "step": st.step,
                    "date": m.date.to_numpy(),
                    "shift": m["shift"].to_numpy(),
                    "seq": np.arange(len(m)),
                    "xbar": xbar,
                    "range": rng,
                    **{k: lim[k] for k in ("center", "ucl", "lcl", "r_center", "r_ucl")},
                    "sigma": lim["sigma"],
                    "violation": [",".join(map(str, sorted(set(rule_at.get(i, []))))) for i in range(len(m))],
                }
            )
        )
        for i, rules in rule_at.items():
            r1 = min(rules)
            alerts.append(
                {
                    "step": st.step,
                    "step_name": st.step_name,
                    "machine": st.machine,
                    "date": m.date.iloc[i],
                    "shift": m["shift"].iloc[i],
                    "rule": r1,
                    "rules": ",".join(map(str, sorted(set(rules)))),
                    "xbar": float(xbar[i]),
                    "action": ACTIONS[r1],
                }
            )
        if st.machine == "M5" and st.step == 9:
            cp, cm, sig = cusum(xbar, lim["center"], lim["sigma"])
            cus.append(
                pd.DataFrame(
                    {"step": st.step, "date": m.date.to_numpy(), "shift": m["shift"].to_numpy(), "cusum_pos": cp, "cusum_neg": cm, "signal": sig}
                )
            )
    return pd.concat(charts, ignore_index=True), pd.DataFrame(alerts), pd.concat(cus, ignore_index=True)
