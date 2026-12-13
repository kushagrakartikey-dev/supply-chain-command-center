"""Dashboard payload + static site build (docs/ for GitHub Pages).

``export_dashboard(state)`` writes ``docs/data/payload.json`` (every figure, KPI, alert, flow and the
scenario base), copies the front-end from ``dashboard/web/`` and vendors the plotly.js bundle that ships
with the installed plotly package (so figure JSON and renderer versions always match). The Dash app reads
the same payload.
"""

from __future__ import annotations

import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import plotly

from src.command_center.scenario import presets
from src.procurement.risk import LABELS as RISK_LABELS
from src.shared.config import ROOT
from src.shared.io_utils import clean_floats, records, save_json
from src.shared.style import MODULE_COLORS, MODULE_LABELS

from . import figures as F

WEB = ROOT / "dashboard" / "web"
SUPPORTING = {
    "sourcing": ["sourcing.addressable_savings_cr", "sourcing.quadrant_moves", "sourcing.contracts_critical", "sourcing.contract_coverage"],
    "planning": ["planning.forecast_wmape_sku", "planning.forecast_bias", "planning.otif_12m", "planning.capacity_alerts"],
    "process": ["process.cpk_projected", "process.rty", "process.pce_future", "process.spc_violations_30d"],
    "procurement": ["procurement.policy_leakage_cr", "procurement.high_risk_suppliers", "procurement.risk_auc", "procurement.tco_uplift"],
    "inventory": ["inventory.dio_optimized", "inventory.wc_release_cr", "inventory.ss_reduction", "inventory.sim_stockout_days"],
    "logistics": ["logistics.last_mile_saving", "logistics.vehicles_used", "logistics.on_time", "logistics.dc_p95_optimized"],
}


def _k(state, kid: str) -> float:
    return state.kpi(kid)


def narratives(state) -> dict[str, str]:
    k = lambda x: _k(state, x)  # noqa: E731
    r = state.results
    pl_fm = next(x for x in r["planning"].kpis if x.id == "planning.forecast_wmape_family").prior
    pl_sw = next(x for x in r["planning"].kpis if x.id == "planning.forecast_wmape_sku").prior
    fill_base = next(x for x in r["inventory"].kpis if x.id == "inventory.fill_rate").prior
    base_cpd = next(x for x in r["logistics"].kpis if x.id == "logistics.cost_per_delivery").prior
    return {
        "sourcing": (
            f"<b>INR {k('sourcing.addressable_savings_cr'):.1f} Cr</b> of addressable savings ({k('sourcing.addressable_savings_pct'):.1%} of "
            f"12-month spend) across four priced levers. Applying the live supplier-failure feed moves "
            f"<b>{int(k('sourcing.quadrant_moves'))} categories</b> to a different Kraljic quadrant."
        ),
        "planning": (
            f"The ensemble cuts family-month forecast error from <b>{pl_fm:.1%} to {k('planning.forecast_wmape_family'):.1%}</b> "
            f"(SKU-week {pl_sw:.1%} to {k('planning.forecast_wmape_sku'):.1%}) on a test window that includes Diwali. "
            f"Customer OTIF is <b>{k('planning.otif_12m'):.1%}</b> against a 95% target."
        ),
        "process": (
            f"Average Cpk is <b>{k('process.avg_cpk'):.2f}</b> and no step reaches 1.33. Tool wear on Machine 5, monsoon humidity and the "
            f"Shift C set-up on Machine 3 explain most of the variation; centring and removing them projects "
            f"<b>Cpk {k('process.cpk_projected'):.2f}</b> and PCE {k('process.pce_current'):.0%} to {k('process.pce_future'):.0%}."
        ),
        "procurement": (
            f"Policy compliance scores <b>{k('procurement.compliance_score'):.0f}/100</b> with INR {k('procurement.policy_leakage_cr'):.1f} Cr "
            f"of priced leakage. The risk model (out-of-time AUC {k('procurement.risk_auc'):.2f}, median "
            f"{k('procurement.risk_median_lead_days'):.0f} days of warning) flags <b>{int(k('procurement.high_risk_suppliers'))} suppliers</b> "
            f"at high risk; TCO runs {k('procurement.tco_uplift'):.1%} above purchase price."
        ),
        "inventory": (
            f"Expected fill rate rises from <b>{fill_base:.1%} to {k('inventory.fill_rate'):.1%}</b> with "
            f"{k('inventory.ss_reduction'):.0%} less safety stock. DIO falls from {k('inventory.dio_current'):.0f} to "
            f"{k('inventory.dio_optimized'):.0f} days, releasing <b>INR {k('inventory.wc_release_cr'):.1f} Cr</b> of working capital."
        ),
        "logistics": (
            f"OR-Tools routing cuts last-mile cost per delivery from <b>INR {base_cpd:.0f} to INR {k('logistics.cost_per_delivery'):.0f}</b> "
            f"({k('logistics.last_mile_saving'):.0%}) using {int(k('logistics.vehicles_used'))} of {int(k('logistics.fleet_size'))} vehicles. "
            f"No MFC expansion pays back at today's volume (best break-even {k('logistics.mfc_breakeven_multiple'):.0f}x)."
        ),
    }


