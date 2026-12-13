"""Star schema shared by the Tableau and Power BI packages.

Every table is cut from the same :class:`RunState` that produced the KPI registry, so a measure that
re-aggregates a fact table (Forecast WMAPE, OTIF, Cpk, fill rate, DIO, last-mile cost, policy leakage,
health) lands on exactly the registry value; ``tests/test_bi.py`` recomputes them from the CSVs.

Design rules
* pure star: facts join to dimensions, dimensions never join to each other (no ambiguous filter paths);
* snake_case columns, ISO dates, booleans written as 0/1 integers (portable across Tableau, Power Query
  and Hyper COPY);
* a manifest (``_manifest.json``) records every table's columns, logical types, primary key and foreign
  keys; the Tableau and Power BI generators are driven from it, so the three never drift apart.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from src.shared.io_utils import save_json
from src.shared.style import MODULE_COLORS, MODULE_LABELS

MODULE_OUTPUT = {"sourcing": 1, "planning": 2, "process": 3, "procurement": 4, "inventory": 5, "logistics": 6, "command_center": 0}


@dataclass
class StarTable:
    name: str
    df: pd.DataFrame
    pk: list[str] = field(default_factory=list)
    fks: list[tuple[str, str, str]] = field(default_factory=list)  # (column, dim table, dim column)
    description: str = ""

    def types(self) -> dict[str, str]:
        """Logical type per column: string | integer | real | date."""
        out = {}
        for c in self.df.columns:
            s = self.df[c]
            if pd.api.types.is_datetime64_any_dtype(s):
                out[c] = "date"
            elif pd.api.types.is_bool_dtype(s) or pd.api.types.is_integer_dtype(s):
                out[c] = "integer"
            elif pd.api.types.is_float_dtype(s):
                out[c] = "real"
            else:
                out[c] = "string"
        return out


def _bools_to_int(df: pd.DataFrame) -> pd.DataFrame:
    """Boolean (or all-boolean object) columns -> 0/1 integers."""
    df = df.copy()
    for c in df.columns:
        col = df[c]
        if pd.api.types.is_bool_dtype(col):
            df[c] = col.astype(int)
        elif col.dtype == object:
            nn = col.dropna()
            if len(nn) and nn.map(lambda v: isinstance(v, bool | np.bool_)).all():
                df[c] = col.fillna(False).astype(bool).astype(int)
    return df


def _dates(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    df = df.copy()
    for c in cols:
        df[c] = pd.to_datetime(df[c]).dt.normalize()
    return df


def build(state) -> dict[str, StarTable]:
    s, md, R = state.settings, state.md, state.results
    pln, proc, log, pro, inv, src = (R[m] for m in ("planning", "process", "logistics", "procurement", "inventory", "sourcing"))
    as_of = s.as_of
    t: dict[str, StarTable] = {}

    # ------------------------------------------------------------------ dimensions
    cal = md.calendar.set_index("week_start")
    days = pd.DataFrame({"date": pd.date_range("2024-01-01", "2026-12-31", freq="D")})
    days["year"] = days.date.dt.year
    days["quarter"] = days.date.dt.quarter
    days["year_quarter"] = days.year.astype(str) + "-Q" + days.quarter.astype(str)
    days["month"] = days.date.dt.month
    days["month_start"] = days.date.dt.to_period("M").dt.to_timestamp()
    days["week_start"] = days.date - pd.to_timedelta(days.date.dt.day_of_week, unit="D")
    days["week_of_year"] = days.date.dt.isocalendar().week.astype(int)
    days["fiscal_year"] = np.where(days.month >= 4, "FY" + (days.year + 1).astype(str).str[-2:], "FY" + days.year.astype(str).str[-2:])
    days["festival"] = days.week_start.map(cal.festival).fillna("")
    days["is_history"] = (days.date < as_of).astype(int)
    t["dim_date"] = StarTable(
        "dim_date", days, ["date"], description="Daily calendar 2024-2026 with ISO week, fiscal year (Apr-Mar) and festival weeks."
    )

    pol = inv.tables["sku_policy"].set_index("sku_id")
    sk = md.skus[
        [
            "sku_id",
            "sku_name",
            "family",
            "category_id",
            "unit_cost",
            "unit_price",
            "weight_kg",
            "case_pack",
            "moq",
            "primary_supplier_id",
            "backup_supplier_id",
            "variability",
        ]
    ].copy()
    for c in ("abc", "xyz", "segment", "fsn"):
        sk[c] = sk.sku_id.map(pol[c])
    sk["routed_supplier_id"] = sk.sku_id.map(pol.supplier_id)
    t["dim_sku"] = StarTable("dim_sku", sk, ["sku_id"], description="500 aftermarket SKUs with ABC-XYZ-FSN segments and supplier routing.")

    risk = pro.tables["supplier_risk"].set_index("supplier_id")
    latest = pro.tables["scorecard_latest"].set_index("supplier_id")
    sup = md.suppliers[
        [
            "supplier_id",
            "supplier_name",
            "category_id",
            "country",
            "state",
            "city",
            "lat",
            "lon",
            "msme",
            "preferred",
            "payment_terms_days",
            "iatf16949",
        ]
    ].copy()
    sup["grade"] = sup.supplier_id.map(latest.grade).fillna("NA")
    sup["risk_band"] = sup.supplier_id.map(risk.band).fillna("Low")
    sup["blocked"] = sup.supplier_id.map(risk.blocked).fillna(False).astype(bool)
    t["dim_supplier"] = StarTable("dim_supplier", _bools_to_int(sup), ["supplier_id"], description="116 suppliers with latest grade and risk band.")

    kj = src.tables["kraljic"].set_index("category_id")
    cat = md.categories[["category_id", "category", "type", "eudr", "crit", "subst", "vol"]].copy()
    cat["quadrant"] = cat.category_id.map(kj.quadrant)
    cat["strategy"] = cat.category_id.map(kj.strategy)
    t["dim_category"] = StarTable("dim_category", cat, ["category_id"], description="16 procurement categories with Kraljic quadrant and strategy.")

    loc = pd.concat(
        [
            md.plants.rename(columns={"plant_id": "location_id", "plant_name": "location_name"}).assign(location_type="Plant", existing=1),
            md.depots.rename(columns={"depot_id": "location_id", "depot_name": "location_name", "type": "location_type"})[
                ["location_id", "location_name", "lat", "lon", "location_type"]
            ].assign(existing=1),
            md.mfc_candidates.rename(columns={"site_id": "location_id", "site_name": "location_name"}).assign(
                location_type="Candidate MFC", existing=0
            ),
        ],
        ignore_index=True,
    )[["location_id", "location_name", "location_type", "lat", "lon", "existing"]]
    t["dim_location"] = StarTable("dim_location", loc, ["location_id"], description="Plant, DC, MFC, hub and the 15 candidate MFC sites.")

    mods = pd.DataFrame(
        [
            {
                "module_id": m,
                "module_label": MODULE_LABELS.get(m, "Command Center"),
                "output_no": MODULE_OUTPUT[m],
                "color_hex": "#" + MODULE_COLORS[m],
            }
            for m in MODULE_OUTPUT
        ]
    )
    t["dim_module"] = StarTable(
        "dim_module", mods.sort_values("output_no"), ["module_id"], description="The six portfolio outputs plus the Command Center."
    )

    # ------------------------------------------------------------------ facts: planning
    hist = md.demand[["sku_id", "week_start", "week_idx", "sales", "stockout_flag", "promo_flag"]].copy()
    hist["is_forecast"] = 0
    fc = pln.tables["forecast"][["sku_id", "week_idx", "forecast", "lo80", "hi80", "lo95", "hi95"]]
    fut = md.future_promos.merge(fc, on=["sku_id", "week_idx"])
    fut = fut.merge(pln.tables["consensus_plan"][["sku_id", "week_idx", "consensus"]], on=["sku_id", "week_idx"])
    fut["is_forecast"] = 1
    fut["stockout_flag"] = False
    dem = pd.concat([hist, fut], ignore_index=True)
    bt = pln.tables["backtest"][["sku_id", "week_start", "actual", "censored", "planner", "ensemble"]].rename(
        columns={"actual": "bt_actual", "censored": "bt_censored", "planner": "bt_planner", "ensemble": "bt_ensemble"}
    )
    bt["bt_flag"] = 1
    dem = _dates(dem, ["week_start"]).merge(_dates(bt, ["week_start"]), on=["sku_id", "week_start"], how="left")
    dem["bt_flag"] = dem.bt_flag.fillna(0).astype(int)
    dem["bt_censored"] = dem.bt_censored.fillna(False).astype(bool)
    dem = dem.sort_values(["sku_id", "week_idx"]).reset_index(drop=True)
    t["fact_demand"] = StarTable(
        "fact_demand",
        _bools_to_int(dem),
        ["sku_id", "week_start"],
        [("sku_id", "dim_sku", "sku_id"), ("week_start", "dim_date", "date")],
        "Weekly sales (104 wks), 12-week ensemble forecast with 80/95% intervals, consensus plan, and the "
        "12-week backtest (actual, planner baseline, ensemble).",
    )
    co = md.customer_orders.copy()
    co["otif_flag"] = (co.on_time & co.in_full).astype(int)
    t["fact_customer_order"] = StarTable(
        "fact_customer_order",
        _bools_to_int(_dates(co, ["order_date"])),
        ["order_id"],
        [("sku_id", "dim_sku", "sku_id"), ("order_date", "dim_date", "date"), ("depot_id", "dim_location", "location_id")],
        "Customer orders 2025 with on-time / in-full flags (OTIF).",
    )

    # ------------------------------------------------------------------ facts: procurement
    f = pro.tables["po_flags"]
    year = f[f.po_date >= as_of - pd.Timedelta(days=365)]
    keep = [
        "po_id",
        "po_date",
        "supplier_id",
        "category_id",
        "buyer_id",
        "department",
        "quantity",
        "unit_price",
        "contract_price",
        "po_value",
        "quotes",
        "on_contract",
        "preferred_supplier",
        "payment_terms_days",
        "missing_quotes",
        "off_contract",
        "non_preferred",
        "split_po",
        "single_source",
        "late_payment",
        "days_late",
        "leak_off_contract",
        "leak_missing_quotes",
        "leak_split_po",
        "leak_non_preferred",
        "leak_late_payment",
        "leakage_inr",
        "severity",
        "any_violation",
        "on_time",
        "in_full",
        "otif",
        "lead_days",
    ]
    po = _dates(year[keep], ["po_date"]).rename(
        columns={
            c: f"{c}_flag" for c in ("missing_quotes", "off_contract", "non_preferred", "split_po", "single_source", "late_payment", "any_violation")
        }
    )
    t["fact_purchase_order"] = StarTable(
        "fact_purchase_order",
        _bools_to_int(po),
        ["po_id"],
        [("supplier_id", "dim_supplier", "supplier_id"), ("category_id", "dim_category", "category_id"), ("po_date", "dim_date", "date")],
        "12-month PO lines with the six policy-rule flags, priced leakage and receipt OTIF.",
    )
    sc = pro.tables["scorecards"][
        [
            "supplier_id",
            "quarter",
            "otif",
            "in_full",
            "rel_price",
            "spend",
            "cpk_q",
            "quality",
            "delivery",
            "cost",
            "service",
            "esg",
            "score",
            "grade",
            "trend",
        ]
    ].copy()
    t["fact_supplier_scorecard"] = StarTable(
        "fact_supplier_scorecard",
        sc,
        ["supplier_id", "quarter"],
        [("supplier_id", "dim_supplier", "supplier_id")],
        "Quarterly scorecards (Quality 30, Delivery 25, Cost 25, Service 10, ESG 10).",
    )
    rk = pro.tables["supplier_risk"][
        [
            "supplier_id",
            "supplier_name",
            "p_fail",
            "band",
            "blocked",
            "action",
            "top_drivers",
            "otd_3m",
            "fin_health",
            "fin_trend",
            "cpk_3m",
            "cap_util",
            "grade",
        ]
    ].copy()
    t["fact_supplier_risk"] = StarTable(
        "fact_supplier_risk",
        _bools_to_int(rk),
        ["supplier_id"],
        [("supplier_id", "dim_supplier", "supplier_id")],
        "60-180 day failure probability (XGBoost), band, block flag and top SHAP drivers.",
    )
    tco = pro.tables["tco"][
        [
            "supplier_id",
            "category_id",
            "price",
            "freight_duty",
            "quality",
            "carrying",
            "working_capital",
            "risk",
            "carbon",
            "tco",
            "tco_uplift",
            "annual_spend_inr",
            "price_rank",
            "tco_rank",
            "cheapest_price_not_tco",
        ]
    ].copy()
    tco["risk_band"] = tco.supplier_id.map(risk.band).fillna("Low")
    t["fact_supplier_tco"] = StarTable(
        "fact_supplier_tco",
        _bools_to_int(tco),
        ["supplier_id"],
        [("supplier_id", "dim_supplier", "supplier_id"), ("category_id", "dim_category", "category_id")],
        "Seven-component TCO per INR of benchmark price with 12-month spend.",
    )

    # ------------------------------------------------------------------ facts: inventory
    ip = inv.tables["sku_policy"][
        [
            "sku_id",
            "category_id",
            "family",
            "abc",
            "xyz",
            "supplier_id",
            "rerouted",
            "mu_weekly",
            "sigma_weekly",
            "lt_weeks",
            "lt_sd_weeks",
            "z",
            "ss_units",
            "rop_units",
            "order_qty",
            "fill_rate_opt",
            "fill_rate_base",
            "ss_value",
            "ss_base_value",
            "avg_inv_opt_value",
            "avg_inv_base_value",
            "on_hand_value",
            "excess_value",
            "revenue_week",
            "cogs_week",
            "unit_cost",
            "unit_price",
        ]
    ].copy()
    t["fact_inventory_policy"] = StarTable(
        "fact_inventory_policy",
        _bools_to_int(ip),
        ["sku_id"],
        [("sku_id", "dim_sku", "sku_id"), ("category_id", "dim_category", "category_id"), ("supplier_id", "dim_supplier", "supplier_id")],
        "Per-SKU policy: demand, lead time, SS, ROP, order qty, fill rates, inventory values, excess.",
    )

    # ------------------------------------------------------------------ facts: process
    cap = proc.tables["capability"][
        [
            "step",
            "step_name",
            "machine",
            "characteristic",
            "lsl",
            "usl",
            "mean",
            "cp",
            "cpk",
            "pp",
            "ppk",
            "yield",
            "dpmo",
            "sigma_level",
            "produced",
            "defects",
        ]
    ].copy()
    cap["cpk_after"] = cap.step.map(proc.tables["improvement_projection"].set_index("step").cpk_after)
    cap["cpk_prior"] = cap.step.map(proc.tables["capability_prior"].set_index("step").cpk)
    cap["location_id"] = md.plants.plant_id.iloc[0]
    t["fact_process_capability"] = StarTable(
        "fact_process_capability",
        cap,
        ["step"],
        [("location_id", "dim_location", "location_id")],
        "Cp/Cpk/Pp/Ppk, yield, DPMO and projected Cpk for the 12 sub-assembly steps (last 90 days).",
    )
    spc = proc.tables["spc_charts"][["step", "date", "shift", "seq", "xbar", "range", "center", "ucl", "lcl", "violation"]].copy()
    spc["violation"] = spc.violation.fillna("")
    spc["violation_flag"] = (spc.violation != "").astype(int)
    t["fact_spc"] = StarTable(
        "fact_spc",
        _dates(spc, ["date"]),
        ["step", "date", "shift"],
        [("date", "dim_date", "date")],
        "Monitored X-bar subgroups (60 days) with control limits and Western Electric rule hits.",
    )
    par = proc.tables["defect_pareto"][["defect_type", "count", "unit_cost", "cost_inr", "cum_share", "vital_few"]].copy()
    t["fact_defect_pareto"] = StarTable(
        "fact_defect_pareto", _bools_to_int(par), ["defect_type"], description="Cost-weighted defect Pareto, 12 months."
    )

    # ------------------------------------------------------------------ facts: logistics
    rt = pd.concat([log.tables["routes_opt"].assign(plan="optimized"), log.tables["routes_base"].assign(plan="baseline")], ignore_index=True)
    rt = rt[
        [
            "plan",
            "depot_id",
            "vehicle_id",
            "vehicle_type",
            "stops",
            "km",
            "load_kg",
            "capacity_kg",
            "utilisation",
            "duration_h",
            "late_stops",
            "cost_inr",
        ]
    ]
    t["fact_routes"] = StarTable(
        "fact_routes",
        rt,
        ["plan", "vehicle_id"],
        [("depot_id", "dim_location", "location_id")],
        "Route summaries for the representative day: OR-Tools CVRPTW vs beat-planning baseline.",
    )
    pl_rows = [{"plan": "optimized", **log.extras["plan_opt"]}, {"plan": "baseline", **log.extras["plan_base"]}]
    t["fact_logistics_plan"] = StarTable(
        "fact_logistics_plan", pd.DataFrame(pl_rows), ["plan"], description="Plan-level last-mile totals (orders, vehicles, km, cost, on-time)."
    )

    # ------------------------------------------------------------------ facts: sourcing
    kjf = src.tables["kraljic"][
        [
            "category_id",
            "category",
            "supply_risk_static",
            "supply_risk",
            "profit_impact",
            "quadrant_static",
            "quadrant",
            "moved_by_risk_feed",
            "hhi",
            "annual_spend",
            "p_fail_w",
        ]
    ].copy()
    t["fact_kraljic"] = StarTable(
        "fact_kraljic",
        _bools_to_int(kjf),
        ["category_id"],
        [("category_id", "dim_category", "category_id")],
        "Kraljic axes per category (static desk score vs live supplier-risk feed).",
    )
    lev = src.tables["savings_levers"].copy()
    lev.insert(0, "lever_id", [f"L{i + 1}" for i in range(len(lev))])
    t["fact_savings_levers"] = StarTable(
        "fact_savings_levers", lev, ["lever_id"], description="Four independently priced addressable-savings levers."
    )

    # ------------------------------------------------------------------ facts: command center
    k = pd.DataFrame(state.kpis())
    k = k.rename(columns={"id": "kpi_id", "module": "module_id"})[
        [
            "kpi_id",
            "module_id",
            "label",
            "value",
            "unit",
            "fmt",
            "higher_is_better",
            "target",
            "prior",
            "prior_label",
            "delta",
            "status",
            "headline",
            "description",
        ]
    ]
    t["fact_kpi"] = StarTable(
        "fact_kpi",
        _bools_to_int(k),
        ["kpi_id"],
        [("module_id", "dim_module", "module_id")],
        "The full KPI registry (single source of truth) with targets, priors and RAG status.",
    )
    h = state.cc["health"]
    hl = pd.DataFrame(
        [
            {
                "module_id": m,
                "module_label": MODULE_LABELS[m],
                "weight": h["weights"][m],
                "score_today": h["domain_today"][m],
                "score_plan": h["domain_plan"][m],
            }
            for m in h["weights"]
        ]
    )
    t["fact_health"] = StarTable(
        "fact_health",
        hl,
        ["module_id"],
        [("module_id", "dim_module", "module_id")],
        "Domain health scores today vs plan executed, with Health Score weights.",
    )
    al = state.cc["alerts"].rename(columns={"module": "module_id"})[
        ["rank", "module_id", "type", "severity", "title", "detail", "impact_inr", "impact_basis", "action", "owner", "top5"]
    ]
    t["fact_alerts"] = StarTable(
        "fact_alerts",
        _bools_to_int(al),
        ["rank"],
        [("module_id", "dim_module", "module_id")],
        "Business-impact alerts (expected annual INR) with the War Room top 5 flagged.",
    )
    fl = state.cc["flows"].rename(columns={"source": "source_module", "target": "target_module"}).copy()
    fl.insert(0, "flow_id", [f"F{i + 1:02d}" for i in range(len(fl))])
    t["fact_flows"] = StarTable(
        "fact_flows",
        fl,
        ["flow_id"],
        [("source_module", "dim_module", "module_id"), ("target_module", "dim_module", "module_id")],
        "Cross-module interfaces with the INR value each carries (Sankey source).",
    )
    sc2 = state.cc["preset_table"].copy()
    sc2.insert(0, "scenario_id", [f"S{i}" for i in range(len(sc2))])
    t["fact_scenarios"] = StarTable("fact_scenarios", sc2, ["scenario_id"], description="What-if presets from the scenario engine.")
    return t


def write(tables: dict[str, StarTable], directory: Path) -> dict[str, Any]:
    """Write CSVs + manifest. Returns the manifest."""
    directory.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = {"tables": {}}
    for name, st in tables.items():
        df = st.df.copy()
        types = st.types()
        for c, ty in types.items():
            if ty == "date":
                df[c] = df[c].dt.strftime("%Y-%m-%d")
        df.to_csv(directory / f"{name}.csv", index=False, encoding="utf-8", lineterminator="\n")
        manifest["tables"][name] = {
            "file": f"{name}.csv",
            "rows": int(len(df)),
            "columns": [{"name": c, "type": types[c]} for c in df.columns],
            "primary_key": st.pk,
            "foreign_keys": [{"column": c, "table": tt, "ref": rc} for c, tt, rc in st.fks],
            "description": st.description,
        }
    save_json(manifest, directory / "_manifest.json")
    return manifest


def relationships(manifest: dict[str, Any]) -> list[dict[str, str]]:
    rels = []
    for name, meta in manifest["tables"].items():
        for fk in meta["foreign_keys"]:
            rels.append({"from_table": name, "from_column": fk["column"], "to_table": fk["table"], "to_column": fk["ref"]})
    return rels
