"""Power BI Project (PBIP): TMDL semantic model, PBIR-legacy report, DAX library and themes.

Generated from the star-schema manifest so the model can never drift from the CSVs:

* ``SupplyChainCommandCenter.SemanticModel/definition`` - TMDL: database, model, a ``DataFolder`` text
  parameter, one table per CSV (typed columns, Power Query partition reading ``DataFolder``), a
  ``_Measures`` table holding the DAX library, and single-direction many-to-one relationships
  (``dim_date`` marked as the date table);
* ``SupplyChainCommandCenter.Report`` - ``definition.pbir`` (byPath to the model) and ``report.json``
  with four pages of cards / bar / line / table visuals bound to the measures, plus the dark theme as
  a registered resource;
* ``measures.dax`` - the same measures as a DAX Studio ``DEFINE ... EVALUATE`` script that returns the
  headline values for reconciliation against ``outputs/command_center/kpi_registry.json``;
* ``themes/`` - dark and light report themes from the portfolio palette (src/shared/style.py).
"""

from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path
from typing import Any

from src.shared.style import DARK, MODULE_COLORS, PALETTE, RAG, SERIES_DARK, SERIES_LIGHT

NAME = "SupplyChainCommandCenter"
TMDL_TYPE = {"string": "string", "integer": "int64", "real": "double", "date": "dateTime"}
M_TYPE = {"string": "type text", "integer": "Int64.Type", "real": "type number", "date": "type date"}
DEFAULT_FOLDER = r"C:\supply-chain-command-center\bi\data"

