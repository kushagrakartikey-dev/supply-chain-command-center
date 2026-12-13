# Tableau deliverable

| File | Use |
|---|---|
| `Supply_Chain_Command_Center.twbx` | **Open this first.** Packaged workbook: the .twb plus the star-schema CSVs under `Data/data/`. Opens self-contained in Tableau Desktop or Tableau Public. |
| `Supply_Chain_Command_Center.twb` | Same workbook, connected to `../data/*.csv` (relative paths) - edit against the live CSVs after a pipeline re-run. |
| `Supply_Chain_Command_Center.hyper` | Hyper extract with every star table in schema `Extract` (76,419 rows). Connect via *Connect > More... > Tableau Extract*, or use it with Tableau Prep / the Hyper API. |

## Dashboards

* **Executive War Room** - Health Score plan vs today, forecast accuracy, domain scores, headline KPI scorecard (RAG), top alerts, Kraljic matrix.
* **Operations Deep Dive** - forecast vs actual, Cpk by step, supplier failure risk, TCO uplift, compliance by department, DIO by family, last-mile cost, OTIF by channel, defect Pareto.

## Worksheets

| Sheet | Source | Shows |
|---|---|---|
| Health Score (Plan) | `fact_health` | Weighted cross-module Health Score once the plan is executed (0-100). |
| Health Score (Today) | `fact_health` | Same weights on today's as-is / current-practice values. |
| Health by Module | `fact_health` | Domain score after the plan (bar) coloured by today's score. |
| KPI Scorecard | `fact_kpi` | Headline KPI per module with RAG status from the registry targets. |
| Top Alerts | `fact_alerts` | Business-impact alerts ranked by expected annual INR impact. |
| Forecast vs Actual | `fact_demand` | 104 weeks of sales and the 12-week ensemble forecast (all SKUs). |
| Forecast Accuracy | `fact_demand` | Backtest WMAPE, ensemble vs planner (Oct-Dec 2025 incl. Diwali). |
| Kraljic Matrix | `fact_kraljic` | Supply risk (with live supplier-risk feed) x profit impact. |
| Defect Pareto | `fact_defect_pareto` | Cost-weighted defect Pareto (12 months). |
| Cpk by Step | `fact_process_capability` | Within-subgroup Cpk per step, coloured by gap to 1.33. |
| Supplier Failure Risk | `fact_supplier_risk` | XGBoost 60-180 day failure probability per supplier. |
| TCO Uplift by Category | `fact_supplier_tco` | Spend-weighted TCO above purchase price. |
| Compliance by Department | `fact_purchase_order` | Value-weighted policy compliance score, coloured by leakage. |
| DIO by Family | `fact_inventory_policy` | Days of inventory under the optimized policy vs today. |
| Last-mile Cost per Delivery | `fact_logistics_plan` | OR-Tools CVRPTW vs beat-planning baseline (representative day). |
| OTIF by Channel | `fact_customer_order` | Customer OTIF 2025 by channel. |

## Calculated fields

| Datasource | Field | Formula (first line) |
|---|---|---|
| `fact_health` | Health Score (Plan) | `SUM([score_plan]*[weight]) / SUM([weight])` |
| `fact_health` | Health Score (Today) | `SUM([score_today]*[weight]) / SUM([weight])` |
| `fact_health` | Health Uplift | `(SUM([score_plan]*[weight]) - SUM([score_today]*[weight])) / SUM([weight])` |
| `fact_demand` | Forecast WMAPE (SKU-week) | `SUM(IF [bt_flag]=1 AND [bt_censored]=0 THEN ABS([bt_actual]-[bt_ensemble]) END) ...` |
| `fact_demand` | Planner WMAPE (SKU-week) | `SUM(IF [bt_flag]=1 AND [bt_censored]=0 THEN ABS([bt_actual]-[bt_planner]) END) ...` |
| `fact_demand` | Units (actual or forecast) | `SUM(IF [is_forecast]=1 THEN [forecast] ELSE [sales] END)` |
| `fact_demand` | Series | `IF [is_forecast]=1 THEN "Forecast (ensemble)" ELSE "Actual sales" END` |
| `fact_customer_order` | OTIF % | `AVG([otif_flag])` |
| `fact_process_capability` | Avg Cpk | `AVG([cpk])` |
| `fact_process_capability` | Cpk Gap to 1.33 | `1.33 - AVG([cpk])` |
| `fact_inventory_policy` | DIO (optimized) | `SUM([avg_inv_opt_value]) / (SUM([cogs_week]) / 7)` |
| `fact_inventory_policy` | DIO (current) | `SUM([on_hand_value]) / (SUM([cogs_week]) / 7)` |
| `fact_inventory_policy` | Fill Rate (revenue-weighted) | `SUM([fill_rate_opt]*[revenue_week]) / SUM([revenue_week])` |
| `fact_inventory_policy` | Working Capital Release (INR Cr) | `(SUM([on_hand_value]) - SUM([avg_inv_opt_value])) / 10000000` |
| `fact_logistics_plan` | Last-mile Cost per Delivery | `SUM([total_cost]) / SUM([orders])` |
| `fact_purchase_order` | Policy Leakage (INR Cr) | `SUM([leakage_inr]) / 10000000` |
| `fact_purchase_order` | Compliance Score | `100 * (1 - SUM([po_value]*[severity]) / SUM([po_value]))` |
| `fact_supplier_tco` | TCO Uplift % | `SUM([tco]*[annual_spend_inr]) / SUM([price]*[annual_spend_inr]) - 1` |
| `fact_kpi` | RAG Status | `IF ISNULL([target]) THEN "Neutral" ...` |
| `fact_alerts` | Impact (INR Cr) | `SUM([impact_inr]) / 10000000` |

Each datasource is a single CSV, so every calculation is evaluated at the grain the Python engine used; the
formulas mirror the registry definitions (e.g. `Health Score (Plan)` = weighted mean of domain scores,
`Last-mile Cost per Delivery` = total cost / orders of the optimized plan).

## Opening the .twb against fresh data

1. Re-run the pipeline: `python run_demo.py --modules all --export-reports` (rewrites `bi/data`).
2. Open `Supply_Chain_Command_Center.twb`. If Tableau reports a missing file, point any one connection at `bi/data/`;
   Tableau re-resolves the others in the same folder.

## Limitations (honest)

* The XML is generated programmatically and validated for well-formedness, field references and file paths by
  `tests/test_bi.py`; it has not been opened in Tableau Desktop inside the build environment (no Tableau licence there).
  If a sheet needs a tweak, the datasources and calculated fields are the durable part.
* Sorting, number formats and colours are left to Tableau defaults so the generated XML stays minimal.

---
Built by **Kushagra Kartikey** - [GitHub](https://github.com/kushagrakartikey-dev) - [Portfolio](https://kushagrakartikey-dev.github.io/portfolio/) - [LinkedIn](https://www.linkedin.com/in/kushagrakartikey). All data is synthetic (Bharat Auto Components Ltd is fictitious).
