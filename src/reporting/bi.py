"""BI export entry point: star schema -> Tableau package -> Power BI project, all under ``paths.bi``.

bi/
  data/            star-schema CSVs + _manifest.json (shared by both tools)
  tableau/         Supply_Chain_Command_Center.twb / .twbx / .hyper + README.md
  powerbi/         SupplyChainCommandCenter.pbip (+ .SemanticModel TMDL, .Report), measures.dax, themes/, POWERBI_SETUP.md
  README.md        how the package reconciles to the KPI registry
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import powerbi, star_schema, tableau


def export_bi(state) -> dict[str, Any]:
    root: Path = state.settings.paths.bi
    data = root / "data"
    tables = star_schema.build(state)
    manifest = star_schema.write(tables, data)
    rels = star_schema.relationships(manifest)
    tab = tableau.export(manifest, data, root / "tableau")
    pbi = powerbi.export(manifest, rels, root / "powerbi")
    _docs(root, manifest, rels, tab, pbi, state)
    return {
        "root": root,
        "data": data,
        "tables": len(manifest["tables"]),
        "rows": sum(t["rows"] for t in manifest["tables"].values()),
        "relationships": len(rels),
        "tableau": tab,
        "powerbi": pbi,
    }


def _table_list(manifest: dict[str, Any]) -> str:
    rows = ["| Table | Rows | Grain / content |", "|---|---:|---|"]
    rows += [f"| `{n}` | {m['rows']:,} | {m['description']} |" for n, m in manifest["tables"].items()]
    return "\n".join(rows)


def _docs(root: Path, manifest: dict[str, Any], rels: list[dict[str, str]], tab: dict[str, Any], pbi: dict[str, Any], state) -> None:
    author = state.settings["author"]
    foot = (
        f"\n---\nBuilt by **{author['name']}** - [GitHub]({author['github']}) - [Portfolio]({author['portfolio']}) - "
        f"[LinkedIn]({author['linkedin']}). All data is synthetic (Bharat Auto Components Ltd is fictitious).\n"
    )
    rec = "\n".join(f"| `{m}` | `{k}` |" for m, k in powerbi.REGISTRY_MAP.items())
    n_tab, n_rows = len(manifest["tables"]), sum(t["rows"] for t in manifest["tables"].values())
    pbi_line = (
        f"`.pbip` project: TMDL semantic model ({pbi['tables']} tables, {pbi['measures']} measures, {len(rels)} relationships), "
        "4-page report, `measures.dax`, themes - see `powerbi/POWERBI_SETUP.md`"
    )
    twbx_line = (
        "**Open this first.** Packaged workbook: the .twb plus the star-schema CSVs under `Data/data/`. "
        "Opens self-contained in Tableau Desktop or Tableau Public."
    )
    hyper_line = (
        f"Hyper extract with every star table in schema `Extract` ({sum((tab.get('hyper_rows') or {}).values()):,} rows). "
        "Connect via *Connect > More... > Tableau Extract*, or use it with Tableau Prep / the Hyper API."
    )
    ops_line = (
        "forecast vs actual, Cpk by step, supplier failure risk, TCO uplift, compliance by department, DIO by family, "
        "last-mile cost, OTIF by channel, defect Pareto"
    )
    (root / "README.md").write_text(
        f"""# BI package - Supply Chain Command Center

One star schema, two tools. Every CSV in `data/` is cut from the same pipeline run that writes
`outputs/command_center/kpi_registry.json`, so a DAX measure or Tableau calculated field that re-aggregates a fact
table lands on the registry value. `tests/test_bi.py` recomputes these aggregates from the CSVs with pandas and
asserts equality with the registry (relative tolerance 1e-9).

| Folder | What |
|---|---|
| `data/` | {n_tab} star-schema tables ({n_rows:,} rows) + `_manifest.json` (columns, types, keys) |
| `tableau/` | `.hyper` extract, `.twb` (relative CSV connections), `.twbx` (self-contained) - see `tableau/README.md` |
| `powerbi/` | {pbi_line} |

## Tables

{_table_list(manifest)}

Pure star: facts join to dimensions only; `dim_date` is a daily calendar 2024-2026 (marked as the date table in Power BI).

## Measures that must equal the KPI registry