# (folder, name, description, DAX expression, format string)
MEASURES: list[tuple[str, str, str, str, str]] = [
    # ---------------------------------------------------------------- Command Center
    (
        "Command Center",
        "Health Score (Plan)",
        "Weighted cross-module Health Score (0-100) once the recommended plan is executed.",
        "VAR _w = SUM ( fact_health[weight] )\nRETURN\n    DIVIDE ( SUMX ( fact_health, fact_health[score_plan] * fact_health[weight] ), _w )",
        "0.0",
    ),
    (
        "Command Center",
        "Health Score (Today)",
        "Same weights applied to today's as-is / current-practice domain scores.",
        "VAR _w = SUM ( fact_health[weight] )\nRETURN\n    DIVIDE ( SUMX ( fact_health, fact_health[score_today] * fact_health[weight] ), _w )",
        "0.0",
    ),
    (
        "Command Center",
        "Cross-Module Health Score",
        "Headline Health Score shown on the War Room gauge (plan executed).",
        "[Health Score (Plan)]",
        "0.0",
    ),
    ("Command Center", "Health Uplift", "Points gained if the plan is executed.", "[Health Score (Plan)] - [Health Score (Today)]", "+0.0;-0.0;0.0"),
    (
        "Command Center",
        "Health Band",
        "Healthy >= 75, Watch >= 55, otherwise At risk.",
        'VAR _s = [Health Score (Plan)]\nRETURN\n    SWITCH ( TRUE (), _s >= 75, "Healthy", _s >= 55, "Watch", "At risk" )',
        "",
    ),
    (
        "Command Center",
        "Health Color",
        "RAG hex colour for the Health Score (conditional formatting).",
        f'VAR _s = [Health Score (Plan)]\nRETURN\n    SWITCH ( TRUE (), _s >= 75, "#{RAG["green"]}", _s >= 55, "#{RAG["amber"]}", "#{RAG["red"]}" )',
        "",
    ),
    (
        "Command Center",
        "Domain Score (Plan)",
        "Domain score in the current module context (plan executed).",
        "AVERAGE ( fact_health[score_plan] )",
        "0.0",
    ),
    ("Command Center", "Domain Score (Today)", "Domain score in the current module context (today).", "AVERAGE ( fact_health[score_today] )", "0.0"),
    ("Command Center", "KPI Value", "Registry value of the KPI in context (single source of truth).", "SUM ( fact_kpi[value] )", "0.000"),
    ("Command Center", "KPI Target", "Registry target of the KPI in context.", "SUM ( fact_kpi[target] )", "0.000"),
    ("Command Center", "KPI Prior", "Prior-period or baseline value of the KPI in context.", "SUM ( fact_kpi[prior] )", "0.000"),
    ("Command Center", "KPI Delta", "Value minus prior.", "[KPI Value] - [KPI Prior]", "+0.000;-0.000;0.000"),
    ("Command Center", "KPI Status", "RAG status of the KPI in context.", 'SELECTEDVALUE ( fact_kpi[status], "mixed" )', ""),
    (
        "Command Center",
        "KPI Status Color",
        "Hex colour for the KPI status (conditional formatting).",
        f'SWITCH ( [KPI Status], "green", "#{RAG["green"]}", "amber", "#{RAG["amber"]}", "red", "#{RAG["red"]}", "#{PALETTE["slate"]}" )',
        "",
    ),
    (
        "Command Center",
        "Top-5 Alert Impact (INR Cr)",
        "Expected annual INR impact of the War Room top-5 alerts.",
        "DIVIDE ( CALCULATE ( SUM ( fact_alerts[impact_inr] ), fact_alerts[top5] = 1 ), 10000000 )",
        "0.00",
    ),
    (
        "Command Center",
        "Cross-Module Flow Value (INR Cr)",
        "INR value carried across module interfaces (Sankey).",
        "DIVIDE ( SUM ( fact_flows[value_inr] ), 10000000 )",
        "0.00",
    ),
    # ---------------------------------------------------------------- Sourcing
    ("Sourcing", "Annual Spend (INR)", "12-month addressable spend from PO lines.", "SUM ( fact_purchase_order[po_value] )", "#,0"),
    (
        "Sourcing",
        "Addressable Savings (INR)",
        "Sum of the four independently priced savings levers.",
        "SUM ( fact_savings_levers[saving_inr] )",
        "#,0",
    ),
    ("Sourcing", "Addressable Savings (INR Cr)", "Addressable savings in crore.", "DIVIDE ( [Addressable Savings (INR)], 10000000 )", "0.00"),
    (
        "Sourcing",
        "Addressable Savings %",
        "Addressable savings as a share of 12-month spend.",
        "DIVIDE ( [Addressable Savings (INR)], CALCULATE ( [Annual Spend (INR)], REMOVEFILTERS () ) )",
        "0.0%",
    ),
    # ---------------------------------------------------------------- Planning
    ("Planning", "Sales Units", "Weekly sales units (history).", "SUM ( fact_demand[sales] )", "#,0"),
    ("Planning", "Forecast Units", "Ensemble forecast units (12-week horizon).", "SUM ( fact_demand[forecast] )", "#,0"),
    ("Planning", "Consensus Units", "Consensus plan units (after overrides and capacity caps).", "SUM ( fact_demand[consensus] )", "#,0"),
    (
        "Planning",
        "Forecast WMAPE (SKU-week)",
        "Backtest WMAPE of the ensemble at SKU-week level; censored weeks excluded.",
        "VAR _bt = FILTER ( fact_demand, fact_demand[bt_flag] = 1 && fact_demand[bt_censored] = 0 )\nRETURN\n"
        "    DIVIDE ( SUMX ( _bt, ABS ( fact_demand[bt_actual] - fact_demand[bt_ensemble] ) ), SUMX ( _bt, fact_demand[bt_actual] ) )",
        "0.0%",
    ),
    (
        "Planning",
        "Planner WMAPE (SKU-week)",
        "Same window for the 8-week moving-average planner baseline.",
        "VAR _bt = FILTER ( fact_demand, fact_demand[bt_flag] = 1 && fact_demand[bt_censored] = 0 )\nRETURN\n"
        "    DIVIDE ( SUMX ( _bt, ABS ( fact_demand[bt_actual] - fact_demand[bt_planner] ) ), SUMX ( _bt, fact_demand[bt_actual] ) )",
        "0.0%",
    ),
    (
        "Planning",
        "Forecast WMAPE (Family-month)",
        "Ensemble WMAPE at the S&OP decision level (family x month).",
        "VAR _t =\n    ADDCOLUMNS (\n        SUMMARIZE (\n"
        "            FILTER ( fact_demand, fact_demand[bt_flag] = 1 && fact_demand[bt_censored] = 0 ),\n"
        "            dim_sku[family],\n            dim_date[month_start]\n        ),\n"
        '        "@a", CALCULATE ( SUM ( fact_demand[bt_actual] ), fact_demand[bt_flag] = 1, fact_demand[bt_censored] = 0 ),\n'
        '        "@f", CALCULATE ( SUM ( fact_demand[bt_ensemble] ), fact_demand[bt_flag] = 1, fact_demand[bt_censored] = 0 )\n    )\n'
        "RETURN\n    DIVIDE ( SUMX ( _t, ABS ( [@a] - [@f] ) ), SUMX ( _t, [@a] ) )",
        "0.0%",
    ),
    (
        "Planning",
        "Planner WMAPE (Family-month)",
        "Planner baseline at family x month.",
        "VAR _t =\n    ADDCOLUMNS (\n        SUMMARIZE (\n"
        "            FILTER ( fact_demand, fact_demand[bt_flag] = 1 && fact_demand[bt_censored] = 0 ),\n"
        "            dim_sku[family],\n            dim_date[month_start]\n        ),\n"
        '        "@a", CALCULATE ( SUM ( fact_demand[bt_actual] ), fact_demand[bt_flag] = 1, fact_demand[bt_censored] = 0 ),\n'
        '        "@f", CALCULATE ( SUM ( fact_demand[bt_planner] ), fact_demand[bt_flag] = 1, fact_demand[bt_censored] = 0 )\n    )\n'
        "RETURN\n    DIVIDE ( SUMX ( _t, ABS ( [@a] - [@f] ) ), SUMX ( _t, [@a] ) )",
        "0.0%",
    ),
    (
        "Planning",
        "Forecast MAPE",
        "Headline forecast error (WMAPE, family-month) as reported in the War Room.",
        "[Forecast WMAPE (Family-month)]",
        "0.0%",
    ),
    (
        "Planning",
        "Forecast Bias",
        "Signed backtest bias: (forecast - actual) / actual.",
        "VAR _bt = FILTER ( fact_demand, fact_demand[bt_flag] = 1 && fact_demand[bt_censored] = 0 )\nRETURN\n"
        "    DIVIDE ( SUMX ( _bt, fact_demand[bt_ensemble] - fact_demand[bt_actual] ), SUMX ( _bt, fact_demand[bt_actual] ) )",
        "+0.0%;-0.0%;0.0%",
    ),
    ("Planning", "OTIF %", "Customer orders delivered on time and in full.", "AVERAGE ( fact_customer_order[otif_flag] )", "0.0%"),
    # ---------------------------------------------------------------- Process
    ("Process", "Avg Cpk", "Mean within-subgroup Cpk across the 12 steps (last 90 days).", "AVERAGE ( fact_process_capability[cpk] )", "0.00"),
    (
        "Process",
        "Projected Cpk",
        "Mean Cpk after centring and removing the identified assignable causes (projection).",
        "AVERAGE ( fact_process_capability[cpk_after] )",
        "0.00",
    ),
    ("Process", "Cpk Gap to 1.33", "Distance to the six-sigma-capable threshold.", "1.33 - [Avg Cpk]", "0.00"),
    (
        "Process",
        "Steps Below 1.33",
        "Count of steps with Cpk below 1.33.",
        "COUNTROWS ( FILTER ( fact_process_capability, fact_process_capability[cpk] < 1.33 ) ) + 0",
        "0",
    ),
    ("Process", "Rolled Throughput Yield", "Product of step yields.", "PRODUCTX ( fact_process_capability, fact_process_capability[yield] )", "0.0%"),
    ("Process", "SPC Violations", "Monitored subgroups with at least one Western Electric rule hit.", "SUM ( fact_spc[violation_flag] )", "0"),
    # ---------------------------------------------------------------- Procurement
    (
        "Procurement",
        "Policy Compliance Score",
        "Value- and severity-weighted share of 12-month spend without a policy breach (0-100).",
        "100 * ( 1 - DIVIDE ( SUMX ( fact_purchase_order, fact_purchase_order[po_value] * fact_purchase_order[severity] ),\n"
        "    SUM ( fact_purchase_order[po_value] ) ) )",
        "0.0",
    ),
    (
        "Procurement",
        "Policy Leakage (INR)",
        "Priced leakage: off-contract premium, quotes, splits, non-preferred, late-payment interest.",
        "SUM ( fact_purchase_order[leakage_inr] )",
        "#,0",
    ),
    ("Procurement", "Policy Leakage (INR Cr)", "Policy leakage in crore.", "DIVIDE ( [Policy Leakage (INR)], 10000000 )", "0.00"),
    (
        "Procurement",
        "Off-contract Share",
        "Share of spend bought off contract or above contract price.",
        "DIVIDE ( CALCULATE ( SUM ( fact_purchase_order[po_value] ), fact_purchase_order[off_contract_flag] = 1 ),\n"
        "    SUM ( fact_purchase_order[po_value] ) )",
        "0.0%",
    ),
    (
        "Procurement",
        "TCO Uplift %",
        "Spend-weighted total cost of ownership above purchase price.",
        "DIVIDE ( SUMX ( fact_supplier_tco, fact_supplier_tco[tco] * fact_supplier_tco[annual_spend_inr] ),\n"
        "    SUMX ( fact_supplier_tco, fact_supplier_tco[price] * fact_supplier_tco[annual_spend_inr] ) ) - 1",
        "0.0%",
    ),
    (
        "Procurement",
        "High-Risk Supplier Count",
        "Suppliers in the High failure-risk band.",
        'CALCULATE ( COUNTROWS ( fact_supplier_risk ), fact_supplier_risk[band] = "High" ) + 0',
        "0",
    ),
    (
        "Procurement",
        "High-Risk Spend %",
        "Share of 12-month spend with High-risk suppliers.",
        'DIVIDE ( CALCULATE ( SUM ( fact_supplier_tco[annual_spend_inr] ), fact_supplier_tco[risk_band] = "High" ),\n'
        "    SUM ( fact_supplier_tco[annual_spend_inr] ) )",
        "0.0%",
    ),
    ("Procurement", "Avg Failure Probability", "Mean 60-180 day failure probability.", "AVERAGE ( fact_supplier_risk[p_fail] )", "0.0%"),
    # ---------------------------------------------------------------- Inventory
    (
        "Inventory",
        "Fill Rate",
        "Revenue-weighted expected fill rate under the optimized (s, Q) policy.",
        "DIVIDE ( SUMX ( fact_inventory_policy, fact_inventory_policy[fill_rate_opt] * fact_inventory_policy[revenue_week] ),\n"
        "    SUM ( fact_inventory_policy[revenue_week] ) )",
        "0.0%",
    ),
    (
        "Inventory",
        "Fill Rate (Current Practice)",
        "Same weighting under today's monthly 8-week-cover practice.",
        "DIVIDE ( SUMX ( fact_inventory_policy, fact_inventory_policy[fill_rate_base] * fact_inventory_policy[revenue_week] ),\n"
        "    SUM ( fact_inventory_policy[revenue_week] ) )",
        "0.0%",
    ),
    (
        "Inventory",
        "DIO (Current)",
        "Days inventory outstanding on today's stock.",
        "DIVIDE ( SUM ( fact_inventory_policy[on_hand_value] ), DIVIDE ( SUM ( fact_inventory_policy[cogs_week] ), 7 ) )",
        "0.0",
    ),
    (
        "Inventory",
        "DIO (Optimized)",
        "Days inventory outstanding under the optimized policy (SS + Q/2 + forward stock).",
        "DIVIDE ( SUM ( fact_inventory_policy[avg_inv_opt_value] ), DIVIDE ( SUM ( fact_inventory_policy[cogs_week] ), 7 ) )",
        "0.0",
    ),
    ("Inventory", "DIO Reduction (Days)", "Days of inventory released.", "[DIO (Current)] - [DIO (Optimized)]", "0.0"),
    (
        "Inventory",
        "Working Capital Release (INR)",
        "Inventory today minus optimized average inventory.",
        "SUM ( fact_inventory_policy[on_hand_value] ) - SUM ( fact_inventory_policy[avg_inv_opt_value] )",
        "#,0",
    ),
    (
        "Inventory",
        "Working Capital Release (INR Cr)",
        "Working capital release in crore.",
        "DIVIDE ( [Working Capital Release (INR)], 10000000 )",
        "0.00",
    ),
    (
        "Inventory",
        "E&O Value (INR)",
        "Excess & obsolete stock (beyond 90 days forward demand and the policy maximum).",
        "SUM ( fact_inventory_policy[excess_value] )",
        "#,0",
    ),
    (
        "Inventory",
        "Safety Stock Value (Optimized)",
        "Safety stock at cost under the optimized policy.",
        "SUM ( fact_inventory_policy[ss_value] )",
        "#,0",
    ),
    ("Inventory", "Safety Stock Value (Current)", "Planner's 4-week buffer at cost.", "SUM ( fact_inventory_policy[ss_base_value] )", "#,0"),
    # ---------------------------------------------------------------- Logistics
    (
        "Logistics",
        "Last-Mile Cost per Delivery",
        "OR-Tools CVRPTW plan: total cost / orders (representative day).",
        'DIVIDE ( CALCULATE ( SUM ( fact_logistics_plan[total_cost] ), fact_logistics_plan[plan] = "optimized" ),\n'
        '    CALCULATE ( SUM ( fact_logistics_plan[orders] ), fact_logistics_plan[plan] = "optimized" ) )',
        "#,0.00",
    ),
    (
        "Logistics",
        "Last-Mile Cost per Delivery (Baseline)",
        "Beat-planning baseline: total cost / orders.",
        'DIVIDE ( CALCULATE ( SUM ( fact_logistics_plan[total_cost] ), fact_logistics_plan[plan] = "baseline" ),\n'
        '    CALCULATE ( SUM ( fact_logistics_plan[orders] ), fact_logistics_plan[plan] = "baseline" ) )',
        "#,0.00",
    ),
    (
        "Logistics",
        "Last-Mile Saving %",
        "Cost reduction of the optimized plan versus baseline.",
        "1 - DIVIDE ( [Last-Mile Cost per Delivery], [Last-Mile Cost per Delivery (Baseline)] )",
        "0.0%",
    ),
    (
        "Logistics",
        "Vehicles Used",
        "Vehicles dispatched in the optimized plan.",
        'CALCULATE ( COUNTROWS ( fact_routes ), fact_routes[plan] = "optimized" ) + 0',
        "0",
    ),
    (
        "Logistics",
        "Vehicles Used (Baseline)",
        "Vehicles dispatched by beat planning.",
        'CALCULATE ( COUNTROWS ( fact_routes ), fact_routes[plan] = "baseline" ) + 0',
        "0",
    ),
    (
        "Logistics",
        "On-time Delivery %",
        "Deliveries inside their time window (optimized plan, time-dependent traffic).",
        'CALCULATE ( AVERAGE ( fact_logistics_plan[on_time_all] ), fact_logistics_plan[plan] = "optimized" )',
        "0.0%",
    ),
]
# measure -> registry KPI it must reproduce (validated in tests/test_bi.py via the pandas equivalent)
REGISTRY_MAP = {
    "Health Score (Plan)": "health.plan",
    "Health Score (Today)": "health.today",
    "Addressable Savings %": "sourcing.addressable_savings_pct",
    "Forecast WMAPE (Family-month)": "planning.forecast_wmape_family",
    "Forecast WMAPE (SKU-week)": "planning.forecast_wmape_sku",
    "Forecast Bias": "planning.forecast_bias",
    "OTIF %": "planning.otif_12m",
    "Avg Cpk": "process.avg_cpk",
    "Projected Cpk": "process.cpk_projected",
    "Rolled Throughput Yield": "process.rty",
    "Policy Compliance Score": "procurement.compliance_score",
    "Policy Leakage (INR Cr)": "procurement.policy_leakage_cr",
    "TCO Uplift %": "procurement.tco_uplift",
    "High-Risk Spend %": "procurement.high_risk_spend_share",
    "High-Risk Supplier Count": "procurement.high_risk_suppliers",
    "Fill Rate": "inventory.fill_rate",
    "DIO (Current)": "inventory.dio_current",
    "DIO (Optimized)": "inventory.dio_optimized",
    "Working Capital Release (INR Cr)": "inventory.wc_release_cr",
    "Last-Mile Cost per Delivery": "logistics.cost_per_delivery",
    "Vehicles Used": "logistics.vehicles_used",
    "On-time Delivery %": "logistics.on_time",
}
PAGES: list[dict[str, Any]] = [
    {
        "name": "Executive War Room",
        "cards": [
            "Cross-Module Health Score",
            "Health Score (Today)",
            "Addressable Savings %",
            "Forecast MAPE",
            "Avg Cpk",
            "Policy Compliance Score",
            "Fill Rate",
            "Last-Mile Cost per Delivery",
        ],
        "bar": {
            "category": ("dim_module", "module_label"),
            "measures": ["Domain Score (Plan)", "Domain Score (Today)"],
            "title": "Domain scores: today vs plan",
        },
        "table": {
            "columns": [("fact_alerts", "rank"), ("fact_alerts", "title"), ("fact_alerts", "severity")],
            "measures": ["Top-5 Alert Impact (INR Cr)"],
            "title": "Top business-impact alerts",
        },
    },
    {
        "name": "Planning & Inventory",
        "cards": [
            "Forecast WMAPE (SKU-week)",
            "Planner WMAPE (SKU-week)",
            "OTIF %",
            "DIO (Current)",
            "DIO (Optimized)",
            "Working Capital Release (INR Cr)",
            "Fill Rate (Current Practice)",
            "Fill Rate",
        ],
        "line": {"category": ("dim_date", "week_start"), "measures": ["Sales Units", "Forecast Units"], "title": "Sales and 12-week forecast"},
        "bar": {"category": ("dim_sku", "family"), "measures": ["DIO (Current)", "DIO (Optimized)"], "title": "DIO by family"},
    },
    {
        "name": "Procurement & Sourcing",
        "cards": [
            "Policy Compliance Score",
            "Policy Leakage (INR Cr)",
            "Off-contract Share",
            "TCO Uplift %",
            "High-Risk Supplier Count",
            "High-Risk Spend %",
            "Addressable Savings (INR Cr)",
            "Avg Failure Probability",
        ],
        "bar": {"category": ("dim_category", "category"), "measures": ["TCO Uplift %"], "title": "TCO above price by category"},
        "table": {
            "columns": [("dim_supplier", "supplier_name"), ("fact_supplier_risk", "band"), ("fact_supplier_risk", "action")],
            "measures": ["Avg Failure Probability"],
            "title": "Supplier failure risk (XGBoost + SHAP)",
        },
    },
    {
        "name": "Process & Logistics",
        "cards": [
            "Avg Cpk",
            "Projected Cpk",
            "Steps Below 1.33",
            "Rolled Throughput Yield",
            "Last-Mile Cost per Delivery",
            "Last-Mile Cost per Delivery (Baseline)",
            "Vehicles Used",
            "On-time Delivery %",
        ],
        "bar": {
            "category": ("fact_process_capability", "step_name"),
            "measures": ["Avg Cpk", "Projected Cpk"],
            "title": "Cpk by step: now vs projected",
        },
    },
]


