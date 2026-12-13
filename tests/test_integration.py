"""Cross-module feedback loops, the Command Center layer (health, alerts, registry, scenario) and the Python/JS parity."""

from __future__ import annotations

import json
import shutil
import subprocess

import numpy as np
import pytest

from src.command_center.scenario import compute, presets
from src.shared.config import ROOT
from src.shared.contracts import DEPENDENCIES, MODULES, read_envelope

LEVER_CASES = [
    {},
    {"demand_surge_pct": 40},
    {"service_level_pct": 99},
    {"freight_shock_pct": 30},
    {"disrupt_supplier": 4, "capacity_loss_pct": 45, "lead_time_add_days": 10},
    {"disrupt_supplier": 30, "capacity_loss_pct": 100},
    {
        "demand_surge_pct": -20,
        "service_level_pct": 92,
        "freight_shock_pct": 15,
        "disrupt_supplier": 1,
        "capacity_loss_pct": 30,
        "lead_time_add_days": 7,
    },
]


# ------------------------------------------------------------------ contracts on disk
def test_every_module_publishes_a_contract(state):
    for m in MODULES:
        env = read_envelope(state.settings.paths.contracts, m)
        assert env["module"] == m and env["kpis"] and env["interfaces"]


def test_declared_dependencies_are_consumed(state):
    for target, sources in DEPENDENCIES.items():
        for src in sources:
            assert state.bus.has(src), f"{target} depends on {src}, which never published"


# ------------------------------------------------------------------ the five mandated feedback loops
def test_flow_forecast_drives_safety_stock(state):
    """Mod 2 -> Mod 5: the forecast mean and error sigma are the demand parameters of every SKU policy."""
    stats = state.bus.interface("planning", "sku_demand_stats").set_index("sku_id")
    pol = state.results["inventory"].tables["sku_policy"].set_index("sku_id")
    common = pol.index.intersection(stats.index)
    assert len(common) == len(pol)
    assert np.allclose(pol.loc[common, "sigma_weekly"], stats.loc[common, "sigma_weekly"])
    assert np.allclose(pol.loc[common, "mu_weekly"], stats.loc[common, "mu_weekly"])


def test_flow_lane_variability_enters_safety_stock(state):
    """Mod 6 -> Mod 5: lane transit sigma is part of lead-time sigma, so removing it would shrink safety stock."""
    pol = state.results["inventory"].tables["sku_policy"]
    assert (pol.lane_sd_days > 0).any()
    assert (pol.ss_units >= pol.ss_demand_only - 1e-6).all() and (pol.ss_units > pol.ss_demand_only + 1e-6).any()


def test_flow_risk_reroutes_replenishment(state, md):
    """Mod 4 -> Mod 5: a blocked primary moves to its backup; only a SKU with both sources blocked stays, escalated."""
    risk = state.bus.interface("procurement", "supplier_risk").set_index("supplier_id")
    blocked = set(risk.index[risk.blocked])
    pol = state.results["inventory"].tables["sku_policy"].merge(md.skus[["sku_id", "primary_supplier_id", "backup_supplier_id"]], on="sku_id")
    escape = pol.primary_supplier_id.isin(blocked) & ~pol.backup_supplier_id.isin(blocked)
    assert blocked and escape.sum() > 0
    assert (pol.loc[escape, "supplier_id"] == pol.loc[escape, "backup_supplier_id"]).all()
    stuck = pol.supplier_id.isin(blocked)
    assert pol.loc[stuck, "routing_reason"].str.contains("both blocked").all()


def test_flow_risk_feeds_kraljic(state):
    """Mod 4 -> Mod 1: the live failure probability re-scores supply risk and moves categories between quadrants."""
    kj = state.results["sourcing"].tables["kraljic"]
    assert kj.p_fail_w.notna().all()
    assert (kj.supply_risk != kj.supply_risk_static).any()
    assert kj.moved_by_risk_feed.sum() >= 1


def test_flow_rop_breaches_audited_by_policy_engine(state):
    """Mod 5 -> Mod 4: every auto-PO raised at a ROP breach is reviewed by the compliance rules."""
    auto = state.bus.interface("inventory", "auto_pos")
    review = state.results["procurement"].tables["auto_po_review"]
    assert set(review.po_id) == set(auto.po_id)
    assert review.policy_ok.dtype == bool and not review.policy_ok.all()
    assert not review[review.blocked_supplier].policy_ok.any()  # a PO to a blocked supplier never passes
    assert (review.auto_approved == (review.po_value < state.settings["procurement_policy"]["auto_approve_limit_inr"])).all()


def test_flow_cpk_prices_quality_in_tco(state):
    """Mod 3 -> Mod 4: lower incoming Cpk means a higher quality-failure cost per rupee of spend."""
    t = state.results["procurement"].tables["tco"].dropna(subset=["incoming_cpk"])
    share = t.quality / t.price
    rho = np.corrcoef(t.incoming_cpk.rank(), share.rank())[0, 1]
    assert rho < -0.3


