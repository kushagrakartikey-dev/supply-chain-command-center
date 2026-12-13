# Power BI setup - Supply Chain Command Center

A Power BI **Project (PBIP)** with a TMDL semantic model. Power BI Desktop is Windows-only; on a Mac run it in
Parallels / a Windows VM and point it at the repo folder shared into the VM.

## 1. Open

1. Power BI Desktop (2024 or later). If your build still lists it under *File > Options > Preview features*, enable
   **Power BI Project (.pbip) save option** and **Store semantic model using TMDL format**, then restart.
2. *File > Open* `bi/powerbi/SupplyChainCommandCenter.pbip`.

## 2. Point the model at the data

The model reads the star-schema CSVs through one text parameter, `DataFolder` (default `C:\supply-chain-command-center\bi\data`).

1. *Home > Transform data > Edit parameters* and set **DataFolder** to the absolute path of `bi/data` in your clone,
   e.g. `C:\Users\you\supply-chain-command-center\bi\data` (a trailing backslash is optional).
2. *Home > Refresh*. 25 tables load; relationships (24) and measures (60) are already defined.

## 3. Theme

The dark command-center theme ships inside the report (`StaticResources/RegisteredResources/SCC_Dark.json`). To switch,
*View > Themes > Browse for themes* and pick `themes/SCC_Dark.json` or `themes/SCC_Light.json`.

## 4. Pages

| Page | Cards (measures) |
|---|---|
| Executive War Room | Cross-Module Health Score, Health Score (Today), Addressable Savings %, Forecast MAPE, Avg Cpk, Policy Compliance Score, Fill Rate, Last-Mile Cost per Delivery |
| Planning & Inventory | Forecast WMAPE (SKU-week), Planner WMAPE (SKU-week), OTIF %, DIO (Current), DIO (Optimized), Working Capital Release (INR Cr), Fill Rate (Current Practice), Fill Rate |
| Procurement & Sourcing | Policy Compliance Score, Policy Leakage (INR Cr), Off-contract Share, TCO Uplift %, High-Risk Supplier Count, High-Risk Spend %, Addressable Savings (INR Cr), Avg Failure Probability |
| Process & Logistics | Avg Cpk, Projected Cpk, Steps Below 1.33, Rolled Throughput Yield, Last-Mile Cost per Delivery, Last-Mile Cost per Delivery (Baseline), Vehicles Used, On-time Delivery % |

Each page also carries a bar / line / table visual (domain scores today vs plan, sales and forecast, DIO by family,
TCO by category, supplier risk, Cpk now vs projected).

## 5. Reconcile with the pipeline

Open DAX Studio against the model and run `measures.dax`: the `EVALUATE` row returns the headline values. Each must
equal `outputs/command_center/kpi_registry.json` (mapping in `bi/README.md`). The same equalities are asserted in
CI by `tests/test_bi.py` on the CSVs.

## Model

* Star schema, single-direction many-to-one relationships; `dim_date` marked as date table (`dataCategory: Time`, key `date`).
* `fact_flows` has two relationships to `dim_module` (source, target); the target one is inactive - use
  `USERELATIONSHIP` when slicing by target module.
* Foreign-key columns on facts are hidden; slice by the dimension columns.

## Measure library

