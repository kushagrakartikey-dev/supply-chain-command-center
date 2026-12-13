# BI package - Supply Chain Command Center

One star schema, two tools. Every CSV in `data/` is cut from the same pipeline run that writes
`outputs/command_center/kpi_registry.json`, so a DAX measure or Tableau calculated field that re-aggregates a fact
table lands on the registry value. `tests/test_bi.py` recomputes these aggregates from the CSVs with pandas and
asserts equality with the registry (relative tolerance 1e-9).

| Folder | What |
|---|---|
| `data/` | 25 star-schema tables (76,419 rows) + `_manifest.json` (columns, types, keys) |
| `tableau/` | `.hyper` extract, `.twb` (relative CSV connections), `.twbx` (self-contained) - see `tableau/README.md` |
| `powerbi/` | `.pbip` project: TMDL semantic model (26 tables, 60 measures, 24 relationships), 4-page report, `measures.dax`, themes - see `powerbi/POWERBI_SETUP.md` |

## Tables

| Table | Rows | Grain / content |
|---|---:|---|
| `dim_date` | 1,096 | Daily calendar 2024-2026 with ISO week, fiscal year (Apr-Mar) and festival weeks. |
| `dim_sku` | 500 | 500 aftermarket SKUs with ABC-XYZ-FSN segments and supplier routing. |
| `dim_supplier` | 116 | 116 suppliers with latest grade and risk band. |
| `dim_category` | 16 | 16 procurement categories with Kraljic quadrant and strategy. |
| `dim_location` | 19 | Plant, DC, MFC, hub and the 15 candidate MFC sites. |
| `dim_module` | 7 | The six portfolio outputs plus the Command Center. |
| `fact_demand` | 58,000 | Weekly sales (104 wks), 12-week ensemble forecast with 80/95% intervals, consensus plan, and the 12-week backtest (actual, planner baseline, ensemble). |
| `fact_customer_order` | 6,200 | Customer orders 2025 with on-time / in-full flags (OTIF). |
| `fact_purchase_order` | 6,514 | 12-month PO lines with the six policy-rule flags, priced leakage and receipt OTIF. |
| `fact_supplier_scorecard` | 856 | Quarterly scorecards (Quality 30, Delivery 25, Cost 25, Service 10, ESG 10). |
| `fact_supplier_risk` | 116 | 60-180 day failure probability (XGBoost), band, block flag and top SHAP drivers. |
| `fact_supplier_tco` | 116 | Seven-component TCO per INR of benchmark price with 12-month spend. |
| `fact_inventory_policy` | 500 | Per-SKU policy: demand, lead time, SS, ROP, order qty, fill rates, inventory values, excess. |
| `fact_process_capability` | 12 | Cp/Cpk/Pp/Ppk, yield, DPMO and projected Cpk for the 12 sub-assembly steps (last 90 days). |
| `fact_spc` | 2,160 | Monitored X-bar subgroups (60 days) with control limits and Western Electric rule hits. |
| `fact_defect_pareto` | 8 | Cost-weighted defect Pareto, 12 months. |
| `fact_routes` | 23 | Route summaries for the representative day: OR-Tools CVRPTW vs beat-planning baseline. |
| `fact_logistics_plan` | 2 | Plan-level last-mile totals (orders, vehicles, km, cost, on-time). |
| `fact_kraljic` | 16 | Kraljic axes per category (static desk score vs live supplier-risk feed). |
| `fact_savings_levers` | 4 | Four independently priced addressable-savings levers. |
| `fact_kpi` | 107 | The full KPI registry (single source of truth) with targets, priors and RAG status. |
| `fact_health` | 6 | Domain health scores today vs plan executed, with Health Score weights. |
| `fact_alerts` | 8 | Business-impact alerts (expected annual INR) with the War Room top 5 flagged. |
| `fact_flows` | 10 | Cross-module interfaces with the INR value each carries (Sankey source). |
| `fact_scenarios` | 7 | What-if presets from the scenario engine. |

Pure star: facts join to dimensions only; `dim_date` is a daily calendar 2024-2026 (marked as the date table in Power BI).

## Measures that must equal the KPI registry

| Power BI measure / Tableau calc | Registry KPI |
|---|---|
| `Health Score (Plan)` | `health.plan` |
| `Health Score (Today)` | `health.today` |
| `Addressable Savings %` | `sourcing.addressable_savings_pct` |
| `Forecast WMAPE (Family-month)` | `planning.forecast_wmape_family` |
| `Forecast WMAPE (SKU-week)` | `planning.forecast_wmape_sku` |
| `Forecast Bias` | `planning.forecast_bias` |
| `OTIF %` | `planning.otif_12m` |
| `Avg Cpk` | `process.avg_cpk` |
| `Projected Cpk` | `process.cpk_projected` |
| `Rolled Throughput Yield` | `process.rty` |
| `Policy Compliance Score` | `procurement.compliance_score` |
| `Policy Leakage (INR Cr)` | `procurement.policy_leakage_cr` |
| `TCO Uplift %` | `procurement.tco_uplift` |
| `High-Risk Spend %` | `procurement.high_risk_spend_share` |
| `High-Risk Supplier Count` | `procurement.high_risk_suppliers` |
| `Fill Rate` | `inventory.fill_rate` |
| `DIO (Current)` | `inventory.dio_current` |
| `DIO (Optimized)` | `inventory.dio_optimized` |
| `Working Capital Release (INR Cr)` | `inventory.wc_release_cr` |
| `Last-Mile Cost per Delivery` | `logistics.cost_per_delivery` |
| `Vehicles Used` | `logistics.vehicles_used` |
| `On-time Delivery %` | `logistics.on_time` |

---
Built by **Kushagra Kartikey** - [GitHub](https://github.com/kushagrakartikey-dev) - [Portfolio](https://kushagrakartikey-dev.github.io/portfolio/) - [LinkedIn](https://www.linkedin.com/in/kushagrakartikey). All data is synthetic (Bharat Auto Components Ltd is fictitious).
