"""Master data contracts, shared statistics and the contract bus."""

from __future__ import annotations

import hashlib
import math

import numpy as np
import pandas as pd
import pytest

from src.shared import stats
from src.shared.config import load_settings
from src.shared.contracts import Contract, ContractBus, ContractError, read_envelope, resolve_order
from src.shared.master_data import generate


def _hash(df: pd.DataFrame) -> str:
    return hashlib.sha256(pd.util.hash_pandas_object(df, index=False).values.tobytes()).hexdigest()


# ------------------------------------------------------------------ master data
def test_generation_is_deterministic(md, settings):
    again = generate(settings)
    for name in ("suppliers", "skus", "po_lines", "demand", "day_orders"):
        assert _hash(getattr(md, name)) == _hash(getattr(again, name)), name


def test_shared_keys_resolve_across_tables(md):
    sup = set(md.suppliers.supplier_id)
    assert set(md.skus.primary_supplier_id) <= sup and set(md.skus.backup_supplier_id) <= sup
    assert set(md.po_lines.supplier_id) <= sup
    assert set(md.demand.sku_id) == set(md.skus.sku_id)
    assert set(md.suppliers.category_id) <= set(md.categories.category_id)
    assert set(md.delivery_points.depot_id) <= set(md.depots.depot_id)
    assert set(md.fleet.depot_id) <= set(md.depots.depot_id)


def test_backup_supplier_differs_and_shares_category(md):
    s = md.suppliers.set_index("supplier_id").category_id
    sk = md.skus
    assert (sk.primary_supplier_id != sk.backup_supplier_id).all()
    assert (sk.primary_supplier_id.map(s) == sk.backup_supplier_id.map(s)).all()


def test_calendar_and_demand_shape(md, settings):
    assert len(md.calendar) == settings["run"]["history_weeks"] + settings["run"]["forecast_horizon_weeks"]
    assert len(md.demand) == len(md.skus) * settings["run"]["history_weeks"]
    assert (md.demand.sales <= md.demand.demand_true).all() and (md.demand.sales >= 0).all()
    censored = md.demand[md.demand.stockout_flag]
    assert len(censored) > 0 and (censored.sales <= censored.demand_true).all()


def test_po_timeline_is_causal(md, settings):
    po = md.po_lines
    assert (po.po_date < settings.as_of).all()
    assert (po.dispatch_date >= po.po_date).all() and (po.receipt_date >= po.dispatch_date).all()
    assert (po.received_qty <= po.quantity).all()


def test_planted_events_and_hidden_deteriorations(md):
    ev = md.supplier_events
    assert ev.observed.sum() == 12 and (~ev.observed).sum() == 6
    assert (ev.deterioration_start <= ev.failure_date).all()
    assert (ev[ev.event_type == "force majeure"].deterioration_start == ev[ev.event_type == "force majeure"].failure_date).all()


def test_delivery_points_inside_metro_without_edge_piling(md):
    dp = md.delivery_points
    assert dp.lat.between(18.87, 19.28).all() and dp.lon.between(72.79, 73.14).all()
    assert (dp.lon.round(5) == 73.14).sum() == 0 and (dp.lat.round(5) == 19.28).sum() == 0


def test_inspection_has_spec_limits_and_five_part_subgroups(md):
    ins = md.inspection
    assert {"x1", "x2", "x3", "x4", "x5"} <= set(ins.columns)
    assert (ins.usl > ins.lsl).all()


# ------------------------------------------------------------------ statistics shared with scenario.js
@pytest.mark.parametrize("x", [-3.0, -1.2, -0.1, 0.0, 0.4, 1.7, 3.5])
def test_erf_matches_math(x):
    assert abs(float(stats.erf(x)) - math.erf(x)) < 2e-7


def test_norm_ppf_inverts_cdf():
    p = np.array([0.001, 0.05, 0.5, 0.9, 0.95, 0.99, 0.999])
    assert np.allclose(stats.norm_cdf(stats.norm_ppf(p)), p, atol=2e-7)


def test_normal_loss_reference_values():
    # G(0) = 1/sqrt(2 pi); G(1.645) ~ 0.0206 (standard tables)
    assert abs(float(stats.normal_loss(0.0)) - 0.398942) < 1e-5
    assert abs(float(stats.normal_loss(1.645)) - 0.02089) < 1e-4


def test_safety_stock_formula():
    ss = stats.safety_stock(np.array([1.65]), np.array([100.0]), np.array([20.0]), np.array([4.0]), np.array([1.0]))
    assert abs(float(ss[0]) - 1.65 * math.sqrt(4 * 400 + 100**2 * 1)) < 1e-9


def test_fill_rate_bounds_and_clamp_score():
    fr = stats.fill_rate(np.array([-1.0, 0.0, 1.0, 3.0]), np.full(4, 10.0), np.full(4, 50.0))
    assert ((fr >= 0) & (fr <= 1)).all() and fr[3] > fr[2] > fr[1] > fr[0]
    assert abs(fr[1] - (1 - 10 * 0.398942 / 50)) < 1e-5
    assert stats.fill_rate(np.array([-3.0]), np.array([100.0]), np.array([10.0]))[0] == 0.0  # clipped
    assert stats.clamp_score(0.95, 0.80, 0.95) == 100.0 and stats.clamp_score(0.5, 0.8, 0.95) == 0.0
    assert abs(stats.clamp_score(0.875, 0.80, 0.95) - 50.0) < 1e-9


# ------------------------------------------------------------------ contracts
def test_resolve_order_adds_upstream_dependencies():
    assert resolve_order(["sourcing"]) == ["planning", "process", "logistics", "procurement", "inventory", "sourcing"]
    assert resolve_order(["process"]) == ["process"]
    with pytest.raises(ContractError):
        resolve_order(["warehouse"])


def test_contract_bus_publish_and_errors(tmp_path):
    bus = ContractBus(tmp_path)
    bus.publish(Contract("process", {"process.x": 1.0}, {"supplier_quality": pd.DataFrame({"a": [1]})}))
    assert bus.has("process") and bus.interface("process", "supplier_quality").shape == (1, 1)
    env = read_envelope(tmp_path, "process")
    assert env["version"] == "2.0" and env["interfaces"] == ["supplier_quality"]
    with pytest.raises(ContractError):
        bus.interface("process", "missing")
    with pytest.raises(ContractError):
        bus.get("logistics")


def test_config_copy_overrides_without_mutating():
    s = load_settings()
    t = s.copy(**{"run.seed": 7})
    assert t.seed == 7 and s.seed == 42


def test_master_data_cache_is_fingerprinted(settings, tmp_path):
    from dataclasses import replace

    from src.shared.config import Settings
    from src.shared.master_data import fingerprint, load_or_generate

    s = Settings(raw=settings.raw, fast=True, paths=replace(settings.paths, data=tmp_path))
    load_or_generate(s)
    assert (tmp_path / "master" / "_fingerprint.txt").read_text() == fingerprint(s)
    t = s.copy(**{"logistics.delivery_points": 300})
    assert fingerprint(t) != fingerprint(s)
    assert len(load_or_generate(t).delivery_points) == 300  # stale cache is not reused
