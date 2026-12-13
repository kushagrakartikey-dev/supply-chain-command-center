"""Optimization constraints and analytical logic of the six modules."""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.logistics.network import npv, p_median, p_median_brute_force
from src.logistics.routing import OUTSOURCE_INR
from src.process.analysis import occurrence_from_ppk
from src.process.capability import capability
from src.process.spc import cusum, western_electric
from src.procurement.risk import FEATURES


# ------------------------------------------------------------------ planning
def test_forecast_intervals_are_ordered_and_non_negative(state):
    fc = state.results["planning"].tables["forecast"]
    assert (fc.forecast >= 0).all() and (fc.lo95 >= 0).all()
    assert (fc.lo95 <= fc.lo80 + 1e-9).all() and (fc.lo80 <= fc.forecast + 1e-9).all()
    assert (fc.forecast <= fc.hi80 + 1e-9).all() and (fc.hi80 <= fc.hi95 + 1e-9).all()


def test_ensemble_weights_sum_to_one(state):
    w = state.results["planning"].tables["ensemble_weights"].drop(columns="sku_id")
    assert np.allclose(w.sum(axis=1), 1.0) and (w.values >= 0).all()


def test_ensemble_beats_planner_on_test_window(state):
    acc = state.results["planning"].tables["forecast_accuracy"].set_index(["window", "model"])
    assert acc.loc[("test", "ensemble"), "family_month_wmape"] < acc.loc[("test", "planner"), "family_month_wmape"]
    assert acc.loc[("test", "ensemble"), "wmape"] < acc.loc[("test", "planner"), "wmape"]


def test_consensus_respects_supplier_capacity(state):
    plan = state.results["planning"].tables["consensus_plan"]
    assert (plan.consensus <= plan.after_override + 1e-6).all()
    log = state.results["planning"].tables["override_log"]
    unjust = log[log.flagged & ~log.justified]
    assert (unjust.applied_pct.abs() <= 0.20 + 1e-9).all()  # balanced rule caps unjustified overrides at the threshold


def test_otif_control_limits(state):
    m = state.results["planning"].tables["otif_monthly"]
    assert np.isclose(m.center.iloc[0], m.otif.mean())
    assert np.isclose(m.lcl_2s.iloc[0], m.otif.mean() - 2 * m.otif.std(ddof=1))
    assert (m.flag == (m.otif < m.lcl_2s)).all()


# ------------------------------------------------------------------ process
def test_capability_on_known_distribution():
    rng = np.random.default_rng(0)
    x = rng.normal(10.0, 1.0, (4000, 5))
    c = capability(x, 6.0, 14.0)
    assert abs(c["cp"] - 4 / 3) < 0.03 and abs(c["cpk"] - 4 / 3) < 0.04 and c["ppm_expected"] < 200


def test_western_electric_rules_fire_on_crafted_series():
    base = np.zeros(30)
    r1 = base.copy()
    r1[10] = 3.5
    assert (10, 1) in western_electric(r1, 0.0, 1.0)
    r2 = base.copy()
    r2[5:14] = 0.5
    assert any(rule == 2 for _, rule in western_electric(r2, 0.0, 1.0))
    r3 = np.r_[np.zeros(5), np.linspace(0.1, 0.6, 6), np.zeros(5)]
    assert any(rule == 3 for _, rule in western_electric(r3, 0.0, 1.0))
    r4 = base.copy()
    r4[20], r4[21] = 2.4, 2.5
    assert any(rule == 4 for _, rule in western_electric(r4, 0.0, 1.0))


def test_cusum_detects_small_sustained_shift():
    x = np.r_[np.zeros(30), np.full(30, 0.8)]
    _, _, sig = cusum(x, 0.0, 1.0)
    assert not sig[:30].any() and sig[30:].any()


def test_process_findings(state):
    r = state.results["process"]
    rc = r.tables["root_causes"]
    assert rc.iloc[0].significant and "tool wear" in rc.iloc[0].cause.lower()
    v = r.extras["vsm_summary"]
    assert v["pce_future"] > v["pce_current"] and np.isclose(v["pce_current"], v["va_min"] / v["lead_time_min_current"])
    occ = [occurrence_from_ppk(p) for p in (2.0, 1.4, 1.1, 0.8, 0.4, 0.2)]
    assert occ == sorted(occ)
    assert r.kpi("cpk_projected").value > r.kpi("avg_cpk").value