def build_payload(state) -> dict[str, Any]:
    s, r, cc, md = state.settings, state.results, state.cc, state.md
    reg = {k["id"]: k for k in state.kpis()}
    pl, pr, pc, inv, lg, so = (r[m] for m in ("planning", "process", "procurement", "inventory", "logistics", "sourcing"))

    figs: dict[str, Any] = {
        "domain_dumbbell": F.domain_dumbbell(cc["health"]),
        "sankey": F.sankey(cc["flows"]),
        "kraljic": F.kraljic(so.tables["kraljic"]),
        "spend_treemap": F.spend_treemap(so.tables["spend_cube"], md.categories),
        "savings_waterfall": F.waterfall(
            ["Contract renegotiation", "Maverick elimination", "Tail consolidation", "TCO re-allocation", "Addressable savings"],
            [*(so.tables["savings_levers"].saving_inr / 1e7), 0.0],
            ["relative"] * 4 + ["total"],
            "INR Cr per year",
        ),
        "contract_pipeline": F.contract_pipeline(so.tables["pipeline_by_quarter"], so.tables["contract_pipeline"]),
        "leverage": F.leverage(so.tables["negotiation"]),
        "consensus_waterfall": F.waterfall(
            ["Statistical forecast", "Overrides requested", "Overrides not accepted", "Capacity cap", "Consensus plan"],
            [pl.extras["waterfall"][k] / 1e7 for k in ("statistical", "override_requested", "override_rejected", "supply_cap")] + [0.0],
            ["absolute", "relative", "relative", "relative", "total"],
            "12-week plan value at cost (INR Cr)",
        ),
        "model_accuracy": F.model_accuracy(pl.tables["forecast_accuracy"]),
        "otif": F.otif_chart(pl.tables["otif_monthly"]),
        "cusum": F.cusum(pr.tables["cusum"]),
        "cpk_steps": F.cpk_steps(pr.tables["capability"], pr.tables["improvement_projection"]),
        "pareto": F.pareto(pr.tables["defect_pareto"]),
        "vsm": F.vsm(pr.tables["vsm"], pr.extras["vsm_summary"]),
        "fmea": F.fmea_matrix(pr.tables["fmea"]),
        "cpk_heatmap": F.cpk_heatmap(pr.tables["capability_machine_shift"], pr.tables["capability"]),
        "risk_scatter": F.risk_scatter(pc.tables["supplier_risk"], pc.tables["tco"].set_index("supplier_id").annual_spend_inr),
        "tco_stack": F.tco_stack(pc.tables["tco"]),
        "eudr_network": F.eudr_network(pc.extras["eudr_graph"], pc.tables["eudr_chains"]),
        "compliance_buyers": F.compliance_buyers(pc.tables["compliance_buyer"]),
        "mc_frontier": F.mc_frontier(inv.tables["monte_carlo_summary"]),
        "abc_xyz": F.abc_xyz(inv.tables["sku_policy"]),
        "dio_family": F.dio_family(inv.tables["dio_by_family"]),
        "mc_hist": F.mc_hist(inv.tables["monte_carlo_runs"]),
        "route_map": F.route_map(lg.tables["route_stops_opt"], lg.tables["route_stops_base"], md.depots),
        "fleet_curve": F.fleet_curve(lg.tables["fleet_curve"], len(md.fleet)),
        "fleet_cost": F.fleet_cost(lg.tables["fleet_curve"]),
        "network_map": F.network_map(lg.tables["network_scenarios"], lg.tables["network_sites"], md.depots, md.delivery_points),
        "elbow": F.elbow(lg.tables["network_scenarios"]),
        "dc_sim": F.dc_sim(lg.tables["dc_simulation"]),
    }
    hist, fut, bt = pl.extras["family_history"], pl.extras["family_forecast"], pl.extras["family_backtest"]
    families = sorted(hist.family.unique())
    for f in families:
        figs[f"forecast:{f}"] = F.forecast(hist, fut, bt, f)
    cap = pr.tables["capability"].sort_values("cpk")
    steps = [{"step": int(x.step), "label": f"{int(x.step)}. {x.step_name} ({x.machine}) - Cpk {x.cpk:.2f}"} for x in cap.itertuples()]
    for x in cap.itertuples():
        figs[f"spc:{int(x.step)}"] = F.spc(pr.tables["spc_charts"], int(x.step), x.characteristic)
    risk = pc.tables["supplier_risk"]
    shap_sup = risk.head(12)
    for x in shap_sup.itertuples():
        figs[f"shap:{x.supplier_id}"] = F.shap_waterfall(pc.tables["shap"], risk, x.supplier_id, RISK_LABELS)

    net = lg.tables["network_scenarios"]
    alerts = cc["alerts"]
    lev = so.tables["savings_levers"]
    payload = {
        "meta": {
            "company": s["company"]["name"],
            "description": s["company"]["description"],
            "as_of": str(s.as_of.date()),
            "generated": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
            "fast_mode": s.fast,
            "seed": s.seed,
            "author": s["author"],
            "counts": {
                "skus": len(md.skus),
                "suppliers": len(md.suppliers),
                "categories": len(md.categories),
                "pos": len(md.po_lines),
                "spend_cr": round(_k(state, "procurement.annual_spend_cr"), 1),
                "orders_day": len(md.day_orders),
                "process_subgroups": len(md.process_subgroups),
                "kpis": len(reg),
            },
            "plotly_js": plotly.__version__,
            "module_colors": {m: f"#{c}" for m, c in MODULE_COLORS.items()},
            "module_labels": MODULE_LABELS,
        },
        "health": {
            "today": cc["health"]["score_today"],
            "plan": cc["health"]["score_plan"],
            "band_today": cc["health_band_today"],
            "band_plan": cc["health_band_plan"],
            "domain_today": cc["health"]["domain_today"],
            "domain_plan": cc["health"]["domain_plan"],
            "weights": cc["health"]["weights"],
        },
        "headline": cc["headline"],
        "supporting": {m: [reg[k] for k in ks if k in reg] for m, ks in SUPPORTING.items()},
        "kpis": list(reg.values()),
        "alerts": records(alerts.drop(columns=["top5"]).assign(top5=alerts.top5.astype(bool))),
        "flows": records(cc["flows"]),
        "narratives": narratives(state),
        "figures": figs,
        "selectors": {
            "families": families,
            "steps": steps,
            "shap_suppliers": [{"id": x.supplier_id, "label": f"{x.supplier_name} - {x.p_fail:.0%} ({x.band})"} for x in shap_sup.itertuples()],
        },
        "tables": {
            "alerts_watch": records(alerts[~alerts.top5][["type", "module_label", "severity", "title", "impact_inr", "action"]]),
            "levers": records(lev),
            "contracts": records(
                so.tables["contract_pipeline"].head(12)[
                    ["contract_id", "supplier_name", "category_id", "urgency", "days_to_expiry", "savings_opportunity_inr", "action"]
                ]
            ),
            "capacity": records(
                pl.tables["capacity_alerts"]
                .drop_duplicates("supplier_id")
                .head(8)[["supplier_name", "first_breach_week", "utilisation", "shortfall_units"]]
            ),
            "root_causes": records(pr.tables["root_causes"]),
            "risk_top": records(risk.head(10)[["supplier_name", "category_id", "p_fail", "band", "grade", "blocked", "top_drivers", "action"]]),
            "network": records(
                net[["design", "sites", "p", "sla", "avg_km", "variable_saving", "opex_delta", "capex", "npv_5y", "breakeven_multiple", "is_current"]]
            ),
            "dc": records(lg.tables["dc_simulation"][["scenario", "pickers", "packers", "p50", "p95", "throughput_per_day"]]),
            "presets": records(cc["preset_table"]),
            "stockout": records(
                inv.tables["stockout_risk"].head(10)[["sku_id", "family", "abc", "first_stockout_day", "stockout_days", "lost_margin_inr"]]
            ),
        },
        "npv": {
            "wacc": s["procurement_policy"]["wacc"],
            "growth": s["logistics"]["volume_growth"],
            "years": s["logistics"]["npv_years"],
            "designs": records(net[["design", "sites", "sla", "variable_saving", "opex_delta", "capex", "is_current"]]),
        },
        "scenario": {"base": cc["scenario_base"], "presets": presets(cc["scenario_base"]), "config": s["scenario"]},
    }
    return clean_floats(payload, 6)


def export_dashboard(state, docs: Path | None = None) -> dict[str, Path]:
    docs = docs or state.settings.paths.docs
    payload = build_payload(state)
    out = {"payload": save_json(payload, docs / "data" / "payload.json", indent=None)}
    if WEB.exists() and docs.resolve() != WEB.resolve():
        for src in WEB.rglob("*"):
            if src.is_file():
                dst = docs / src.relative_to(WEB)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
    vendor = docs / "vendor" / "plotly.min.js"
    vendor.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(Path(plotly.__file__).parent / "package_data" / "plotly.min.js", vendor)
    (docs / ".nojekyll").write_text("", encoding="utf-8")
    out["site"] = docs / "index.html"
    # standalone HTML maps (blueprint: "saves all HTML maps")
    maps = state.settings.paths.maps
    maps.mkdir(parents=True, exist_ok=True)
    import plotly.graph_objects as go

    for name in ("route_map", "network_map"):
        go.Figure(payload["figures"][name]).write_html(maps / f"{name}.html", include_plotlyjs="cdn", full_html=True)
    out["maps"] = maps
    return out


__all__ = ["build_payload", "export_dashboard", "pd"]
