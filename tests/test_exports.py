"""Deliverables: the live Excel workbook, the static GitHub Pages site and the Dash app."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys

import pytest
from openpyxl import load_workbook

from src.reporting.excel_workbook import export_workbook
from src.reporting.payload import export_dashboard
from src.shared.config import ROOT

TABS = ["01_Executive_War_Room", "02_Cross_Module_KPIs", "03_Financial_TCO_WC", "04_Risk_&_Alerts", "05_Scenario_Lab", "06_Master_Data_Model"]
BANNED = re.compile(r"\b(XLOOKUP|XMATCH|FILTER|UNIQUE|SORT|SEQUENCE|LET|LAMBDA)\(", re.I)


@pytest.fixture(scope="module")
def workbook(state):
    return export_workbook(state, state.settings.paths.outputs / "Supply_Chain_Command_Center.xlsx")


@pytest.fixture(scope="module")
def site(state):
    return export_dashboard(state, state.settings.paths.docs)


def _soffice() -> str | None:
    return shutil.which("soffice") or shutil.which("libreoffice")


@pytest.fixture(scope="module")
def recalculated(workbook, tmp_path_factory):
    """Recalculate a copy headlessly with LibreOffice and return its cached values."""
    exe = _soffice()
    if exe is None:
        pytest.skip("LibreOffice not installed")
    out = tmp_path_factory.mktemp("recalc")
    subprocess.run(
        [exe, "--headless", "--calc", "--convert-to", "xlsx", "--outdir", str(out), str(workbook)], check=True, capture_output=True, timeout=240
    )
    return load_workbook(out / workbook.name, data_only=True)


def test_workbook_has_six_lean_tabs_with_charts(workbook):
    wb = load_workbook(workbook)
    assert wb.sheetnames == TABS
    charts = sum(len(ws._charts) for ws in wb.worksheets)
    assert charts >= 8
    assert wb["01_Executive_War_Room"].conditional_formatting and wb["02_Cross_Module_KPIs"].conditional_formatting


def test_workbook_is_formula_driven(workbook):
    wb = load_workbook(workbook)
    formulas = [c.value for ws in wb.worksheets for row in ws.iter_rows() for c in row if isinstance(c.value, str) and c.value.startswith("=")]
    assert len(formulas) > 5000
    used = " ".join(formulas).upper()
    for fn in ("SUMIFS(", "INDEX(", "MATCH(", "AVERAGEIFS(", "IF(", "RANK"):
        assert fn in used, fn
    assert not any(BANNED.search(f) for f in formulas)
    inputs = 0
    for ws in wb.worksheets[:5]:  # dashboard tabs: a typed-in percentage must be a blue input, never a pasted KPI
        for row in ws.iter_rows():
            for c in row:
                if c.number_format and "%" in c.number_format and isinstance(c.value, (int, float)):
                    blue = c.font is not None and c.font.color is not None and str(c.font.color.rgb).upper().endswith("0000FF")
                    assert blue, f"hardcoded percentage {ws.title}!{c.coordinate}"
                    inputs += 1
    assert inputs >= 5  # the scenario and policy levers exist and are marked as inputs


def test_recalculated_workbook_has_no_errors(recalculated):
    errs = [
        f"{ws.title}!{c.coordinate}={c.value}"
        for ws in recalculated.worksheets
        for row in ws.iter_rows()
        for c in row
        if isinstance(c.value, str)
        and c.value.startswith("#")
        and c.value.rstrip("!?0/").upper() in {"#REF", "#DIV", "#VALUE", "#NAME", "#N/A", "#NUM", "#NULL"}
        or (isinstance(c.value, str) and re.fullmatch(r"#(REF!|DIV/0!|VALUE!|NAME\?|N/A|NUM!|NULL!)", c.value))
    ]
    assert not errs, errs[:10]


def test_workbook_reconciles_to_python(recalculated, state):
    checks = [
        f"{ws.title}!{c.coordinate}={c.value}"
        for ws in recalculated.worksheets
        for row in ws.iter_rows()
        for c in row
        if isinstance(c.value, str) and (c.value.startswith("Reconciled") or c.value == "CHECK")
    ]
    assert len(checks) >= 5 and all("=Reconciled" in v for v in checks), checks
    wr = recalculated["01_Executive_War_Room"]
    vals = [c.value for row in wr.iter_rows(max_row=12) for c in row if isinstance(c.value, float)]
    assert any(abs(v - state.cc["health"]["score_today"]) < 0.05 for v in vals)


def test_static_site_is_self_contained(site, state):
    docs = state.settings.paths.docs
    for f in ("index.html", "assets/app.js", "assets/app.css", "assets/scenario.js", "vendor/plotly.min.js", "data/payload.json", ".nojekyll"):
        assert (docs / f).exists(), f
    html = (docs / "index.html").read_text()
    assert "kushagrakartikey-dev.github.io/portfolio" in html and "linkedin.com/in/kushagrakartikey" in html
    assert not re.search(r"""<script[^>]+src=["']https?://""", html)  # no CDN dependency at runtime
    size = (docs / "data/payload.json").stat().st_size
    assert size < 2_000_000


def test_payload_numbers_come_from_the_registry(site, state):
    p = json.loads((state.settings.paths.docs / "data/payload.json").read_text())
    assert abs(p["health"]["today"] - state.cc["health"]["score_today"]) < 1e-6
    assert abs(p["health"]["plan"] - state.cc["health"]["score_plan"]) < 1e-6
    for m, k in p["headline"].items():
        assert abs(k["value"] - state.kpi(k["id"])) <= 1e-5 * max(1.0, abs(k["value"])), m  # payload rounds to 6 significant digits
    assert len([a for a in p["alerts"] if a["top5"]]) == 5
    for fid, fig in p["figures"].items():
        assert fig["data"], fid
    assert {"kraljic", "sankey", "route_map", "network_map", "mc_frontier", "consensus_waterfall", "eudr_network", "vsm"} <= set(p["figures"])


def test_dash_app_serves_and_runs_scenario_callback(site, state):
    from dashboard.app import create_app

    app = create_app(state.settings.paths.docs / "data" / "payload.json")
    c = app.server.test_client()
    assert c.get("/").status_code == 200 and c.get("/_dash-layout").status_code == 200
    ids = ["sc-demand", "sc-sl", "sc-sup", "sc-cap", "sc-lt", "sc-fr"]
    vals = [40, 0, None, 0, 0, 0]
    body = {
        "output": "..sc-health.children...sc-grid.children...sc-dom.figure...sc-fam.figure..",
        "outputs": [
            {"id": i, "property": p} for i, p in (("sc-health", "children"), ("sc-grid", "children"), ("sc-dom", "figure"), ("sc-fam", "figure"))
        ],
        "inputs": [{"id": i, "property": "value", "value": v} for i, v in zip(ids, vals)],
        "changedPropIds": ["sc-demand.value"],
    }
    r = c.post("/_dash-update-component", json=body)
    assert r.status_code == 200
    text = json.dumps(r.get_json())
    from src.command_center.scenario import compute

    expect = compute(state.cc["scenario_base"], {"demand_surge_pct": 40})["health"]
    assert "Cross-module Health Score" in text and f"{expect:.1f}" in text


def test_run_demo_cli_help():
    r = subprocess.run([sys.executable, str(ROOT / "run_demo.py"), "--help"], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0
    for flag in ("--modules", "--export-reports", "--open-dashboard", "--fast", "--regenerate"):
        assert flag in r.stdout
