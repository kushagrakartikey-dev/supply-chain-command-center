"""Analyze / Improve / Control phases (Output 3, Modules 3, 5, 6).

* Root cause: cost-weighted Pareto of defect types, one-way ANOVA of defect rate across shifts and
  machines, Spearman correlations (machine age, humidity, Shift C), and a 6M fishbone weighted by the
  evidence found.
* Waste: value-stream map (VA, NVA, wait, WIP) -> process cycle efficiency, current vs future state,
  and the eight wastes (DOWNTIME) in INR per month.
* FMEA: Severity x Occurrence x Detection; Occurrence is derived from each step's measured Ppk, so the
  risk register moves with the data. RPN above threshold gets a recommended action and target RPN.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats


def pareto(defects: pd.DataFrame, since: pd.Timestamp) -> pd.DataFrame:
    d = defects[defects.date >= since]
    g = d.groupby("defect_type", as_index=False).agg(count=("count", "sum"), unit_cost=("unit_cost_inr", "first"))
    g["cost_inr"] = g["count"] * g.unit_cost
    g = g.sort_values("cost_inr", ascending=False).reset_index(drop=True)
    g["cum_share"] = g.cost_inr.cumsum() / g.cost_inr.sum()
    g["vital_few"] = g.cum_share.shift(fill_value=0) < 0.80
    return g


def anova_tests(sub: pd.DataFrame, since: pd.Timestamp) -> pd.DataFrame:
    d = sub[sub.date >= since].copy()
    d["rate"] = d.spec_defects / d.produced
    out = []

    def eta2(frame: pd.DataFrame, factor: str) -> float:
        grand = frame.rate.mean()
        ssb = frame.groupby(factor).rate.agg(lambda v: len(v) * (v.mean() - grand) ** 2).sum()
        sst = ((frame.rate - grand) ** 2).sum()
        return float(ssb / sst) if sst > 0 else 0.0

    for factor in ("shift", "machine"):
        groups = [g.rate.to_numpy() for _, g in d.groupby(factor)]
        f, p = stats.f_oneway(*groups)
        means = d.groupby(factor).rate.mean()
        out.append(
            {
                "factor": factor,
                "f_stat": float(f),
                "p_value": float(p),
                "eta_squared": eta2(d, factor),
                "significant": bool(p < 0.05),
                "worst_level": str(means.idxmax()),
                "worst_rate": float(means.max()),
                "best_rate": float(means.min()),
            }
        )
    # within Machine 3: is Shift C different?
    m3 = d[d.machine == "M3"]
    f, p = stats.f_oneway(*[g.rate.to_numpy() for _, g in m3.groupby("shift")])
    out.append(
        {
            "factor": "shift within M3",
            "f_stat": float(f),
            "p_value": float(p),
            "eta_squared": eta2(m3, "shift"),
            "significant": bool(p < 0.05),
            "worst_level": str(m3.groupby("shift").rate.mean().idxmax()),
            "worst_rate": float(m3.groupby("shift").rate.mean().max()),
            "best_rate": float(m3.groupby("shift").rate.mean().min()),
        }
    )
    return pd.DataFrame(out)


def correlations(sub: pd.DataFrame, steps: pd.DataFrame, since: pd.Timestamp) -> pd.DataFrame:
    d = sub[sub.date >= since].merge(steps[["step", "machine_age_years"]], on="step")
    d["rate"] = d.spec_defects / d.produced
    d["shift_c"] = (d["shift"] == "C").astype(int)
    d["day_in_tool_cycle"] = (d.date - d.date.min()).dt.days % 30
    rows = []
    for name, col, subset in (
        ("Machine age (years)", "machine_age_years", d),
        ("Ambient humidity (%)", "humidity", d[d.step == 6]),
        ("Shift C indicator", "shift_c", d[d.machine == "M3"]),
        ("Days into tool cycle (M5)", "day_in_tool_cycle", d[d.machine == "M5"]),
    ):
        rho, p = stats.spearmanr(subset[col], subset.rate)
        rows.append({"driver": name, "spearman_rho": float(rho), "p_value": float(p), "significant": bool(p < 0.05), "n": len(subset)})
    return pd.DataFrame(rows)


def root_cause_ranking(corr: pd.DataFrame, anova: pd.DataFrame, monthly_copq: float) -> pd.DataFrame:
    """Rank 6M causes by variance explained (ANOVA eta-squared or Spearman rho-squared).

    The INR impact allocates the monthly cost of poor quality across significant causes in proportion
    to the variation each explains; it is an attribution for prioritisation, not an additive model.
    """
    causes = [
        ("Machine", "Machine 3 / Shift C set-up instability (press-fit, seal)", "anova", "shift within M3"),
        ("Machine", "Machine 5 tool wear drift (crimp, paint nozzle)", "corr", "Days into tool cycle (M5)"),
        ("Mother Nature", "Monsoon humidity on seal compression", "corr", "Ambient humidity (%)"),
        ("Method", "Shift handover without standard work (all machines)", "anova", "shift"),
        ("Machine", "Ageing equipment (M3 12 yrs, M1 9 yrs)", "corr", "Machine age (years)"),
    ]
    a = anova.set_index("factor")
    c = corr.set_index("driver")
    rows = []
    for m6, cause, kind, key in causes:
        if kind == "anova":
            strength, p, ev = float(a.loc[key, "eta_squared"]), float(a.loc[key, "p_value"]), "ANOVA eta-squared"
        else:
            strength, p, ev = float(c.loc[key, "spearman_rho"]) ** 2, float(c.loc[key, "p_value"]), "Spearman rho-squared"
        rows.append({"category_6m": m6, "cause": cause, "evidence": ev, "variance_explained": strength, "p_value": p, "significant": bool(p < 0.05)})
    out = pd.DataFrame(rows)
    w = out.significant.astype(float) * out.variance_explained
    out["est_monthly_impact_inr"] = (w / max(w.sum(), 1e-9) * monthly_copq).round(0)
    return out.sort_values("est_monthly_impact_inr", ascending=False).reset_index(drop=True)


FUTURE_STATE = {  # step -> (WIP reduction share, NVA reduction share, action)
    4: (0.80, 0.40, "Smaller heat-treat batches + pull signal"),
    10: (0.75, 0.40, "Paint line: FIFO lane, SMED on colour change"),
    2: (0.70, 0.35, "Cellular machining, SMED on fixtures"),
    12: (0.75, 0.45, "Pack-to-dispatch kanban"),
    11: (0.65, 0.40, "In-line leak test, remove re-test loop"),
}


def value_stream(steps: pd.DataFrame, units_per_day: float = 1200) -> tuple[pd.DataFrame, dict[str, float]]:
    """Value stream with queue time from Little's law: wait = WIP / throughput (two-shift line, 960 min/day)."""
    minutes_per_unit = 960 / units_per_day
    v = steps[["step", "step_name", "va_min", "nva_min", "wip_units"]].copy()
    fs = v.step.map(lambda s: FUTURE_STATE.get(s, (0.55, 0.30, "Standard work + 5S")))
    v["action"] = [f[2] for f in fs]
    v["wait_min"] = v.wip_units * minutes_per_unit
    v["wip_future"] = v.wip_units * (1 - np.array([f[0] for f in fs]))
    v["wait_min_future"] = v.wip_future * minutes_per_unit
    v["nva_min_future"] = v.nva_min * (1 - np.array([f[1] for f in fs]))
    lead_now = v.va_min.sum() + v.nva_min.sum() + v.wait_min.sum()
    lead_fut = v.va_min.sum() + v.nva_min_future.sum() + v.wait_min_future.sum()
    summary = {
        "va_min": float(v.va_min.sum()),
        "lead_time_min_current": float(lead_now),
        "lead_time_min_future": float(lead_fut),
        "pce_current": float(v.va_min.sum() / lead_now),
        "pce_future": float(v.va_min.sum() / lead_fut),
        "wip_current": float(v.wip_units.sum()),
        "wip_future": float(v.wip_future.sum()),
    }
    return v, summary