def test_flow_lane_cost_prices_freight_in_tco(state):
    """Mod 6 -> Mod 4: imported supply carries more freight + duty per rupee than domestic supply."""
    t = state.results["procurement"].tables["tco"]
    share = t.freight_duty / t.price
    assert share[t.country != "IN"].mean() > share[t.country == "IN"].mean()


def test_flow_ledger_values_are_positive(state):
    f = state.cc["flows"]
    assert len(f) >= 10 and (f.value_inr > 0).all()
    assert {"planning", "logistics", "process", "procurement", "inventory"} <= set(f.source)


# ------------------------------------------------------------------ health, alerts and registry
def test_health_is_weighted_mean_of_domains(state, settings):
    h = state.cc["health"]
    w = settings["health_weights"]
    assert abs(sum(w.values()) - 1.0) < 1e-9
    for view in ("today", "plan"):
        expect = sum(w[m] * h[f"domain_{view}"][m] for m in w)
        assert abs(expect - h[f"score_{view}"]) < 1e-9
        assert 0 <= h[f"score_{view}"] <= 100
    assert h["score_plan"] > h["score_today"]


def test_top5_alerts_are_ranked_and_one_per_type(state):
    a = state.cc["alerts"]
    top = a[a.top5]
    assert len(top) == 5 and top.type.is_unique
    assert list(top["rank"]) == [1, 2, 3, 4, 5]
    assert (a.impact_inr >= 0).all() and a.action.str.len().gt(10).all()


def test_registry_matches_module_kpis(state):
    reg = json.loads((state.settings.paths.contracts / "kpi_registry.json").read_text())
    kpis = {k["id"]: k for k in reg["kpis"]} if isinstance(reg["kpis"], list) else reg["kpis"]
    assert len(kpis) >= 100
    for r in state.results.values():
        for k in r.kpis:
            assert abs(kpis[k.id]["value"] - k.value) < 1e-9, k.id
    assert abs(reg["health"]["today"] - state.cc["health"]["score_today"]) < 1e-9
    assert abs(reg["health"]["plan"] - state.cc["health"]["score_plan"]) < 1e-9


# ------------------------------------------------------------------ scenario engine
def test_scenario_base_reproduces_pipeline(state):
    e = state.cc["scenario_base_eval"]
    assert abs(e["health"] - state.cc["health"]["score_plan"]) < 1e-6
    assert abs(e["fill_rate"] - state.kpi("inventory.fill_rate")) < 5e-3


def test_scenario_levers_move_in_the_right_direction(state):
    base = state.cc["scenario_base"]
    b = compute(base, {})
    surge = compute(base, {"demand_surge_pct": 40})
    assert surge["fill_rate"] < b["fill_rate"] and surge["vehicles"] > b["vehicles"] and surge["health"] < b["health"]
    assert surge["fill_rate_replan"] > surge["fill_rate"] and surge["wc_to_protect"] > 0
    svc = compute(base, {"service_level_pct": 99.5})
    assert svc["fill_rate"] > b["fill_rate"]
    fuel = compute(base, {"freight_shock_pct": 30})
    assert fuel["cost_per_delivery"] > b["cost_per_delivery"] and fuel["procurement_cost_delta"] > 0


def test_presets_are_valid_lever_sets(state):
    base = state.cc["scenario_base"]
    for p in presets(base):
        r = compute(base, p["levers"])
        assert 0 <= r["health"] <= 100 and 0 <= r["fill_rate"] <= 1


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js not installed")
def test_python_and_browser_engines_agree(state, tmp_path):
    base = state.cc["scenario_base"]
    (tmp_path / "base.json").write_text(json.dumps(base))
    (tmp_path / "cases.json").write_text(json.dumps(LEVER_CASES))
    js = (
        f"const S=require({json.dumps(str(ROOT / 'dashboard/web/assets/scenario.js'))});"
        f"const fs=require('fs');const b=JSON.parse(fs.readFileSync({json.dumps(str(tmp_path / 'base.json'))}));"
        f"const c=JSON.parse(fs.readFileSync({json.dumps(str(tmp_path / 'cases.json'))}));"
        "process.stdout.write(JSON.stringify(c.map(l=>S.compute(b,l))));"
    )
    out = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout)

    def walk(a, b, path=""):
        if isinstance(a, dict):
            assert set(a) == set(b), path
            for k in a:
                walk(a[k], b[k], f"{path}.{k}")
        elif isinstance(a, list):
            assert len(a) == len(b), path
            for i, (x, y) in enumerate(zip(a, b)):
                walk(x, y, f"{path}[{i}]")
        elif isinstance(a, (int, float)) and not isinstance(a, bool):
            assert abs(a - b) <= 1e-9 * max(1.0, abs(a)), (path, a, b)
        else:
            assert a == b, path

    for case, js_res in zip(LEVER_CASES, out):
        walk(json.loads(json.dumps(compute(base, case))), js_res, str(case))