def _guid(*parts: str) -> str:
    return str(uuid.UUID(hashlib.md5("|".join(parts).encode()).hexdigest()))


def _q(name: str) -> str:
    """TMDL / DAX object name quoting."""
    return name if name.replace("_", "").isalnum() and not name[0].isdigit() else "'" + name.replace("'", "''") + "'"


# ------------------------------------------------------------------------------------- semantic model
def table_tmdl(name: str, meta: dict[str, Any], fk_cols: set[str]) -> str:
    cols = meta["columns"]
    lines = [f"/// {meta['description']}" if meta.get("description") else None, f"table {name}", f"\tlineageTag: {_guid('t', name)}"]
    lines = [x for x in lines if x is not None]
    if name == "dim_date":
        lines.append("\tdataCategory: Time")
    lines.append("")
    for c in cols:
        cn, ty = c["name"], c["type"]
        lines.append(f"\tcolumn {_q(cn)}")
        lines.append(f"\t\tdataType: {TMDL_TYPE[ty]}")
        if name == "dim_date" and cn == "date":
            lines.append("\t\tisKey")
        if ty == "date":
            lines.append("\t\tformatString: yyyy-mm-dd")
        if cn in fk_cols:
            lines.append("\t\tisHidden")
        lines.append(f"\t\tlineageTag: {_guid('c', name, cn)}")
        lines.append(f"\t\tsummarizeBy: {'sum' if ty == 'real' and not cn.endswith(('_id', 'rate', 'share', 'pct')) else 'none'}")
        lines.append(f"\t\tsourceColumn: {cn}")
        lines.append("")
        lines.append("\t\tannotation SummarizationSetBy = Automatic")
        lines.append("")
    types = ", ".join(f'{{"{c["name"]}", {M_TYPE[c["type"]]}}}' for c in cols)
    m = [
        "let",
        f'    Source = Csv.Document(File.Contents(Text.TrimEnd(DataFolder, {{"\\", "/"}}) & "\\{meta["file"]}"), '
        f'[Delimiter = ",", Columns = {len(cols)}, Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),',
        "    Promoted = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),",
        f'    Typed = Table.TransformColumnTypes(Promoted, {{{types}}}, "en-US")',
        "in",
        "    Typed",
    ]
    lines.append(f"\tpartition {_q(name)} = m")
    lines.append("\t\tmode: import")
    lines.append("\t\tsource =")
    lines += ["\t\t\t\t" + x for x in m]
    lines.append("")
    lines.append("\tannotation PBI_ResultType = Table")
    lines.append("")
    return "\n".join(lines)


