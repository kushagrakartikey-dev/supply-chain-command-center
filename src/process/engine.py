"""Output 3 - Lean Six Sigma engine: Measure -> Analyze -> Improve -> Control.

Publishes the ``process`` contract. Interfaces consumed downstream:

* ``supplier_quality`` -> procurement TCO (quality failure cost rate per supplier from incoming Cpk)
  and supplier scorecards (quality dimension);
* ``spc_alerts``       -> command center alerts.
"""

from __future__ import annotations

import pandas as pd

from src.shared.config import Settings
from src.shared.contracts import Contract, ContractBus
from src.shared.kpi import ModuleResult
from src.shared.master_data import MasterData
from src.shared.stats import clamp_score

from .analysis import anova_tests, control_plan, correlations, eight_wastes, fmea, pareto, root_cause_ranking, value_stream
from .capability import by_machine_shift, improvement_projection, rolled_throughput_yield, sigma_level, step_capability, supplier_incoming_quality
from .spc import run_spc


def run(md: MasterData, s: Settings, bus: ContractBus) -> ModuleResult:
    cfg = s["process"]
    as_of = s.as_of
    win = int(cfg["capability_window_days"])
    start = as_of - pd.Timedelta(days=win)
    prior_start = start - pd.Timedelta(days=win)
    sub, steps = md.process_subgroups, md.process_steps

    cap = step_capability(sub, steps, start, as_of)
    cap_prior = step_capability(sub, steps, prior_start, start)
    ms = by_machine_shift(sub, steps, start)
    proj = improvement_projection(cap)
    charts, spc_alerts, cus = run_spc(sub, steps, pd.Timestamp("2025-01-01"), 60, as_of)
    year_ago = as_of - pd.Timedelta(days=365)
    par = pareto(md.process_defects, year_ago)
    anova = anova_tests(sub, year_ago)
    corr = correlations(sub, steps, year_ago)
    copq_month = float(par.cost_inr.sum() / 12)
    rc = root_cause_ranking(corr, anova, copq_month)
    vsm, vsm_sum = value_stream(steps, float(cfg["units_per_day"]))
    ppm_now = (1 - cap["yield"]).sum()
    proj_ppm = sum(max(1e-9, (1 - y)) * (cpk / max(ca, 1e-9)) ** 2 for y, cpk, ca in zip(cap["yield"], cap.cpk, proj.cpk_after, strict=True))
    wastes = eight_wastes(par, vsm, vsm_sum, 12, float(min(1.0, proj_ppm / max(ppm_now, 1e-9))), cfg)
    fm = fmea(cap, int(cfg["rpn_threshold"]))
    cp_plan = control_plan(fm, cap)
    sq = supplier_incoming_quality(md.inspection, as_of, 6, float(s["procurement_policy"]["quality_failure_cost_multiple"]))

    dpmo = cap.defects.sum() / max(cap.produced.sum(), 1) * 1e6
    recent = spc_alerts[spc_alerts.date >= as_of - pd.Timedelta(days=30)] if len(spc_alerts) else spc_alerts
    r = ModuleResult("process")
    r.add(
        "avg_cpk",
        "Average Cpk (12 steps, last 90 days)",
        cap.cpk.mean(),
        unit="",
        fmt="dec2",
        target=1.33,
        prior=cap_prior.cpk.mean(),
        prior_label="vs prior 90 days",
        headline=True,
        description="Mean within-subgroup Cpk across the 12 sub-assembly steps.",
    )
    r.add(
        "steps_below_target",
        "Steps below Cpk 1.33",
        int((~cap.capable).sum()),
        unit="count",
        fmt="int",
        higher_is_better=False,
        target=0,
        prior=int((cap_prior.cpk < 1.33).sum()),
        prior_label="vs prior 90 days",
    )
    r.add(
        "cpk_projected",
        "Projected average Cpk after improvement",
        proj.cpk_after.mean(),
        fmt="dec2",
        target=1.33,
        prior=cap.cpk.mean(),
        prior_label="vs current",
    )
    r.add(
        "rty",
        "Rolled throughput yield",
        rolled_throughput_yield(cap),
        unit="%",
        fmt="pct1",
        target=0.97,
        prior=rolled_throughput_yield(cap_prior),
        prior_label="vs prior 90 days",
    )
    r.add("sigma_level", "Process sigma level (line)", sigma_level(dpmo), fmt="dec2", target=4.0)
    r.add("dpmo", "Line DPMO", dpmo, fmt="int", higher_is_better=False)
    r.add("pce_current", "Process cycle efficiency (current)", vsm_sum["pce_current"], unit="%", fmt="pct1", target=0.25)
    r.add(
        "pce_future",
        "Process cycle efficiency (future state)",
        vsm_sum["pce_future"],
        unit="%",
        fmt="pct1",
        target=0.25,
        prior=vsm_sum["pce_current"],
        prior_label="vs current state",
    )
    r.add("copq_month_lakh", "Cost of poor quality per month", copq_month / 1e5, unit="INR Lakh", fmt="inr_lakh", higher_is_better=False)
    r.add(
        "waste_saving_month_lakh", "Eight-waste saving per month (future state)", wastes.saving_inr_month.sum() / 1e5, unit="INR Lakh", fmt="inr_lakh"
    )
    r.add("spc_violations_30d", "SPC rule violations (last 30 days)", len(recent), unit="count", fmt="int", higher_is_better=False, target=0)
    r.add(
        "spc_rule1_30d",
        "Points beyond 3-sigma (last 30 days)",
        int((recent.rule == 1).sum()) if len(recent) else 0,
        unit="count",
        fmt="int",
        higher_is_better=False,
        target=0,
    )
    r.add("rpn_flagged", "FMEA failure modes with RPN > 100", int(fm.flag.sum()), unit="count", fmt="int", higher_is_better=False, target=0)
    r.add(
        "supplier_cpk_avg",
        "Average supplier incoming Cpk",
        sq.incoming_cpk.median(),
        fmt="dec2",
        target=1.33,
        prior=sq.incoming_cpk_prior.median(),
        prior_label="vs prior 6 months",
    )

    r.score_parts = {
        "capability": clamp_score(cap.cpk.mean(), 0.6, 1.33),
        "yield": clamp_score(rolled_throughput_yield(cap), 0.80, 0.97),
        "stability": clamp_score(-len(recent), -60, 0),
    }
    r.score_today = 0.5 * r.score_parts["capability"] + 0.3 * r.score_parts["yield"] + 0.2 * r.score_parts["stability"]
    r.score = 0.5 * clamp_score(proj.cpk_after.mean(), 0.6, 1.33) + 0.3 * r.score_parts["yield"] + 0.2 * r.score_parts["stability"]
    r.tables = {
        "capability": cap,
        "capability_prior": cap_prior,
        "capability_machine_shift": ms,
        "improvement_projection": proj,
        "spc_charts": charts,
        "spc_alerts": spc_alerts,
        "cusum": cus,
        "defect_pareto": par,
        "anova": anova,
        "correlations": corr,
        "root_causes": rc,
        "vsm": vsm,
        "eight_wastes": wastes,
        "fmea": fm,
        "control_plan": cp_plan,
        "supplier_quality": sq,
    }
    r.extras = {"vsm_summary": vsm_sum, "copq_month": copq_month}
    bus.publish(Contract("process", {k.id: k.value for k in r.kpis}, {"supplier_quality": sq, "spc_alerts": spc_alerts, "copq_month": copq_month}))
    return r