# ------------------------------------------------------------------ logistics
def test_vrp_respects_capacity_and_serves_each_order_once(state, md):
    r = state.results["logistics"]
    routes, stops, dropped = r.tables["routes_opt"], r.tables["route_stops_opt"], r.tables["dropped_orders"]
    assert (routes.load_kg <= routes.capacity_kg + 1e-6).all()
    served = list(stops.order_id) + list(dropped[dropped.plan == "opt"].order_id)
    assert sorted(served) == sorted(md.day_orders.order_id)
    cfg = state.settings["logistics"]
    assert (routes.duration_h <= (cfg["day_end_min"] - cfg["day_start_min"]) / 60 + 1e-6).all()  # inside the 08:00-20:00 operating day


def test_vrp_beats_baseline_with_high_on_time(state):
    e = state.results["logistics"].extras
    assert e["plan_opt"]["total_cost"] < e["plan_base"]["total_cost"]
    assert e["plan_opt"]["on_time_all"] >= 0.95
    assert e["plan_opt"]["total_cost"] >= e["plan_opt"]["fleet_cost"] and OUTSOURCE_INR > 0


def test_p_median_milp_matches_brute_force():
    rng = np.random.default_rng(3)
    d = rng.uniform(1, 20, (40, 7))
    w = rng.uniform(1, 5, 40)
    d_dc = rng.uniform(5, 25, 40)
    for p in (1, 2, 3):
        a = sorted(p_median(w, d, p, d_dc).tolist())
        b = sorted(p_median_brute_force(w, d, p, d_dc).tolist())
        ca = (w * np.column_stack([d[:, a], d_dc]).min(axis=1)).sum()
        cb = (w * np.column_stack([d[:, b], d_dc]).min(axis=1)).sum()
        assert abs(ca - cb) < 1e-6


def test_network_npv_formula_and_recommendation(state):
    scen = state.results["logistics"].tables["network_scenarios"]
    s = state.settings
    for r in scen[~scen.is_current].itertuples():
        v = npv(r.variable_saving, r.opex_delta, r.capex, s["procurement_policy"]["wacc"], s["logistics"]["volume_growth"], 5)
        assert abs(v - r.npv_5y) < 1.0
    rec = state.results["logistics"].extras["network_recommendation"]
    assert rec == "Keep current network" or scen.npv_5y.max() > 0


def test_fleet_curve_monotone_and_dc_staffing(state):
    fc = state.results["logistics"].tables["fleet_curve"].sort_values("multiplier")
    assert fc.vehicles.iloc[-1] > fc.vehicles.iloc[0]
    dc = state.results["logistics"].tables["dc_simulation"].set_index("scenario")
    assert dc.loc["B Optimized staffing", "p95"] <= 120 < dc.loc["C Diwali peak, current staffing", "p95"]


# ------------------------------------------------------------------ procurement
def test_split_po_rule_catches_planted_splits(state):
    f = state.results["procurement"].tables["po_flags"]
    planted = f[f.maverick_truth & f.split_po]
    assert len(planted) > 0
    assert f.split_po.sum() <= 0.1 * len(f)


def test_compliance_scores_bounded_and_rules_priced(state):
    r = state.results["procurement"]
    b = r.tables["compliance_buyer"]
    assert b.score.between(0, 100).all()
    assert (r.tables["leakage"].leakage_inr >= 0).all()


def test_scorecard_weights_and_grades(state):
    pol = state.settings["procurement_policy"]
    assert abs(sum(pol["scorecard_weights"].values()) - 1.0) < 1e-9
    sc = state.results["procurement"].tables["scorecards"]
    bands = pol["grade_bands"]
    expect = np.select([sc.score >= bands["A"], sc.score >= bands["B"], sc.score >= bands["C"]], ["A", "B", "C"], "D")
    assert (sc.grade == expect).all()