def measures_tmdl() -> str:
    lines = [
        "/// DAX measure library for the Supply Chain Command Center (see measures.dax for the DAX Studio script).",
        "table _Measures",
        f"\tlineageTag: {_guid('t', '_Measures')}",
        "",
    ]
    for folder, name, desc, expr, fmt in MEASURES:
        lines.append(f"\t/// {desc}")
        lines.append(f"\tmeasure {_q(name)} =")
        lines += ["\t\t\t" + x for x in expr.split("\n")]
        if fmt:
            lines.append(f"\t\tformatString: {fmt}")
        lines.append(f"\t\tdisplayFolder: {folder}")
        lines.append(f"\t\tlineageTag: {_guid('m', name)}")
        lines.append("")
    lines += [
        "\tcolumn Measures",
        "\t\tdataType: string",
        "\t\tisHidden",
        f"\t\tlineageTag: {_guid('c', '_Measures', 'Measures')}",
        "\t\tsummarizeBy: none",
        "\t\tsourceColumn: Measures",
        "",
        "\t\tannotation SummarizationSetBy = Automatic",
        "",
        "\tpartition _Measures = m",
        "\t\tmode: import",
        "\t\tsource =",
        "\t\t\t\tlet",
        "\t\t\t\t    Source = #table(type table [Measures = text], {})",
        "\t\t\t\tin",
        "\t\t\t\t    Source",
        "",
        "\tannotation PBI_ResultType = Table",
        "",
    ]
    return "\n".join(lines)