def eight_wastes(par: pd.DataFrame, vsm: pd.DataFrame, summary: dict[str, float], months: float, ppm_ratio: float, cfg: dict) -> pd.DataFrame:
    """The eight wastes (DOWNTIME) in INR per month, current vs future state, all derived from data.

    Defects = cost of poor quality from the defect log (future scaled by the projected ppm ratio);
    Overproduction = WIP held beyond half a day of output; Waiting = line-balance idle time;
    Non-utilised talent = skilled hours spent on rework; Transport / Motion / Extra processing = NVA
    minutes split per config; Inventory = carrying cost of all WIP. Labour rate, WIP value and NVA split
    come from config/command_center.yaml (process block).
    """
    rate_min = float(cfg["labour_inr_per_hour"]) / 60
    units_month = float(cfg["units_per_day"]) * 26
    wip_val = float(cfg["wip_unit_value_inr"])
    carry_m = float(cfg["carrying_rate"]) / 12
    split = cfg["nva_split"]
    defects_m = float(par.cost_inr.sum() / months)
    defect_units_m = float(par["count"].sum() / months)
    cyc = vsm.va_min + vsm.nva_min
    cyc_f = vsm.va_min + vsm.nva_min_future
    idle = float((cyc.max() - cyc).sum()) / len(vsm)
    idle_f = float((cyc_f.max() - cyc_f).sum()) / len(vsm)
    half_day = 0.5 * float(cfg["units_per_day"])
    rows = [
        ("Defects", defects_m, defects_m * ppm_ratio),
        (
            "Overproduction",
            max(0.0, summary["wip_current"] - 0.1 * half_day) * wip_val * carry_m,
            max(0.0, summary["wip_future"] - 0.1 * half_day) * wip_val * carry_m,
        ),
        ("Waiting", idle * units_month / 12 * rate_min, idle_f * units_month / 12 * rate_min),
        (
            "Non-utilised talent",
            defect_units_m * float(cfg["rework_min_per_defect"]) * rate_min,
            defect_units_m * ppm_ratio * float(cfg["rework_min_per_defect"]) * rate_min,
        ),
    ]
    for waste in ("Transport", "Motion", "Extra processing"):
        rows.append(
            (
                waste,
                vsm.nva_min.sum() * split[waste] * units_month / 12 * rate_min,
                vsm.nva_min_future.sum() * split[waste] * units_month / 12 * rate_min,
            )
        )
    rows.insert(5, ("Inventory", summary["wip_current"] * wip_val * carry_m, summary["wip_future"] * wip_val * carry_m))
    out = pd.DataFrame(rows, columns=["waste", "current_inr_month", "future_inr_month"])
    out["saving_inr_month"] = out.current_inr_month - out.future_inr_month
    return out.round(0)