def test_risk_model_quality_and_shap_additivity(state):
    r = state.results["procurement"]
    assert r.extras["risk_metrics"]["roc_auc"] > 0.70
    assert r.kpi("risk_hidden_in_top10").value >= 3  # planted deteriorations surface without being labelled
    risk, shap = r.tables["supplier_risk"].set_index("supplier_id"), r.tables["shap"].set_index("supplier_id")
    logit = shap[FEATURES].sum(axis=1) + shap.base_value
    p = 1 / (1 + np.exp(-logit))
    assert np.allclose(p.reindex(risk.index), risk.p_fail, atol=1e-4)


def test_tco_components_sum_and_eudr_traceability(state):
    r = state.results["procurement"]
    t = r.tables["tco"]
    comps = ["price", "freight_duty", "quality", "carrying", "working_capital", "risk", "carbon"]
    assert np.allclose(t[comps].sum(axis=1), t.tco)
    assert r.extras["eudr_summary"]["traced_to_origin"]


# ------------------------------------------------------------------ inventory
def test_safety_stock_and_policy_columns(state):
    p = state.results["inventory"].tables["sku_policy"]
    ss = p.z * np.sqrt(p.lt_weeks * p.sigma_weekly**2 + p.mu_weekly**2 * p.lt_sd_weeks**2)
    assert np.allclose(ss, p.ss_units)
    assert np.allclose(p.rop_units, p.mu_weekly * p.lt_weeks + p.ss_units)
    assert (p.order_qty >= p.moq).all() and (p.order_qty % p.case_pack == 0).all()


def test_monte_carlo_policy_ordering(state):
    mc = state.results["inventory"].tables["monte_carlo_summary"].set_index("policy")
    assert mc.loc["Premium (99% all SKUs)", "fill_p50"] >= mc.loc["Lean (90% all SKUs)", "fill_p50"]
    assert mc.loc["Premium (99% all SKUs)", "cost_p50"] >= mc.loc["Lean (90% all SKUs)", "cost_p50"]
    assert (mc.fill_p10 <= mc.fill_p50).all() and (mc.fill_p50 <= mc.fill_p90).all()


def test_replenishment_rules(state):
    a = state.results["inventory"].tables["auto_pos"]
    pol, cfg = state.settings["procurement_policy"], state.settings["inventory"]
    assert len(a) > 0
    assert (a.auto_approved == (a.po_value < pol["auto_approve_limit_inr"])).all()
    assert (a.escalate_lead_time == (a.lead_days_expected > cfg["escalate_lead_time_days"])).all()
    assert (a.quantity > 0).all()


def test_working_capital_identity(state):
    wc = state.results["inventory"].extras["wc"]
    assert abs(wc["wc_release"] - (wc["inventory_now"] - wc["inventory_opt"])) < 1e-6
    assert state.kpi("inventory.dio_optimized") < state.kpi("inventory.dio_current")


# ------------------------------------------------------------------ sourcing
def test_pvm_reconciles_exactly(state):
    d = state.results["sourcing"].tables["pvm"]
    assert np.allclose(d.price_effect + d.volume_effect + d.mix_effect, d.change)


def test_hhi_and_kraljic_quadrants(state):
    kj = state.results["sourcing"].tables["kraljic"]
    assert kj.hhi.between(0, 1).all()
    strat = (kj.supply_risk >= 50) & (kj.profit_impact >= 50)
    assert (kj.loc[strat, "quadrant"] == "Strategic").all()
    assert kj.quadrant.notna().all() and kj.strategy.notna().all()


def test_award_lp_constraints(state):
    a = state.results["sourcing"].tables["award_lp"]
    cfg = state.settings["sourcing"]
    assert np.allclose(a.groupby("category_id").new_share.sum(), 1.0, atol=1e-6)
    assert (a[a.blocked].new_share.abs() < 1e-6).all()
    assert (a.new_share <= cfg["award_concentration_cap"] + 1e-6).all()
    assert ((a.new_share - a.current_share).abs() <= cfg["award_max_shift"] + 1e-6).all() or a.blocked.any()


def test_savings_levers_add_up(state):
    r = state.results["sourcing"]
    assert abs(r.tables["savings_levers"].saving_inr.sum() / 1e7 - r.kpi("addressable_savings_cr").value) < 1e-9
    assert isinstance(pd.Timestamp(state.settings.as_of), pd.Timestamp)