def relationships_tmdl(rels: list[dict[str, str]]) -> str:
    out, seen = [], set()
    for r in rels:
        pair = (r["from_table"], r["to_table"])
        out.append(f"relationship {_guid('r', r['from_table'], r['from_column'], r['to_table'])}")
        if pair in seen:  # a second path between the same two tables must be inactive
            out.append("\tisActive: false")
        seen.add(pair)
        out.append(f"\tfromColumn: {r['from_table']}.{_q(r['from_column'])}")
        out.append(f"\ttoColumn: {r['to_table']}.{_q(r['to_column'])}")
        out.append("")
    return "\n".join(out)


def write_semantic_model(manifest: dict[str, Any], rels: list[dict[str, str]], root: Path) -> Path:
    sm = root / f"{NAME}.SemanticModel"
    d = sm / "definition"
    (d / "tables").mkdir(parents=True, exist_ok=True)
    (sm / "definition.pbism").write_text(json.dumps({"version": "4.0", "settings": {}}, indent=2), encoding="utf-8")
    (d / "database.tmdl").write_text("database\n\tcompatibilityLevel: 1567\n\n", encoding="utf-8")
    order = list(manifest["tables"]) + ["_Measures"]
    model = [
        "model Model",
        "\tculture: en-US",
        "\tdefaultPowerBIDataSourceVersion: powerBI_V3",
        "\tsourceQueryCulture: en-US",
        "\tdataAccessOptions",
        "\t\tlegacyRedirects",
        "\t\treturnErrorValuesAsNull",
        "",
        "annotation PBI_QueryOrder = " + json.dumps(["DataFolder", *order]),
        "",
        "annotation __PBI_TimeIntelligenceEnabled = 0",
        "",
    ]
    model += [f"ref table {_q(t)}" for t in order] + [""]
    (d / "model.tmdl").write_text("\n".join(model), encoding="utf-8")
    expr = [
        f'expression DataFolder = "{DEFAULT_FOLDER}" meta [IsParameterQuery=true, Type="Text", IsParameterQueryRequired=true]',
        f"\tlineageTag: {_guid('e', 'DataFolder')}",
        "",
        "\tannotation PBI_ResultType = Text",
        "",
    ]
    (d / "expressions.tmdl").write_text("\n".join(expr), encoding="utf-8")
    fk_by_table: dict[str, set[str]] = {}
    for r in rels:
        fk_by_table.setdefault(r["from_table"], set()).add(r["from_column"])
    for t, meta in manifest["tables"].items():
        (d / "tables" / f"{t}.tmdl").write_text(table_tmdl(t, meta, fk_by_table.get(t, set())), encoding="utf-8")
    (d / "tables" / "_Measures.tmdl").write_text(measures_tmdl(), encoding="utf-8")
    (d / "relationships.tmdl").write_text(relationships_tmdl(rels), encoding="utf-8")
    return sm


