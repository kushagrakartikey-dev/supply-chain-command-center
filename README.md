# Supply Chain Command Center

[![CI](https://github.com/kushagrakartikey-dev/supply-chain-command-center/actions/workflows/ci.yml/badge.svg)](https://github.com/kushagrakartikey-dev/supply-chain-command-center/actions/workflows/ci.yml)
[![Pages](https://github.com/kushagrakartikey-dev/supply-chain-command-center/actions/workflows/deploy.yml/badge.svg)](https://github.com/kushagrakartikey-dev/supply-chain-command-center/actions/workflows/deploy.yml)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12-3776AB)
![Tests](https://img.shields.io/badge/tests-91%20passing-brightgreen)
![Ruff](https://img.shields.io/badge/lint-ruff-D28E05)
[![License: MIT](https://img.shields.io/badge/license-MIT-338CED)](LICENSE)

▶ **[Open the live dashboard](https://kushagrakartikey-dev.github.io/supply-chain-command-center/)**: War Room, six module deep dives and a Scenario Lab, all interactive in the browser, no install required.

The capstone of my supply chain portfolio. The six earlier projects (strategic sourcing, S&OP, Lean Six Sigma, procurement analytics, inventory optimization, logistics and network design) run here as one system. They share one data model and pass results to each other through typed contracts, and one weighted Health Score sums up the company.

The company is fictitious: **Bharat Auto Components Ltd**, a Mumbai auto-parts maker with 500 SKUs, 116 suppliers and ₹432 Cr of annual spend. The models are real: XGBoost with TreeSHAP, OR-Tools CVRPTW, PuLP and CP-SAT p-median, SimPy, Monte Carlo, an award LP and SPC.

![War Room](docs/images/war-room.png)

## Results

Every figure below is read from `outputs/command_center/kpi_registry.json`. The Excel workbook, the Tableau and Power BI models and both dashboards read the same file, and the test suite checks that they agree.

| Domain | Headline KPI | Today | Plan executed | Health |
|---|---|---:|---:|---:|
| Strategic Sourcing | Addressable savings | n/a | **9.2%** (₹39.7 Cr / yr) | 48 → 81 |
| S&OP Planning | Forecast WMAPE, family-month | 11.7% (planner MA) | **4.0%** | 64 → 81 |
| Lean Six Sigma | Average Cpk, 12 steps | 0.91 | **1.38** projected | 45 → 74 |
| Procurement | PO policy compliance score | 72.2 | leakage ₹7.8 Cr / yr priced | 21 → 60 |
| Inventory | Expected fill rate | 93.9% | **99.8%** with DIO 55 → 28 days | 49 → 90 |
| Logistics & Network | Last-mile cost per delivery | ₹169 | **₹110** (−35%) | 36 → 82 |
| **Command Center** | **Weighted Health Score** | **45** | **79** | |

A few findings exist only because the modules are connected:

- **Procurement risk reroutes 139 SKUs to their backup supplier** before the inventory policy is set. Three SKUs have both sources blocked; the router keeps them on the primary and escalates the dual-sourcing gap.
- **987 auto-POs** raised at reorder-point breaches are audited by the procurement policy engine. 60% pass. Most failures go to suppliers outside the preferred list, which shows that the SKU master's supplier assignments have drifted from sourcing policy.
- **Supplier-risk scores move 5 categories between Kraljic quadrants** compared with a static risk view.
- **Lane transit variability from the logistics model adds to every SKU's safety stock**, and incoming Cpk from the quality model prices the quality-failure part of supplier TCO. Spend-weighted TCO runs 9.3% above purchase price.
- **The risk model ranks 5 of the 6 unlabelled, deteriorating suppliers in its top 10.** Out-of-time AUC is 0.91, and the median warning before a failure is 75 days.

## How the modules connect

```mermaid
flowchart LR
    MD[(Master data<br/>500 SKUs · 116 suppliers<br/>calendar · depots)]
    P2[S&OP<br/>ensemble forecast]
    P3[Lean Six Sigma<br/>SPC · Cpk · VSM]
    P6[Logistics<br/>CVRPTW · p-median · SimPy]
    P4[Procurement<br/>risk · scorecards · TCO]
    P5[Inventory<br/>SS · ROP · Monte Carlo]
    P4b[Procurement<br/>auto-PO audit]
    P1[Strategic sourcing<br/>Kraljic · award LP]
    CC{{Command Center<br/>KPI registry · Health · alerts · scenarios}}
    MD --> P2 & P3 & P6 & P4
    P2 -- "forecast μ, σ" --> P5
    P6 -- "lane lead-time σ" --> P5
    P6 -- "freight ₹ / lane" --> P4
    P3 -- "incoming Cpk" --> P4
    P4 -- "risk, blocks, TCO" --> P5
    P4 -- "failure probability" --> P1
    P5 -- "auto-POs" --> P4b
    P4b --> P1
    P1 & P2 & P3 & P4 & P5 & P6 --> CC
```

Modules publish KPIs and named interface tables to a contract bus (`src/shared/contracts.py`), which writes them to `outputs/command_center/*_contract.json`. A module can read only what an upstream module has published, so every dependency is explicit and testable. [METHODOLOGY.md](METHODOLOGY.md) lists each flow and how the receiving module uses it.

## Quick start

```bash
git clone https://github.com/kushagrakartikey-dev/supply-chain-command-center.git
cd supply-chain-command-center
python -m venv .venv && source .venv/bin/activate        # Python 3.11 or 3.12
pip install -r requirements.txt -r requirements-bi.txt
python run_demo.py --modules all --export-reports --open-dashboard
```

That one command:

1. generates the master data
2. runs the six modules in dependency order
3. writes the KPI registry
4. builds the Excel workbook, the Tableau and Power BI packages and the static site
5. serves the Dash app at `http://localhost:8050`

The full run takes about two minutes on a laptop. `--fast` uses smaller solver budgets (about 40 s), `--modules inventory` runs one module and its upstream dependencies, and `--no-browser` serves without opening a tab.

## Deliverables

| | Where | What |
|---|---|---|
| Web dashboard | `docs/` ([live](https://kushagrakartikey-dev.github.io/supply-chain-command-center/)) | Static HTML/JS site with no backend, deployed to GitHub Pages. It has a War Room, six deep-dive views and a Scenario Lab whose cascade runs in the browser (a JS port of the Python engine, parity-tested to 1e-9). |
| Dash app | `dashboard/app.py` | The same views on `localhost:8050`, with the what-if and NPV callbacks running server-side in Python |
| Excel workbook | `outputs/Supply_Chain_Command_Center.xlsx` | Six tabs and 14,990 live formulas (SUMIFS, INDEX/MATCH, AVERAGEIFS, RANK, scenario switches), with native charts, RAG formatting and reconciliation cells. A LibreOffice recalc reports zero errors. |
| Tableau | `bi/tableau/` | `.hyper` extract, `.twb` and self-contained `.twbx`, with calculated fields and an executive dashboard |
| Power BI | `bi/powerbi/` | `.pbip` project: TMDL star schema (26 tables, 24 relationships), 60 DAX measures, dark and light themes, [setup guide](bi/powerbi/POWERBI_SETUP.md) |
| Model outputs | `outputs/tables/`, `outputs/maps/` | Every module table as CSV, plus standalone HTML route and network maps |

**What the dashboard shows**

- **War Room:** the Health Score today and with the plan executed, six domain cards with deltas, the Top 5 alerts ranked by expected annual rupee impact, and a Sankey of the rupees each cross-module interface carries.
- **Strategic Sourcing:** live-risk Kraljic matrix, savings waterfall, spend treemap.
- **S&OP:** forecast vs actual with prediction intervals, consensus waterfall.
- **Lean Six Sigma:** SPC with Western Electric rules, CUSUM, VSM before and after.
- **Procurement:** per-supplier SHAP, TCO stack, EUDR traceability network.
- **Inventory:** Monte Carlo cost–service frontier, working-capital simulator.
- **Logistics:** Mumbai route map (optimized vs dispatcher baseline), p-median NPV calculator.
- **Scenario Lab:** demand surge, supplier disruption, service level, lead-time and freight shocks, with every domain re-scored.

![Scenario Lab](docs/images/scenario.png)

## Repository layout

```
├── run_demo.py                  one-command runner
├── config/command_center.yaml   every parameter: policy thresholds, weights, anchors, budgets
├── src/
│   ├── shared/                  master data generator, contract bus, stats, solvers, style
│   ├── planning/  process/  logistics/  procurement/  inventory/  sourcing/
│   ├── command_center/          orchestrator, health, alerts, flow ledger, scenario engine
│   └── reporting/               Excel, Plotly figures, dashboard payload, Tableau, Power BI
├── dashboard/                   Dash app + the static site source (web/)
├── docs/                        built static site (GitHub Pages)
├── bi/                          tableau/  powerbi/  data/ (star schema)
├── outputs/                     workbook, KPI registry, contracts, tables, maps
├── tests/                       91 tests
└── .github/workflows/           ci.yml (3.11 + 3.12, ruff, pytest, pipeline) · deploy.yml (Pages)
```

## Testing

```bash
pytest                       # 90 tests: data contracts, models, constraints, cross-module flows, exports
pytest -m smoke -o addopts=  # headless Chromium opens every dashboard view (needs Playwright)
ruff check . && ruff format --check .
```

The suite runs the full pipeline once with fast budgets and then checks it from several angles.

- **Data:** the generator is deterministic, every key resolves across tables, and the PO timeline is causal.
- **Optimization constraints:**
  - VRP capacity and serve-once
  - p-median against brute force
  - award-LP shares, caps and blocks
  - safety-stock formula
  - SHAP additivity
  - PVM reconciliation
- **Cross-module flows:** each of the five loops is asserted on the data it moves.
- **Scenario parity:** the Python and JavaScript scenario engines agree to 1e-9 on seven lever sets.
- **Workbook:** a LibreOffice recalc reports zero formula errors and every reconciliation cell reads "Reconciled".
- **Exports:** the payload, Tableau and Power BI numbers match the registry, and the Dash scenario callback returns the Python result.

## Documentation

- [CASE_STUDY.md](CASE_STUDY.md): the business problem, what each module found and the 90-day plan.
- [METHODOLOGY.md](METHODOLOGY.md): every model, formula, parameter and the reconciliation design.
- [bi/README.md](bi/README.md): the star schema, with [Tableau](bi/tableau/README.md) and [Power BI](bi/powerbi/POWERBI_SETUP.md) setup.

## Notes

- All data is synthetic, generated with seed 42. The numbers show how the methods behave on a realistic dataset; they are not findings about a real company.
- Base-map tiles come from © OpenStreetMap contributors © CARTO and need internet access. Routes and markers render without them.
- GitHub Pages: set **Settings → Pages → Source** to **GitHub Actions** once. After that, `deploy.yml` publishes `docs/` on every push to `main`.

## Portfolio

This project builds on the six standalone repositories in [my GitHub](https://github.com/kushagrakartikey-dev), including [logistics-and-network-design](https://github.com/kushagrakartikey-dev/logistics-and-network-design) and [procurement-analytics](https://github.com/kushagrakartikey-dev/procurement-analytics).

**Kushagra Kartikey** · [Portfolio](https://kushagrakartikey-dev.github.io/portfolio/) · [LinkedIn](https://www.linkedin.com/in/kushagrakartikey) · [GitHub](https://github.com/kushagrakartikey-dev)

MIT License.
