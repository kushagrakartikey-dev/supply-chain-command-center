# Methodology

How every number in the Command Center is produced. The code is the reference: each section names the module that implements it, and every parameter quoted here lives in `config/command_center.yaml`.

- [1. Data model](#1-data-model)
- [2. How the modules connect](#2-how-the-modules-connect)
- [3. S&OP and demand planning](#3-sop-and-demand-planning-srcplanning)
- [4. Lean Six Sigma](#4-lean-six-sigma-srcprocess)
- [5. Logistics and network design](#5-logistics-and-network-design-srclogistics)
- [6. Procurement analytics](#6-procurement-analytics-srcprocurement)
- [7. Inventory optimization](#7-inventory-optimization-srcinventory)
- [8. Strategic sourcing](#8-strategic-sourcing-srcsourcing)
- [9. The Command Center layer](#9-the-command-center-layer-srccommand_center)
- [10. Deliverables and reconciliation](#10-deliverables-and-reconciliation)
- [11. Limitations](#11-limitations)

---

## 1. Data model

`src/shared/master_data.py` generates one fictitious company, **Bharat Auto Components Ltd**, a Tier-1 auto-parts maker in the Mumbai metropolitan region. The generator is deterministic (seed 42) and writes 26 tables that every module reads. No module creates its own data.

| Entity | Size | Notes |
|---|---|---|
| Calendar | 104 history weeks (Jan 2024 to Dec 2025) + 12 forecast weeks | Festival uplift (Diwali, Navratri, Ganesh Chaturthi), analysis date 29 Dec 2025 |
| SKUs | 500 over 10 product families | Unit cost and price, MOQ in weeks of demand, case pack, primary and backup supplier |
| Demand | 52,000 SKU-weeks | Family seasonality, festival and promotion effects, X/Y/Z noise classes; sales censored by stockouts |
| Suppliers | 116 in 16 categories | 11 countries, financial health, capacity utilisation, ESG and country risk |
| Purchase orders | ~12,900 lines, ~₹434 Cr a year | Full timeline (PO, promise, dispatch, receipt, invoice, payment); planted policy violations, including split POs |
| Supplier events | 12 observed failures (2 force majeure) + 6 hidden deteriorations | Hidden cases have no label; the risk model has to find them |
| Inspection | Monthly 5-part subgroups per supplier | Incoming Cpk for TCO and scorecards |
| Process line | 12 steps × 3 shifts × 90 days | Machine 3 / Shift C assignable cause, Machine 5 tool-wear drift, humidity effect |
| Logistics | 3 depots, 25 vehicles, 500 delivery points, 15 MFC candidates | Mumbai zones, time windows, traffic bands |

The master data is cached in `data/master/` under a fingerprint of the full config plus the generator source. Changing either one invalidates the cache, so a stale dataset cannot load silently.

**What "today" and "plan" mean.** Each module computes KPIs twice. *Today* is the company's current practice, which is part of the synthetic data: planner moving averages, flat four weeks of inventory cover, dispatcher beat plans, untracked maverick buying. *Plan* is the result once the module's recommendation is executed. Every gap between the two is a modelled consequence, not an assumption.

---

## 2. How the modules connect

Modules communicate only through a **contract bus** (`src/shared/contracts.py`). Each module publishes KPIs and named interface tables, and the run is written to `outputs/command_center/<module>_contract.json` (contract version 2.0). A module can only read an interface that another module has already published. The orchestrator resolves dependencies and runs:

```
planning -> process -> logistics -> procurement -> inventory -> procurement (phase 2) -> sourcing
```

| Flow | Interface | How the receiver uses it |
|---|---|---|
| S&OP → Inventory | `sku_demand_stats`, `consensus_plan` | Forecast mean and error σ set each SKU's safety stock, reorder point and order quantity; the consensus plan drives the replenishment simulation |
| Logistics → Inventory | `lane_lead_times` | Dispatch and lane transit mean and σ enter lead-time variance in the safety-stock formula |
| Logistics → Procurement | `lane_lead_times` | Freight cost and carbon per lane enter the TCO model |
| Lean Six Sigma → Procurement | `supplier_quality` | Incoming Cpk sets the expected defect rate, which prices the quality-failure TCO component |
| Procurement → Inventory | `supplier_risk`, `tco` | Blocked suppliers (failure probability ≥ 0.30, or grade D and declining) lose their SKUs to the backup supplier; a contracted backup >10% cheaper on TCO also wins the SKU |
| Procurement → Sourcing | `supplier_risk`, `scorecard_latest`, `tco`, `annual_spend` | The live failure probability re-scores the Kraljic supply-risk axis; TCO drives the award LP |
| Inventory → Procurement | `auto_pos` | Every auto-PO raised at a reorder-point breach is audited by the six policy rules and the supplier block list |
| Inventory → Sourcing | `auto_pos`, `sku_policy` | Category COGS from the SKU policies sets the Kraljic profit-impact axis; auto-PO value going to suppliers without an active contract is reported as contracting work |

`src/command_center/flows.py` prices each flow in rupees (the value it carries), and those values feed the Sankey diagram in the War Room. `tests/test_integration.py` asserts each loop: for example, that no SKU is replenished from a blocked supplier unless both of its sources are blocked, and that lane variability strictly increases safety stock.

---

## 3. S&OP and demand planning (`src/planning`)

**Forecast ensemble.** There are four members:

- damped Holt on deseasonalised demand, using pooled family seasonal indices (α 0.25, β 0.05, φ 0.9)
- a global XGBoost model on lags, rolling means, Fourier terms, festival and promotion flags and a family seasonal-index feature
- Croston SBA for intermittent SKUs
- seasonal naive

Ensemble weights are inverse squared WMAPE per SKU, pooled over two rolling validation origins and shrunk 35% toward the family mean. This avoids over-fitting the weights to one window.

**Evaluation.** The last 12 weeks (including Diwali) are a holdout that no model sees. Accuracy is reported at two levels: SKU-week WMAPE, and family-month WMAPE, the level at which S&OP decisions are taken. The baseline is the planner's 8-week moving average.

**Prediction intervals.** Interval width comes from the empirical distribution of validation errors per SKU, scaled by √horizon. The interval σ is the demand σ passed to inventory.

**Consensus.** Sales overrides above ±20% need a justification. Under the "balanced" rule, unjustified overrides are capped at the threshold. The plan is then capped at supplier capacity, and the capacity breaches go to procurement for supplier review. The bridge from statistical forecast to consensus plan is the consensus waterfall.

**OTIF.** Outbound OTIF is monthly, with a 2σ lower control limit. Inbound OTIF is measured against promised dates, with a 98% in-full tolerance.

## 4. Lean Six Sigma (`src/process`)

**Capability.**

- Within-subgroup σ comes from R̄/d₂ (d₂ = 2.326 for n = 5), which gives Cp and Cpk.
- Overall σ gives Pp and Ppk.
- Expected ppm comes from the normal tails.

**SPC.**

- X̄ charts use the four Western Electric rules: one point beyond 3σ; 2 of 3 beyond 2σ on one side; 4 of 5 beyond 1σ; 8 in a row on one side.
- A tabular CUSUM (k = 0.5σ, h = 5σ) catches the slow tool-wear drift that Shewhart rules miss.

**Root cause.** Candidate causes are ranked by variance explained: η² from one-way ANOVA for categorical factors (machine, shift, operator), Spearman ρ² for continuous ones (humidity, tool age). Significance uses p < 0.01. The two planted causes rank first and second.

**Value stream map.** Lead time per step is WIP / throughput (Little's law). Process cycle efficiency (PCE) is value-added time / total lead time. The future state applies the improvement levers in config (reduced WIP, SMED changeovers, removing the assignable causes). The rupee value of the eight wastes comes from labour rates, WIP carrying cost and rework minutes per defect.

**FMEA.** Occurrence comes from each step's Ppk, not a hand-scored 1–10. RPN ≥ 100 lands on the control plan.

## 5. Logistics and network design (`src/logistics`)

**Daily routing.** One representative day of ~225 orders is solved as a CVRPTW in OR-Tools: per-vehicle-type cost matrices, capacity and time-window dimensions, and guided local search for 8 s per depot. Unserved orders go to a 3PL at ₹1,200 each, which acts as the drop penalty.

The solver plans with a 1.5× traffic factor. The plan is then re-timed with time-of-day traffic bands, so the on-time rate counts lateness the solver did not see.

**Baseline.** The baseline is a dispatcher's sweep "beat plan": stops are ordered by angle around the depot, urgent orders are taken first, non-fitting stops are skipped, and a beat closes after four misses. Total cost, kilometres and fleet effects are reported separately, so the saving is not attributed to one lever.

**Fleet sizing.** The day is re-solved at demand multiples from 0.6× to 2.0× to get the vehicles-versus-volume curve and cost per delivery.

**Network design.** A p-median model chooses forward sites among 15 micro-fulfilment candidates (MFCs), with parcel volume as weights and existing depots as free options. It is solved with PuLP/CBC, or CP-SAT as a fallback, and a brute-force enumerator certifies the result on small instances in the tests.

Each design is priced as a 5-year NPV: variable last-mile saving × volume growth, minus added opex, minus capex at year 0. The break-even volume multiple is reported. The recommendation is "keep the current network" unless an expansion that does not hurt the 2-hour SLA has a positive NPV.

**DC dispatch.** A SimPy model of the Bhiwandi DC (pickers, packers and loaders, 100 replications) compares current staffing, rebalanced staffing and a Diwali peak on P95 order-to-dispatch time.

## 6. Procurement analytics (`src/procurement`)

**Compliance.** Six rules are applied to every PO:

- off-contract price
- missing three quotes above ₹5 L
- split POs: same buyer and supplier within 7 days, each at least 60% of the ₹10 L approval limit, summing above it
- non-preferred supplier
- single-source above ₹25 L
- late payment

Each violation is priced at a leakage rate per rupee. Late payments to MSME suppliers are priced at three times the RBI bank rate, compounded. Buyer and department scores are value-weighted.

**Scorecards.** Quarterly scores combine OTD, in-full, quality and cost, plus incoming Cpk over a rolling two quarters. Weights come from config and sum to 1. Grades A, B, C and D come from fixed bands, and the trend is the score change over three quarters.

**Failure risk.** The model is an XGBoost classifier on monthly supplier snapshots. A snapshot is labelled positive if an observed failure occurs 60–180 days later. The 13 features use only information available at the snapshot date (listed in `src/procurement/risk.py`).

Validation is out-of-time: train up to Dec 2024, test on Jan–Jun 2025. Training is unweighted, so the probabilities stay calibrated for the 0.30 block and 0.12 watch thresholds. Explanations are exact TreeSHAP (`pred_contribs`), and the tests check that the SHAP values sum to the model logit for every supplier.

**TCO.** TCO is price plus six components:

- freight and duty (from Mod 6 lanes)
- quality failure (from Mod 3 Cpk)
- inventory carrying cost on lead-time stock
- working capital on payment terms
- expected disruption loss (failure probability × 35% of the spend at risk)
- carbon at a shadow price

The tornado chart shows each component's swing.

**EUDR / HREDD.** Origin → Tier 2 → Tier 1 chains are scored for geolocation evidence, certificate validity and country human-rights risk (Freedom House below 40 triggers enhanced due diligence).

## 7. Inventory optimization (`src/inventory`)

**Segmentation.** SKUs are segmented ABC by revenue, XYZ by coefficient of variation, and FSN by movement. Service targets are A 99%, B 95% and C 90%.

**Policy.** The policy is continuous review (s, Q):

$$SS = z\sqrt{LT\,\sigma_d^2 + \mu_d^2\,\sigma_{LT}^2}$$

$$ROP = \mu_d\,LT + SS$$

μ_d and σ_d come from the forecast; LT and σ_LT come from supplier dispatch plus lane transit. The order quantity is the EOQ, raised to the MOQ and rounded to a case pack. The expected fill rate is $1 - \sigma_{LTD}\,G(z)/Q$, with $G$ the standard normal loss function.

**Today's practice** is a monthly review that orders up to 8 weeks of historical average demand: a flat 4-week buffer plus a 4-week cycle for every SKU. It is modelled with the same demand, so that the two policies can be compared directly.

**Monte Carlo.** A vectorised simulation runs 52 weeks × 1,000 iterations for four policies (today, optimized, lean 90%, premium 99%). It produces the cost–service frontier and the distribution of fill rates.

**Replenishment run.** A daily simulation over 90 days from the analysis date plays the consensus plan forward under both policies. It raises auto-POs at reorder-point breaches (no duplicate while inventory position covers the ROP), routes them per §2, and hands them to procurement.

**Multi-echelon.** An LP positions forward stock at the MFC and hub against the central DC: A SKUs hold 1 week forward and B SKUs 0.75 weeks.

**Working capital.** WC release is average inventory today minus optimized, at cost. DIO is average inventory / COGS per day.

## 8. Strategic sourcing (`src/sourcing`)

- **Spend cube and concentration.** Spend by category × supplier × month. HHI per category, flagged above 0.25.
- **PVM.** Year-on-year spend change is split into price, volume and mix effects, which reconcile exactly to the total change (tested).
- **Kraljic.** Profit impact comes from spend share and COGS share. Supply risk is spend-weighted failure probability from Mod 4, plus country risk, import share, criticality and substitutability. A static version without the live risk feed is kept, so the categories the feed moves are visible. A k-means clustering audits the quadrant cut-offs.
- **Award LP.** The LP re-allocates category share to minimise TCO. Shares sum to 1, blocked suppliers get 0, no supplier exceeds 60% (unless it is the only one), and no share moves more than 20 points in one cycle.
- **Savings levers.** L1 renegotiation to benchmark (60% capture), L2 maverick spend brought on contract (70%), L3 tail consolidation (6%), L4 TCO re-allocation from the LP. Their sum is the addressable savings KPI.

## 9. The Command Center layer (`src/command_center`)

**KPI registry.** `kpi_registry.json` holds 107 KPIs with id, value, unit, target, prior and status. Status is green on target, amber within 10% of the target, and red otherwise. Every downstream deliverable reads from the registry.

**Health score.** Each domain gets a 0–100 score from its own KPIs. Each KPI is mapped linearly between a "poor" anchor (0) and a "target" anchor (100), and the anchors live in config. The anchors deliberately do not saturate at today's values, so a what-if can move them.

The Health Score is the weighted mean of the six domain scores:

| Domain | Weight |
|---|---|
| Sourcing | 0.15 |
| Planning | 0.20 |
| Process | 0.15 |
| Procurement | 0.15 |
| Inventory | 0.20 |
| Logistics | 0.15 |

It is reported twice, *today* and *plan executed*.

**Alerts.** Every alert carries an expected annual rupee impact on a stated basis, for example "price-to-benchmark savings at stake, capture-adjusted" or "expected hold and requalification cost on non-compliant spend". The Top 5 takes the highest-impact alert of each core type, so a single noisy domain cannot fill the list.

**Scenario engine.** `scenario.py` is a closed-form cascade. Demand, service and supplier levers move lead-time demand, safety stock, fill rate and working capital; capacity loss above 50% reroutes SKUs to their backups; freight shocks re-price TCO and last-mile cost. Kraljic positions and the six domain scores are re-scored from the result.

It reports two views:

- **Exposure:** the plan's parameters are held, which shows what the shock does to today's plan.
- **Re-plan:** the policy is re-optimised, which prices what it costs to protect service.

The same engine is ported line-for-line to `dashboard/web/assets/scenario.js`, and a test runs both on seven lever sets and requires agreement to 1e-9.

## 10. Deliverables and reconciliation

| Deliverable | Reads | Check |
|---|---|---|
| Excel workbook | Registry and model tables, written as data tabs; every KPI cell is a formula | LibreOffice headless recalc reports zero errors; reconciliation cells compare each formula result with the registry and show "Reconciled" |
| Tableau / Power BI | Star schema (6 dimensions, 16 facts) exported from the same run | `tests/test_bi.py` recomputes headline KPIs from the CSVs and checks them against the registry; it also checks that every DAX measure references existing columns and every relationship references a key |
| Web dashboard | `payload.json` built from the registry and the same Plotly figure builders | Tests compare payload numbers with the registry; a headless Chromium test opens every view and fails on any JavaScript error |
| Dash app | The same payload; the scenario runs server-side through the Python engine | A test calls the scenario callback over HTTP and checks the health score against `compute()` |

## 11. Limitations

- **The data is synthetic.** The models are real, and so are their results on this dataset. None of it is evidence about any real company.
- The routing day is one representative day, not a year of operations. Annualised logistics figures scale that day by working days.
- The routing search is time-limited (guided local search, 8 s per depot), so its results depend slightly on CPU speed. Cost per delivery can move by about ₹0.1 between machines. Everything else is deterministic for a given seed. Within one run, every deliverable reconciles exactly.
- The risk model learns from 12 labelled failures. Its AUC is measured on an out-of-time window, but the confidence interval on so few positives is wide.
- The scenario engine is a closed-form approximation of the full pipeline, built for sub-second interactivity. Base values match the pipeline (tested), but extreme lever combinations are not re-solved by the MIP and VRP models.
- Map tiles on the dashboard come from CARTO and need an internet connection. Routes and markers render without them.