# ------------------------------------------------------------------------------------- report
def _select_measure(name: str) -> dict[str, Any]:
    return {"Measure": {"Expression": {"SourceRef": {"Source": "m"}}, "Property": name}, "Name": f"_Measures.{name}", "NativeReferenceName": name}


def _select_column(alias: str, table: str, col: str) -> dict[str, Any]:
    return {"Column": {"Expression": {"SourceRef": {"Source": alias}}, "Property": col}, "Name": f"{table}.{col}", "NativeReferenceName": col}


def _title(text: str) -> dict[str, Any]:
    return {
        "title": [
            {
                "properties": {
                    "show": {"expr": {"Literal": {"Value": "true"}}},
                    "text": {"expr": {"Literal": {"Value": "'" + text.replace("'", "''") + "'"}}},
                }
            }
        ]
    }


def _visual(kind: str, pos: tuple[int, int, int, int], columns: list[tuple[str, str]], measures: list[str], title: str, z: int) -> dict[str, Any]:
    x, y, w, h = pos
    aliases = {t: f"t{i}" for i, t in enumerate(dict.fromkeys(t for t, _ in columns))}
    frm = [{"Name": "m", "Entity": "_Measures", "Type": 0}] + [{"Name": a, "Entity": t, "Type": 0} for t, a in aliases.items()]
    select = [_select_column(aliases[t], t, c) for t, c in columns] + [_select_measure(m) for m in measures]
    if kind == "card":
        proj = {"Values": [{"queryRef": f"_Measures.{measures[0]}"}]}
    elif kind == "tableEx":
        proj = {"Values": [{"queryRef": s["Name"]} for s in select]}
    else:
        proj = {
            "Category": [{"queryRef": f"{columns[0][0]}.{columns[0][1]}", "active": True}],
            "Y": [{"queryRef": f"_Measures.{m}"} for m in measures],
        }
    name = _guid("v", title, kind, str(pos)).replace("-", "")[:20]
    config = {
        "name": name,
        "layouts": [{"id": 0, "position": {"x": x, "y": y, "z": z, "width": w, "height": h}}],
        "singleVisual": {
            "visualType": kind,
            "projections": proj,
            "prototypeQuery": {"Version": 2, "From": frm, "Select": select},
            "drillFilterOtherVisuals": True,
            "vcObjects": _title(title),
        },
    }
    return {"x": x, "y": y, "z": z, "width": w, "height": h, "config": json.dumps(config), "filters": "[]", "tabOrder": z}