FAILURE_MODES = [  # step, failure mode, effect, severity, detection score, current control
    (1, "Residual burr", "Seal damage downstream", 5, 4, "Visual check"),
    (2, "Bore oversize", "Bearing loose fit / noise", 8, 5, "Air gauge 1-in-20"),
    (3, "Surface roughness high", "Seal wear", 6, 4, "Profilometer per shift"),
    (4, "Hardness low", "Premature wear in field", 8, 6, "Rockwell per batch"),
    (5, "Press force out of window", "Bearing brinelling", 9, 4, "Force monitor"),
    (6, "Seal under-compressed", "Oil leak at customer", 9, 5, "Leak test (step 11)"),
    (7, "Torque out of spec", "Joint loosening", 8, 3, "DC nutrunner with OK/NOK"),
    (8, "Sensor gap wide", "ABS fault code", 9, 5, "End-of-line function test"),
    (9, "Crimp height drift", "Intermittent electrical fault", 8, 6, "Crimp force monitor (alarm off)"),
    (10, "Film thin", "Corrosion", 6, 5, "Elcometer 1-in-50"),
    (11, "Leak escape", "Field fluid loss", 10, 3, "Pressure decay 100%"),
    (12, "Height out of spec", "Assembly fit at OEM", 7, 3, "CMM sample"),
]


def occurrence_from_ppk(ppk: float) -> int:
    """AIAG-style occurrence ranking from long-term capability."""
    for lim, score in ((1.67, 1), (1.50, 2), (1.33, 3), (1.17, 4), (1.00, 5), (0.83, 6), (0.67, 7), (0.51, 8), (0.33, 9)):
        if ppk >= lim:
            return score
    return 10


def fmea(cap: pd.DataFrame, threshold: int) -> pd.DataFrame:
    c = cap.set_index("step")
    rows = []
    for step, mode, effect, sev, det, control in FAILURE_MODES:
        occ = occurrence_from_ppk(float(c.loc[step, "ppk"]))
        rpn = sev * occ * det
        new_occ = max(2, occ - 3)
        new_det = max(2, det - 2) if rpn > threshold else det
        rows.append(
            {
                "step": step,
                "step_name": c.loc[step, "step_name"],
                "failure_mode": mode,
                "effect": effect,
                "severity": sev,
                "occurrence": occ,
                "detection": det,
                "rpn": rpn,
                "current_control": control,
                "flag": rpn > threshold,
                "recommended_action": ("Error-proof + SPC reaction plan; tighten detection" if rpn > threshold else "Maintain control plan"),
                "rpn_after": sev * (new_occ if rpn > threshold else occ) * new_det,
            }
        )
    return pd.DataFrame(rows).sort_values("rpn", ascending=False).reset_index(drop=True)


def control_plan(fm: pd.DataFrame, cap: pd.DataFrame) -> pd.DataFrame:
    c = cap.set_index("step")
    rows = []
    for _, r in fm.iterrows():
        cpk = float(c.loc[r.step, "cpk"])
        rows.append(
            {
                "step": r.step,
                "process_step": r.step_name,
                "characteristic": c.loc[r.step, "characteristic"],
                "spec": f"{c.loc[r.step, 'lsl']} - {c.loc[r.step, 'usl']}",
                "method": "X-bar/R chart" if r.flag else "Check sheet",
                "sample_size": 5,
                "frequency": "Every hour" if cpk < 1.0 else ("Every 2 hours" if cpk < 1.33 else "Per shift"),
                "reaction_plan": "Stop, contain last hour of output, escalate to shift lead" if r.flag else "Adjust and record",
            }
        )
    return pd.DataFrame(rows)