| Power BI measure / Tableau calc | Registry KPI |
|---|---|
{rec}
{foot}""",
        encoding="utf-8",
    )

    sheets = "\n".join(f"| {s.name} | `{s.table}` | {s.caption} |" for s in tableau.SHEETS)
    calcs = "\n".join(
        f"| `{t}` | {cap} | `{f.splitlines()[0]}{' ...' if len(f.splitlines()) > 1 else ''}` |"
        for t, items in tableau.CALCS.items()
        for cap, f, _d, _a in items
    )
    (root / "tableau" / "README.md").write_text(
        f"""# Tableau deliverable

| File | Use |
|---|---|
| `{tableau.WORKBOOK}.twbx` | {twbx_line} |
| `{tableau.WORKBOOK}.twb` | Same workbook, connected to `../data/*.csv` (relative paths) - edit against the live CSVs after a pipeline re-run. |
| `{tableau.WORKBOOK}.hyper` | {hyper_line} |

## Dashboards

* **Executive War Room** - Health Score plan vs today, forecast accuracy, domain scores, headline KPI scorecard (RAG), top alerts, Kraljic matrix.
* **Operations Deep Dive** - {ops_line}.

## Worksheets

| Sheet | Source | Shows |
|---|---|---|
{sheets}

## Calculated fields

| Datasource | Field | Formula (first line) |
|---|---|---|
{calcs}

Each datasource is a single CSV, so every calculation is evaluated at the grain the Python engine used; the
formulas mirror the registry definitions (e.g. `Health Score (Plan)` = weighted mean of domain scores,
`Last-mile Cost per Delivery` = total cost / orders of the optimized plan).

## Opening the .twb against fresh data

1. Re-run the pipeline: `python run_demo.py --modules all --export-reports` (rewrites `bi/data`).
2. Open `{tableau.WORKBOOK}.twb`. If Tableau reports a missing file, point any one connection at `bi/data/`;
   Tableau re-resolves the others in the same folder.

## Limitations (honest)

* The XML is generated programmatically and validated for well-formedness, field references and file paths by
  `tests/test_bi.py`; it has not been opened in Tableau Desktop inside the build environment (no Tableau licence there).
  If a sheet needs a tweak, the datasources and calculated fields are the durable part.
* Sorting, number formats and colours are left to Tableau defaults so the generated XML stays minimal.
{foot}""",
        encoding="utf-8",
    )

    meas = "\n".join(f"| {f} | **{n}** | {d} |" for f, n, d, _e, _fmt in powerbi.MEASURES)
    pages = "\n".join(f"| {p['name']} | {', '.join(p['cards'])} |" for p in powerbi.PAGES)
    (root / "powerbi" / "POWERBI_SETUP.md").write_text(
        f"""# Power BI setup - Supply Chain Command Center

A Power BI **Project (PBIP)** with a TMDL semantic model. Power BI Desktop is Windows-only; on a Mac run it in
Parallels / a Windows VM and point it at the repo folder shared into the VM.

## 1. Open

1. Power BI Desktop (2024 or later). If your build still lists it under *File > Options > Preview features*, enable
   **Power BI Project (.pbip) save option** and **Store semantic model using TMDL format**, then restart.
2. *File > Open* `bi/powerbi/{powerbi.NAME}.pbip`.

## 2. Point the model at the data

The model reads the star-schema CSVs through one text parameter, `DataFolder` (default `{powerbi.DEFAULT_FOLDER}`).

1. *Home > Transform data > Edit parameters* and set **DataFolder** to the absolute path of `bi/data` in your clone,
   e.g. `C:\\Users\\you\\supply-chain-command-center\\bi\\data` (a trailing backslash is optional).
2. *Home > Refresh*. {pbi["tables"] - 1} tables load; relationships ({len(rels)}) and measures ({pbi["measures"]}) are already defined.

## 3. Theme

The dark command-center theme ships inside the report (`StaticResources/RegisteredResources/SCC_Dark.json`). To switch,
*View > Themes > Browse for themes* and pick `themes/SCC_Dark.json` or `themes/SCC_Light.json`.

## 4. Pages

| Page | Cards (measures) |
|---|---|
{pages}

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
{meas}

## Limitations (honest)

* The PBIP (TMDL + report.json) is generated programmatically and checked structurally by `tests/test_bi.py`
  (JSON validity, paths, every DAX table/column reference, balanced brackets, relationship columns). It was not
  opened in Power BI Desktop inside the build environment (Linux). If Desktop flags a visual, delete and re-add it;
  the semantic model and measures are the durable part.
{foot}""",
        encoding="utf-8",
    )
