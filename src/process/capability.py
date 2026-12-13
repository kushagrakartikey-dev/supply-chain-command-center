"""Process capability (Output 3, Module 2): Cp, Cpk, Pp, Ppk, DPMO, sigma level, RTY.

Within-subgroup sigma uses R-bar / d2 (n = 5, d2 = 2.326); overall sigma uses all individuals.
Sigma level follows the 1.5-sigma-shift convention: Z_bench(long-term) + 1.5.
The same functions score supplier incoming-inspection lots, which is how Output 3 feeds the
quality-failure component of supplier TCO in Output 4.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.shared.stats import norm_cdf, norm_ppf

D2 = {2: 1.128, 3: 1.693, 4: 2.059, 5: 2.326, 6: 2.534}


def _x(df: pd.DataFrame) -> np.ndarray:
    cols = [c for c in df.columns if c.startswith("x") and c[1:].isdigit()]
    return df[cols].to_numpy(float)


def capability(x: np.ndarray, lsl: float, usl: float) -> dict[str, float]:
    """Capability indices for a (subgroups x n) matrix."""
    n = x.shape[1]
    rbar = float((x.max(axis=1) - x.min(axis=1)).mean())
    s_within = rbar / D2[n]
    s_overall = float(x.std(ddof=1))
    mu = float(x.mean())
    tol = usl - lsl
    cp = tol / (6 * s_within)
    cpk = min(usl - mu, mu - lsl) / (3 * s_within)
    pp = tol / (6 * s_overall)
    ppk = min(usl - mu, mu - lsl) / (3 * s_overall)
    p_out = float(norm_cdf((lsl - mu) / s_overall) + 1 - norm_cdf((usl - mu) / s_overall))
    return {"mean": mu, "sigma_within": s_within, "sigma_overall": s_overall, "cp": cp, "cpk": cpk, "pp": pp, "ppk": ppk, "ppm_expected": p_out * 1e6}


def sigma_level(dpmo: float) -> float:
    p = min(max(dpmo / 1e6, 1e-9), 0.999999)
    return float(norm_ppf(1 - p)) + 1.5


def step_capability(sub: pd.DataFrame, steps: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    w = sub[(sub.date >= start) & (sub.date < end)]
    rows = []
    for _, st in steps.iterrows():
        g = w[w.step == st.step]
        c = capability(_x(g), st.lsl, st.usl)
        produced, defects = int(g.produced.sum()), int(g.spec_defects.sum())
        dpmo = defects / max(produced, 1) * 1e6
        rows.append(
            {
                "step": st.step,
                "step_name": st.step_name,
                "machine": st.machine,
                "characteristic": st.characteristic,
                "lsl": st.lsl,
                "usl": st.usl,
                "target": st.target,
                **c,
                "produced": produced,
                "defects": defects,
                "yield": 1 - defects / max(produced, 1),
                "dpmo": dpmo,
                "sigma_level": sigma_level(dpmo),
            }
        )
    out = pd.DataFrame(rows)
    out["capable"] = out.cpk >= 1.33
    return out


def rolled_throughput_yield(cap: pd.DataFrame) -> float:
    return float(np.prod(cap["yield"].to_numpy()))


def by_machine_shift(sub: pd.DataFrame, steps: pd.DataFrame, start: pd.Timestamp) -> pd.DataFrame:
    w = sub[sub.date >= start]
    rows = []
    for (step, shift), g in w.groupby(["step", "shift"]):
        st = steps.set_index("step").loc[step]
        c = capability(_x(g), st.lsl, st.usl)
        rows.append({"step": step, "machine": st.machine, "shift": shift, "cpk": c["cpk"], "ppk": c["ppk"]})
    return pd.DataFrame(rows)


def improvement_projection(cap: pd.DataFrame, sigma_reduction: float = 0.30) -> pd.DataFrame:
    """Projected Cpk after centring each step on target and removing the identified special causes.

    The sigma reduction is the share of variance attributed to the assignable causes found in the
    Analyze phase (Machine 3 / Shift C spikes, Machine 5 tool wear, humidity on seal fit); it is a
    projection for the business case, not a measurement.
    """
    out = cap[["step", "step_name", "cpk", "sigma_within", "lsl", "usl", "target"]].copy()
    need = out.cpk < 1.33
    new_sigma = np.where(need, out.sigma_within * (1 - sigma_reduction), out.sigma_within)
    out["cpk_after"] = np.minimum(out.usl - out.target, out.target - out.lsl) / (3 * new_sigma)
    out["cpk_after"] = np.where(need, out.cpk_after, out.cpk)
    out["action"] = np.where(need, "Centre on target + remove assignable causes", "Sustain (control plan)")
    return out


def supplier_incoming_quality(inspection: pd.DataFrame, as_of: pd.Timestamp, months: int = 6, multiple: float = 6.0) -> pd.DataFrame:
    """Supplier Cpk on incoming lots -> expected nonconforming ppm -> quality failure cost rate.

    quality_cost_rate is the expected cost of poor quality per rupee purchased: ppm / 1e6 x the cost
    multiple of a nonconforming unit (containment, rework, line stoppage) in config.
    """
    w = inspection[inspection.lot_month >= as_of - pd.DateOffset(months=months)]
    rows = []
    for sid, g in w.groupby("supplier_id"):
        c = capability(_x(g), float(g.lsl.iloc[0]), float(g.usl.iloc[0]))
        prev = inspection[
            (inspection.supplier_id == sid)
            & (inspection.lot_month < as_of - pd.DateOffset(months=months))
            & (inspection.lot_month >= as_of - pd.DateOffset(months=2 * months))
        ]
        c_prev = capability(_x(prev), float(g.lsl.iloc[0]), float(g.usl.iloc[0])) if len(prev) >= 3 else c
        ppm = min(c["ppm_expected"], 6.0e4)  # incoming inspection screens grossly defective lots
        rows.append(
            {
                "supplier_id": sid,
                "category_id": g.category_id.iloc[0],
                "incoming_cpk": c["cpk"],
                "incoming_ppk": c["ppk"],
                "incoming_cpk_prior": c_prev["cpk"],
                "ppm": ppm,
                "quality_cost_rate": ppm / 1e6 * multiple,
                "lots": len(g),
            }
        )
    return pd.DataFrame(rows)