def report_json(theme_file: str) -> dict[str, Any]:
    sections = []
    for i, page in enumerate(PAGES):
        vis, z = [], 0
        for j, m in enumerate(page["cards"]):
            vis.append(_visual("card", (16 + (j % 4) * 312, 16 + (j // 4) * 116, 300, 104), [], [m], m, z))
            z += 1
        lower = [k for k in ("line", "bar", "table") if k in page]
        width = (1248 - 12 * (len(lower) - 1)) // max(len(lower), 1)
        for j, k in enumerate(lower):
            spec = page[k]
            kind = {"line": "lineChart", "bar": "clusteredBarChart", "table": "tableEx"}[k]
            cols = [spec["category"]] if "category" in spec else spec["columns"]
            vis.append(_visual(kind, (16 + j * (width + 12), 256, width, 448), cols, spec["measures"], spec["title"], z))
            z += 1
        sections.append(
            {
                "name": "ReportSection" + _guid("p", page["name"]).replace("-", "")[:20],
                "displayName": page["name"],
                "displayOption": 1,
                "filters": "[]",
                "ordinal": i,
                "width": 1280,
                "height": 720,
                "config": "{}",
                "visualContainers": vis,
            }
        )
    config = {
        "version": "5.43",
        "themeCollection": {"customTheme": {"name": theme_file, "version": "5.55", "type": 1}},
        "activeSectionIndex": 0,
        "defaultDrillFilterOtherVisuals": True,
        "settings": {"useStylableVisualContainerHeader": True, "exportDataMode": 1, "useNewFilterPaneExperience": True},
    }
    return {
        "config": json.dumps(config),
        "layoutOptimization": 0,
        "resourcePackages": [
            {
                "resourcePackage": {
                    "name": "RegisteredResources",
                    "type": 1,
                    "disabled": False,
                    "items": [{"type": 202, "path": theme_file, "name": theme_file}],
                }
            }
        ],
        "sections": sections,
    }


def _data_colors(series: list[str], dark: bool) -> list[str]:
    """Validated series first, then module and accent colours, de-duplicated, 10 in total."""
    extra = list(MODULE_COLORS.values()) + (
        [DARK[k] for k in ("teal", "marigold", "sky", "violet", "signal", "slate")]
        if dark
        else [PALETTE[k] for k in ("teal", "marigold", "sky", "violet", "signal", "slate")]
    )
    out: list[str] = []
    for c in [*series, *extra]:
        c = c.upper()
        if c not in out and c not in ("E6ECF5", "1F2A44"):
            out.append(c)
    return ["#" + c for c in out[:10]]


def theme(dark: bool) -> dict[str, Any]:
    h = lambda v: "#" + v  # noqa: E731
    if dark:
        bg, fg, panel, grid, muted, series = DARK["canvas"], DARK["text"], DARK["surface"], DARK["grid"], DARK["muted"], SERIES_DARK
        good, neutral, bad = DARK["leaf"], DARK["marigold"], DARK["signal"]
    else:
        bg, fg, panel, grid, muted, series = "F3F5F8", PALETTE["ink"], PALETTE["paper"], PALETTE["rule"], PALETTE["slate"], SERIES_LIGHT
        good, neutral, bad = PALETTE["leaf"], PALETTE["marigold"], PALETTE["signal"]
    text = lambda size, bold=False: {"fontFace": "Segoe UI Semibold" if bold else "Segoe UI", "fontSize": size, "color": h(fg)}  # noqa: E731
    return {
        "name": f"Supply Chain Command Center {'Dark' if dark else 'Light'}",
        "dataColors": _data_colors(series, dark),
        "background": h(bg),
        "foreground": h(fg),
        "tableAccent": h(series[0]),
        "good": h(good),
        "neutral": h(neutral),
        "bad": h(bad),
        "maximum": h(good),
        "center": h(neutral),
        "minimum": h(bad),
        "hyperlink": h(series[2]),
        "textClasses": {"callout": text(28, True), "title": text(12, True), "header": text(11, True), "label": {**text(10), "color": h(muted)}},
        "visualStyles": {
            "*": {
                "*": {
                    "background": [{"color": {"solid": {"color": h(panel)}}, "transparency": 0}],
                    "border": [{"show": True, "color": {"solid": {"color": h(grid)}}, "radius": 10}],
                    "title": [{"fontColor": {"solid": {"color": h(fg)}}, "fontSize": 11}],
                    "categoryAxis": [{"labelColor": {"solid": {"color": h(muted)}}, "gridlineColor": {"solid": {"color": h(grid)}}}],
                    "valueAxis": [{"labelColor": {"solid": {"color": h(muted)}}, "gridlineColor": {"solid": {"color": h(grid)}}}],
                }
            },
            "page": {
                "*": {"background": [{"color": {"solid": {"color": h(bg)}}, "transparency": 0}], "outspace": [{"color": {"solid": {"color": h(bg)}}}]}
            },
            "card": {
                "*": {
                    "labels": [{"color": {"solid": {"color": h(fg)}}, "fontSize": 26}],
                    "categoryLabels": [{"color": {"solid": {"color": h(muted)}}, "fontSize": 10}],
                }
            },
        },
    }


def write_report(root: Path) -> Path:
    rp = root / f"{NAME}.Report"
    res = rp / "StaticResources" / "RegisteredResources"
    res.mkdir(parents=True, exist_ok=True)
    theme_file = "SCC_Dark.json"
    (res / theme_file).write_text(json.dumps(theme(True), indent=2), encoding="utf-8")
    pbir = {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definitionProperties/1.0.0/schema.json",
        "version": "4.0",
        "datasetReference": {"byPath": {"path": f"../{NAME}.SemanticModel"}},
    }
    (rp / "definition.pbir").write_text(json.dumps(pbir, indent=2), encoding="utf-8")
    (rp / "report.json").write_text(json.dumps(report_json(theme_file), indent=2), encoding="utf-8")
    return rp


# ------------------------------------------------------------------------------------- DAX script
def measures_dax() -> str:
    out = [
        "// Supply Chain Command Center - DAX measure library",
        "// Author: Kushagra Kartikey | https://github.com/kushagrakartikey-dev | All data synthetic (Bharat Auto Components Ltd).",
        "// Paste into DAX Studio connected to the opened PBIP model. EVALUATE returns the headline values; each must equal",
        "// the KPI registry (outputs/command_center/kpi_registry.json) - mapping in the comment beside each measure.",
        "",
        "DEFINE",
    ]
    folder = None
    for f, name, desc, expr, _fmt in MEASURES:
        if f != folder:
            out += ["", f"    // ===================== {f} ====================="]
            folder = f
        reg = f"  [registry: {REGISTRY_MAP[name]}]" if name in REGISTRY_MAP else ""
        out.append(f"    // {desc}{reg}")
        out.append(f"    MEASURE _Measures[{name}] =")
        out += ["        " + x for x in expr.split("\n")]
    out += ["", "EVALUATE", "ROW ("]
    rows = [f'    "{n}", [{n}]' for n in REGISTRY_MAP]
    out.append(",\n".join(rows))
    out.append(")")
    return "\n".join(out) + "\n"


def export(manifest: dict[str, Any], rels: list[dict[str, str]], out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{NAME}.pbip").write_text(
        json.dumps(
            {
                "$schema": "https://developer.microsoft.com/json-schemas/fabric/pbip/pbipProperties/1.0.0/schema.json",
                "version": "1.0",
                "artifacts": [{"report": {"path": f"{NAME}.Report"}}],
                "settings": {"enableAutoRecovery": True},
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    sm = write_semantic_model(manifest, rels, out_dir)
    rp = write_report(out_dir)
    themes = out_dir / "themes"
    themes.mkdir(exist_ok=True)
    (themes / "SCC_Dark.json").write_text(json.dumps(theme(True), indent=2), encoding="utf-8")
    (themes / "SCC_Light.json").write_text(json.dumps(theme(False), indent=2), encoding="utf-8")
    (out_dir / "measures.dax").write_text(measures_dax(), encoding="utf-8")
    (out_dir / ".gitignore").write_text("**/.pbi/localSettings.json\n**/.pbi/cache.abf\n", encoding="utf-8")
    return {
        "pbip": out_dir / f"{NAME}.pbip",
        "semantic_model": sm,
        "report": rp,
        "measures": len(MEASURES),
        "tables": len(manifest["tables"]) + 1,
        "relationships": len(rels),
        "pages": len(PAGES),
    }
