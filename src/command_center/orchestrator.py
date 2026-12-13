"""Run the Command Center end to end: master data -> modules (dependency order) -> feedback loop ->
Command Center layer (health, alerts, flows, scenarios, KPI registry) -> table exports.

Reporting (Excel, Tableau, Power BI, dashboard payload) is driven from the returned :class:`RunState`.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from src.inventory import engine as inventory
from src.logistics import engine as logistics
from src.planning import engine as planning
from src.process import engine as process
from src.procurement import engine as procurement
from src.shared.config import Settings
from src.shared.contracts import RUN_ORDER, ContractBus, resolve_order
from src.shared.io_utils import save_json, save_table
from src.shared.kpi import ModuleResult
from src.shared.master_data import MasterData, load_or_generate
from src.sourcing import engine as sourcing

from .flows import ledger
from .health import alerts, band, health
from .scenario import build_base, compute, preset_table, presets

log = logging.getLogger("scc")
ENGINES = {"planning": planning, "process": process, "logistics": logistics, "procurement": procurement, "inventory": inventory, "sourcing": sourcing}
EXPORT_TABLES = {  # tables written to outputs/tables/<module>/ (small, reviewable)
    "planning": ["forecast_accuracy", "sku_demand_stats", "override_log", "capacity_alerts", "otif_monthly", "otif_channel"],
    "process": [
        "capability",
        "improvement_projection",
        "spc_alerts",
        "defect_pareto",
        "anova",
        "correlations",
        "root_causes",
        "vsm",
        "eight_wastes",
        "fmea",
        "control_plan",
        "supplier_quality",
    ],
    "logistics": ["routes_opt", "routes_base", "fleet_curve", "network_scenarios", "dc_simulation", "lane_lead_times"],
    "procurement": [
        "compliance_buyer",
        "compliance_department",
        "leakage",
        "scorecard_latest",
        "supplier_risk",
        "risk_importance",
        "risk_detection",
        "tco",
        "tco_tornado",
        "eudr_chains",
        "auto_po_review",
    ],
    "inventory": [
        "sku_policy",
        "sku_routing",
        "service_curve",
        "multi_echelon",
        "monte_carlo_summary",
        "auto_pos",
        "dio_by_family",
        "liquidation",
        "stockout_risk",
    ],
    "sourcing": ["hhi", "pvm", "kraljic", "negotiation", "contract_pipeline", "award_lp", "savings_levers"],
}


@dataclass
class RunState:
    settings: Settings
    md: MasterData
    results: dict[str, ModuleResult] = field(default_factory=dict)
    bus: ContractBus | None = None
    cc: dict[str, Any] = field(default_factory=dict)
    timings: dict[str, float] = field(default_factory=dict)

    def kpis(self) -> list[dict[str, Any]]:
        return [k.to_dict() for m in RUN_ORDER if m in self.results for k in self.results[m].kpis]

    def kpi(self, kid: str) -> float:
        module = kid.split(".")[0]
        return self.results[module].kpi(kid.split(".", 1)[1]).value


def run(settings: Settings, modules: list[str] | None = None, regenerate: bool = False) -> RunState:
    s = settings
    s.paths.ensure()
    t0 = time.time()
    md = load_or_generate(s, regenerate=regenerate)
    state = RunState(settings=s, md=md, bus=ContractBus(s.paths.contracts))
    state.timings["master_data"] = time.time() - t0
    order = resolve_order(modules or list(ENGINES))
    for m in order:
        t = time.time()
        log.info("running %s", m)
        state.results[m] = ENGINES[m].run(md, s, state.bus)
        if m == "inventory" and "procurement" in state.results:  # Output 5 -> Output 4 feedback loop
            state.results["procurement"] = procurement.review_auto_pos(state.results["procurement"], md, s, state.bus)
        state.timings[m] = time.time() - t
    if set(ENGINES) <= set(state.results):
        t = time.time()
        command_center(state)
        state.timings["command_center"] = time.time() - t
    export_tables(state)
    return state


def command_center(state: RunState) -> None:
    s, res = state.settings, state.results
    h = health(res, s["health_weights"])
    al = alerts(res, s)
    fl = ledger(res)
    base = build_base(res, state.md, s)
    base_eval = compute(base, {})
    pt = preset_table(base)
    headline = {m: next(k for k in res[m].kpis if k.headline).to_dict() for m in RUN_ORDER}
    state.cc = {
        "health": h,
        "health_band_today": band(h["score_today"]),
        "health_band_plan": band(h["score_plan"]),
        "alerts": al,
        "flows": fl,
        "scenario_base": base,
        "scenario_base_eval": base_eval,
        "scenario_presets": presets(base),
        "preset_table": pt,
        "headline": headline,
    }
    registry = {
        "company": s["company"]["name"],
        "as_of": str(s.as_of.date()),
        "fast_mode": s.fast,
        "seed": s.seed,
        "health": {
            "today": h["score_today"],
            "plan": h["score_plan"],
            "domain_today": h["domain_today"],
            "domain_plan": h["domain_plan"],
            "weights": h["weights"],
        },
        "headline": headline,
        "kpis": state.kpis(),
        "alerts_top5": al[al.top5].drop(columns=["top5"]).to_dict(orient="records"),
        "flows": fl.to_dict(orient="records"),
    }
    save_json(registry, s.paths.contracts / "kpi_registry.json")
    save_json(base, s.paths.contracts / "scenario_base.json", indent=None)


def export_tables(state: RunState) -> None:
    root = state.settings.paths.tables
    for m, names in EXPORT_TABLES.items():
        if m not in state.results:
            continue
        for n in names:
            df = state.results[m].tables.get(n)
            if isinstance(df, pd.DataFrame) and len(df):
                save_table(df, root / m / f"{n}.csv")
    if state.cc:
        save_table(state.cc["alerts"], root / "command_center" / "alerts.csv")
        save_table(state.cc["flows"], root / "command_center" / "flows.csv")
        save_table(state.cc["preset_table"], root / "command_center" / "scenario_presets.csv")