| Folder | Measure | Definition |
|---|---|---|
| Command Center | **Health Score (Plan)** | Weighted cross-module Health Score (0-100) once the recommended plan is executed. |
| Command Center | **Health Score (Today)** | Same weights applied to today's as-is / current-practice domain scores. |
| Command Center | **Cross-Module Health Score** | Headline Health Score shown on the War Room gauge (plan executed). |
| Command Center | **Health Uplift** | Points gained if the plan is executed. |
| Command Center | **Health Band** | Healthy >= 75, Watch >= 55, otherwise At risk. |
| Command Center | **Health Color** | RAG hex colour for the Health Score (conditional formatting). |
| Command Center | **Domain Score (Plan)** | Domain score in the current module context (plan executed). |
| Command Center | **Domain Score (Today)** | Domain score in the current module context (today). |
| Command Center | **KPI Value** | Registry value of the KPI in context (single source of truth). |
| Command Center | **KPI Target** | Registry target of the KPI in context. |
| Command Center | **KPI Prior** | Prior-period or baseline value of the KPI in context. |
| Command Center | **KPI Delta** | Value minus prior. |
| Command Center | **KPI Status** | RAG status of the KPI in context. |
| Command Center | **KPI Status Color** | Hex colour for the KPI status (conditional formatting). |
| Command Center | **Top-5 Alert Impact (INR Cr)** | Expected annual INR impact of the War Room top-5 alerts. |
| Command Center | **Cross-Module Flow Value (INR Cr)** | INR value carried across module interfaces (Sankey). |
| Sourcing | **Annual Spend (INR)** | 12-month addressable spend from PO lines. |
| Sourcing | **Addressable Savings (INR)** | Sum of the four independently priced savings levers. |
| Sourcing | **Addressable Savings (INR Cr)** | Addressable savings in crore. |
| Sourcing | **Addressable Savings %** | Addressable savings as a share of 12-month spend. |
| Planning | **Sales Units** | Weekly sales units (history). |
| Planning | **Forecast Units** | Ensemble forecast units (12-week horizon). |
| Planning | **Consensus Units** | Consensus plan units (after overrides and capacity caps). |
| Planning | **Forecast WMAPE (SKU-week)** | Backtest WMAPE of the ensemble at SKU-week level; censored weeks excluded. |
| Planning | **Planner WMAPE (SKU-week)** | Same window for the 8-week moving-average planner baseline. |
| Planning | **Forecast WMAPE (Family-month)** | Ensemble WMAPE at the S&OP decision level (family x month). |
| Planning | **Planner WMAPE (Family-month)** | Planner baseline at family x month. |
| Planning | **Forecast MAPE** | Headline forecast error (WMAPE, family-month) as reported in the War Room. |
| Planning | **Forecast Bias** | Signed backtest bias: (forecast - actual) / actual. |
| Planning | **OTIF %** | Customer orders delivered on time and in full. |
| Process | **Avg Cpk** | Mean within-subgroup Cpk across the 12 steps (last 90 days). |
| Process | **Projected Cpk** | Mean Cpk after centring and removing the identified assignable causes (projection). |
| Process | **Cpk Gap to 1.33** | Distance to the six-sigma-capable threshold. |
| Process | **Steps Below 1.33** | Count of steps with Cpk below 1.33. |
| Process | **Rolled Throughput Yield** | Product of step yields. |
| Process | **SPC Violations** | Monitored subgroups with at least one Western Electric rule hit. |
| Procurement | **Policy Compliance Score** | Value- and severity-weighted share of 12-month spend without a policy breach (0-100). |
| Procurement | **Policy Leakage (INR)** | Priced leakage: off-contract premium, quotes, splits, non-preferred, late-payment interest. |
| Procurement | **Policy Leakage (INR Cr)** | Policy leakage in crore. |
| Procurement | **Off-contract Share** | Share of spend bought off contract or above contract price. |
| Procurement | **TCO Uplift %** | Spend-weighted total cost of ownership above purchase price. |
| Procurement | **High-Risk Supplier Count** | Suppliers in the High failure-risk band. |
| Procurement | **High-Risk Spend %** | Share of 12-month spend with High-risk suppliers. |
| Procurement | **Avg Failure Probability** | Mean 60-180 day failure probability. |
| Inventory | **Fill Rate** | Revenue-weighted expected fill rate under the optimized (s, Q) policy. |
| Inventory | **Fill Rate (Current Practice)** | Same weighting under today's monthly 8-week-cover practice. |
| Inventory | **DIO (Current)** | Days inventory outstanding on today's stock. |
| Inventory | **DIO (Optimized)** | Days inventory outstanding under the optimized policy (SS + Q/2 + forward stock). |
| Inventory | **DIO Reduction (Days)** | Days of inventory released. |
| Inventory | **Working Capital Release (INR)** | Inventory today minus optimized average inventory. |
| Inventory | **Working Capital Release (INR Cr)** | Working capital release in crore. |
| Inventory | **E&O Value (INR)** | Excess & obsolete stock (beyond 90 days forward demand and the policy maximum). |
| Inventory | **Safety Stock Value (Optimized)** | Safety stock at cost under the optimized policy. |
| Inventory | **Safety Stock Value (Current)** | Planner's 4-week buffer at cost. |
| Logistics | **Last-Mile Cost per Delivery** | OR-Tools CVRPTW plan: total cost / orders (representative day). |
| Logistics | **Last-Mile Cost per Delivery (Baseline)** | Beat-planning baseline: total cost / orders. |
| Logistics | **Last-Mile Saving %** | Cost reduction of the optimized plan versus baseline. |
| Logistics | **Vehicles Used** | Vehicles dispatched in the optimized plan. |
| Logistics | **Vehicles Used (Baseline)** | Vehicles dispatched by beat planning. |
| Logistics | **On-time Delivery %** | Deliveries inside their time window (optimized plan, time-dependent traffic). |

## Limitations (honest)

* The PBIP (TMDL + report.json) is generated programmatically and checked structurally by `tests/test_bi.py`
  (JSON validity, paths, every DAX table/column reference, balanced brackets, relationship columns). It was not
  opened in Power BI Desktop inside the build environment (Linux). If Desktop flags a visual, delete and re-add it;
  the semantic model and measures are the durable part.

---
Built by **Kushagra Kartikey** - [GitHub](https://github.com/kushagrakartikey-dev) - [Portfolio](https://kushagrakartikey-dev.github.io/portfolio/) - [LinkedIn](https://www.linkedin.com/in/kushagrakartikey). All data is synthetic (Bharat Auto Components Ltd is fictitious).
