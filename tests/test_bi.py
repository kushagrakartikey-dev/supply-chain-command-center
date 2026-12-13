"""BI package tests: star-schema integrity, reconciliation to the KPI registry, Tableau and Power BI structure."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pandas as pd
import pytest

from src.reporting import powerbi, tableau
from src.reporting.bi import export_bi

EXPECTED = {
    "dim_date",
    "dim_sku",
    "dim_supplier",
    "dim_category",
    "dim_location",
    "dim_module",
    "fact_demand",
    "fact_customer_order",
    "fact_purchase_order",
    "fact_supplier_scorecard",
    "fact_supplier_risk",
    "fact_supplier_tco",
    "fact_inventory_policy",
    "fact_process_capability",
    "fact_spc",
    "fact_routes",
    "fact_logistics_plan",
    "fact_kpi",
    "fact_health",
    "fact_alerts",
    "fact_flows",
    "fact_scenarios",
}


@pytest.fixture(scope="module")
def bi(state):
    return export_bi(state)


@pytest.fixture(scope="module")
def manifest(bi):
    return json.loads((bi["data"] / "_manifest.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def reg(state):
    r = json.loads((state.settings.paths.contracts / "kpi_registry.json").read_text(encoding="utf-8"))
    vals = {k["id"]: k["value"] for k in r["kpis"]}
    vals["health.today"], vals["health.plan"] = r["health"]["today"], r["health"]["plan"]
    return vals


@pytest.fixture(scope="module")
def csv(bi):
    cache: dict[str, pd.DataFrame] = {}

    def load(name: str) -> pd.DataFrame:
        if name not in cache:
            cache[name] = pd.read_csv(bi["data"] / f"{name}.csv")
        return cache[name]

    return load


def close(a: float, b: float) -> None:
    assert a == pytest.approx(b, rel=1e-9, abs=1e-12)


# ------------------------------------------------------------------------------------- star schema
def test_star_tables_and_manifest(bi, manifest):
    assert EXPECTED <= set(manifest["tables"])
    assert str(bi["root"]).startswith(str(bi["data"].parent))
    for name, meta in manifest["tables"].items():
        df = pd.read_csv(bi["data"] / meta["file"])
        assert len(df) == meta["rows"] > 0, name
        assert list(df.columns) == [c["name"] for c in meta["columns"]], name
        assert all(re.fullmatch(r"[a-z][a-z0-9_]*", c) for c in df.columns), name
        assert meta["rows"] <= 60_000, name


def test_primary_and_foreign_keys_resolve(bi, manifest):
    for name, meta in manifest["tables"].items():
        df = pd.read_csv(bi["data"] / meta["file"], dtype=str, keep_default_na=False)
        if meta["primary_key"]:
            assert not df.duplicated(meta["primary_key"]).any(), f"duplicate PK in {name}"
        for fk in meta["foreign_keys"]:
            ref = pd.read_csv(bi["data"] / f"{fk['table']}.csv", dtype=str, keep_default_na=False)[fk["ref"]]
            missing = set(df[fk["column"]]) - set(ref)
            assert not missing, f"{name}.{fk['column']} -> {fk['table']}: {sorted(missing)[:3]}"
            assert manifest["tables"][fk["table"]]["primary_key"] == [fk["ref"]]


# ------------------------------------------------------------------------------------- reconciliation
def test_reconcile_planning(csv, reg):
    d = csv("fact_demand")
    b = d[(d.bt_flag == 1) & (d.bt_censored == 0)].merge(csv("dim_sku")[["sku_id", "family"]], on="sku_id")
    close((b.bt_actual - b.bt_ensemble).abs().sum() / b.bt_actual.sum(), reg["planning.forecast_wmape_sku"])
    close((b.bt_ensemble - b.bt_actual).sum() / b.bt_actual.sum(), reg["planning.forecast_bias"])
    g = b.assign(month=b.week_start.str[:7]).groupby(["family", "month"])[["bt_actual", "bt_ensemble"]].sum()
    close((g.bt_actual - g.bt_ensemble).abs().sum() / g.bt_actual.sum(), reg["planning.forecast_wmape_family"])
    close(csv("fact_customer_order").otif_flag.mean(), reg["planning.otif_12m"])


def test_reconcile_process_and_procurement(csv, reg):
    cap = csv("fact_process_capability")
    close(cap.cpk.mean(), reg["process.avg_cpk"])
    close(cap.cpk_after.mean(), reg["process.cpk_projected"])
    close(cap["yield"].prod(), reg["process.rty"])
    po = csv("fact_purchase_order")
    close(po.leakage_inr.sum() / 1e7, reg["procurement.policy_leakage_cr"])
    close(100 * (1 - (po.po_value * po.severity).sum() / po.po_value.sum()), reg["procurement.compliance_score"])
    close(po.po_value.sum() / 1e7, reg["procurement.annual_spend_cr"])
    tco = csv("fact_supplier_tco")
    close((tco.tco * tco.annual_spend_inr).sum() / (tco.price * tco.annual_spend_inr).sum() - 1, reg["procurement.tco_uplift"])
    close(tco.loc[tco.risk_band == "High", "annual_spend_inr"].sum() / tco.annual_spend_inr.sum(), reg["procurement.high_risk_spend_share"])
    assert (csv("fact_supplier_risk").band == "High").sum() == reg["procurement.high_risk_suppliers"]


def test_reconcile_inventory(csv, reg):
    ip = csv("fact_inventory_policy")
    close((ip.fill_rate_opt * ip.revenue_week).sum() / ip.revenue_week.sum(), reg["inventory.fill_rate"])
    cogs_day = ip.cogs_week.sum() / 7
    close(ip.avg_inv_opt_value.sum() / cogs_day, reg["inventory.dio_optimized"])
    close(ip.on_hand_value.sum() / cogs_day, reg["inventory.dio_current"])
    close((ip.on_hand_value.sum() - ip.avg_inv_opt_value.sum()) / 1e7, reg["inventory.wc_release_cr"])
    close(ip.excess_value.sum() / 1e7, reg["inventory.eo_value_cr"])


def test_reconcile_logistics_and_sourcing(csv, reg):
    lp = csv("fact_logistics_plan").set_index("plan")
    close(lp.at["optimized", "total_cost"] / lp.at["optimized", "orders"], reg["logistics.cost_per_delivery"])
    close(lp.at["optimized", "on_time_all"], reg["logistics.on_time"])
    rt = csv("fact_routes")
    assert (rt.plan == "optimized").sum() == reg["logistics.vehicles_used"]
    close(rt[rt.plan == "optimized"].cost_inr.sum(), lp.at["optimized", "fleet_cost"])
    close(csv("fact_savings_levers").saving_inr.sum() / csv("fact_purchase_order").po_value.sum(), reg["sourcing.addressable_savings_pct"])


def test_reconcile_health_and_kpi_table(csv, reg):
    h = csv("fact_health")
    close((h.score_plan * h.weight).sum() / h.weight.sum(), reg["health.plan"])
    close((h.score_today * h.weight).sum() / h.weight.sum(), reg["health.today"])
    k = csv("fact_kpi").set_index("kpi_id")
    reg_kpis = {i: v for i, v in reg.items() if not i.startswith("health.")}
    assert set(k.index) == set(reg_kpis)
    for kid, v in reg_kpis.items():
        close(k.at[kid, "value"], v)
    assert set(k.status) <= {"green", "amber", "red", "neutral"}
    assert csv("fact_alerts").top5.sum() >= 1


# ------------------------------------------------------------------------------------- Tableau
def _instances(ws: ET.Element) -> tuple[set[str], set[str]]:
    deps = ws.find("table/view/datasource-dependencies")
    declared = {c.get("name") for c in deps.findall("column-instance")}
    used = set()
    tbl = ws.find("table")
    for tag in ("rows", "cols"):
        used |= set(re.findall(r"\]\.(\[[^\]]+\])", tbl.findtext(tag) or ""))
    for enc in tbl.iter("encodings"):
        for e in enc:
            used.add(re.search(r"\]\.(\[[^\]]+\])$", e.get("column")).group(1))
    return declared, used


def test_twb_wellformed_sources_and_fields(bi, manifest):
    twb = bi["tableau"]["twb"]
    root = ET.parse(twb).getroot()
    assert root.tag == "workbook"
    ds = {d.get("name"): d for d in root.find("datasources")}
    for d in ds.values():
        conn = d.find("connection/named-connections/named-connection/connection")
        assert conn.get("class") == "textscan"
        assert (twb.parent / conn.get("directory") / conn.get("filename")).exists()
        table = conn.get("filename")[:-4]
        cols = {c["name"] for c in manifest["tables"][table]["columns"]}
        for calc in d.findall("column/calculation"):
            refs = set(re.findall(r"\[([^\]]+)\]", calc.get("formula")))
            assert refs <= cols, (table, refs - cols)
    sheets = root.find("worksheets")
    assert len(sheets) == len(tableau.SHEETS) >= 12
    for ws in sheets:
        declared, used = _instances(ws)
        assert used <= declared, (ws.get("name"), used - declared)
        assert ws.find("table/view/datasources/datasource").get("name") in ds
    names = {w.get("name") for w in sheets}
    for db in root.find("dashboards"):
        zones = {z.get("name") for z in db.iter("zone") if z.get("name")}
        assert zones and zones <= names
    assert len(root.find("windows")) == len(tableau.SHEETS) + len(tableau.DASHBOARDS)


def test_twbx_package_is_self_contained(bi, manifest):
    with zipfile.ZipFile(bi["tableau"]["twbx"]) as z:
        names = set(z.namelist())
        twb_name = f"{tableau.WORKBOOK}.twb"
        assert twb_name in names
        root = ET.fromstring(z.read(twb_name))
    for conn in root.iter("connection"):
        if conn.get("class") == "textscan":
            assert conn.get("directory") == "Data/data"
            assert f"Data/data/{conn.get('filename')}" in names
    assert {f"Data/data/{m['file']}" for m in manifest["tables"].values()} <= names


def test_hyper_extract_row_counts(bi, manifest):
    hyperapi = pytest.importorskip("tableauhyperapi")
    path = bi["tableau"]["hyper"]
    assert path is not None and path.exists()
    with (
        hyperapi.HyperProcess(hyperapi.Telemetry.DO_NOT_SEND_USAGE_DATA_TO_TABLEAU, parameters={"log_config": ""}) as hp,
        hyperapi.Connection(hp.endpoint, str(path)) as con,
    ):
        tables = {t.name.unescaped for t in con.catalog.get_table_names("Extract")}
        assert tables == set(manifest["tables"])
        for name in ("fact_kpi", "fact_demand", "dim_sku"):
            n = con.execute_scalar_query(f'SELECT COUNT(*) FROM "Extract"."{name}"')
            assert n == manifest["tables"][name]["rows"]


# ------------------------------------------------------------------------------------- Power BI
def _defn(bi) -> Path:
    return bi["powerbi"]["semantic_model"] / "definition"


def _tmdl_columns(text: str) -> list[str]:
    return [c.strip("'") for c in re.findall(r"^\tcolumn (.+)$", text, flags=re.M)]


def test_tmdl_tables_columns_and_partitions(bi, manifest):
    files = {p.stem: p.read_text(encoding="utf-8") for p in (_defn(bi) / "tables").glob("*.tmdl")}
    assert set(files) == set(manifest["tables"]) | {"_Measures"}
    for name, meta in manifest["tables"].items():
        text = files[name]
        assert text.splitlines()[1] == f"table {name}"
        assert _tmdl_columns(text) == [c["name"] for c in meta["columns"]]
        assert f'"\\{meta["file"]}"' in text and f"Columns = {len(meta['columns'])}" in text
        assert re.search(r"^\tpartition .+ = m$", text, flags=re.M)
        assert all(re.fullmatch(r"[0-9a-f-]{36}", g) for g in re.findall(r"lineageTag: (\S+)", text))
    model = (_defn(bi) / "model.tmdl").read_text(encoding="utf-8")
    assert {ln.split("ref table ")[1] for ln in model.splitlines() if ln.startswith("ref table")} == set(files)
    assert "IsParameterQuery=true" in (_defn(bi) / "expressions.tmdl").read_text(encoding="utf-8")
    assert "dataCategory: Time" in files["dim_date"] and "\t\tisKey" in files["dim_date"]


def _strip_strings(expr: str) -> str:
    return re.sub(r'"[^"]*"', '""', expr)


def test_dax_measures_reference_existing_objects(bi, manifest):
    text = (_defn(bi) / "tables" / "_Measures.tmdl").read_text(encoding="utf-8")
    blocks = re.findall(r"^\tmeasure (.+?) =\n((?:\t\t\t.*\n)+)", text, flags=re.M)
    names = {n.strip("'").replace("''", "'") for n, _ in blocks}
    assert names == {m[1] for m in powerbi.MEASURES} and len(names) >= 50
    cols = {t: {c["name"] for c in m["columns"]} for t, m in manifest["tables"].items()}
    for name, body in blocks:
        expr = _strip_strings("\n".join(ln[3:] for ln in body.splitlines()))
        assert expr.count("(") == expr.count(")") and expr.count("[") == expr.count("]"), name
        for t, c in re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\[([^\]]+)\]", expr):
            assert t in cols and c in cols[t], (name, t, c)
        bare = re.sub(r"\b[A-Za-z_][A-Za-z0-9_]*\[[^\]]+\]", "", expr)
        for ref in re.findall(r"\[([^\]]+)\]", bare):
            assert ref.startswith("@") or ref in names, (name, ref)
    assert set(powerbi.REGISTRY_MAP) <= names


def test_relationships_reference_keys(bi, manifest):
    text = (_defn(bi) / "relationships.tmdl").read_text(encoding="utf-8")
    rels = re.findall(r"^relationship \S+\n((?:\t.*\n?)+)", text, flags=re.M)
    assert len(rels) == bi["relationships"] >= 20
    active: dict[tuple[str, str], int] = {}
    for body in rels:
        f = re.search(r"fromColumn: (\w+)\.(\w+)", body).groups()
        t = re.search(r"toColumn: (\w+)\.(\w+)", body).groups()
        assert f[1] in {c["name"] for c in manifest["tables"][f[0]]["columns"]}
        assert manifest["tables"][t[0]]["primary_key"] == [t[1]]
        assert t[0].startswith("dim_") and f[0].startswith("fact_")
        if "isActive: false" not in body:
            active[(f[0], t[0])] = active.get((f[0], t[0]), 0) + 1
    assert max(active.values()) == 1


def test_pbip_report_and_paths(bi, manifest):
    root = bi["powerbi"]["pbip"].parent
    pbip = json.loads(bi["powerbi"]["pbip"].read_text(encoding="utf-8"))
    rp = root / pbip["artifacts"][0]["report"]["path"]
    pbir = json.loads((rp / "definition.pbir").read_text(encoding="utf-8"))
    assert (rp / pbir["datasetReference"]["byPath"]["path"]).resolve() == bi["powerbi"]["semantic_model"].resolve()
    assert float(json.loads((bi["powerbi"]["semantic_model"] / "definition.pbism").read_text())["version"]) >= 4.0
    report = json.loads((rp / "report.json").read_text(encoding="utf-8"))
    assert [s["displayName"] for s in report["sections"]] == [p["name"] for p in powerbi.PAGES]
    measures = {m[1] for m in powerbi.MEASURES}
    cols = {t: {c["name"] for c in m["columns"]} for t, m in manifest["tables"].items()}
    for s in report["sections"]:
        assert len(s["visualContainers"]) >= 9
        for v in s["visualContainers"]:
            q = json.loads(v["config"])["singleVisual"]["prototypeQuery"]
            ents = {f["Name"]: f["Entity"] for f in q["From"]}
            for sel in q["Select"]:
                if "Measure" in sel:
                    assert sel["Measure"]["Property"] in measures
                else:
                    ent = ents[sel["Column"]["Expression"]["SourceRef"]["Source"]]
                    assert sel["Column"]["Property"] in cols[ent]
    theme = json.loads(report["config"])["themeCollection"]["customTheme"]["name"]
    assert (rp / "StaticResources" / "RegisteredResources" / theme).exists()


def test_themes_and_dax_script(bi):
    root = bi["powerbi"]["pbip"].parent
    for f in ("SCC_Dark.json", "SCC_Light.json"):
        th = json.loads((root / "themes" / f).read_text(encoding="utf-8"))
        hexes = th["dataColors"] + [th[k] for k in ("background", "foreground", "good", "neutral", "bad")]
        assert len(th["dataColors"]) >= 8 and all(re.fullmatch(r"#[0-9A-Fa-f]{6}", x) for x in hexes)
    dax = (root / "measures.dax").read_text(encoding="utf-8")
    assert dax.count("MEASURE _Measures[") == len(powerbi.MEASURES)
    assert "DEFINE" in dax and "EVALUATE" in dax
    assert all(f'"{m}", [{m}]' in dax for m in powerbi.REGISTRY_MAP)
    assert (root / "POWERBI_SETUP.md").read_text(encoding="utf-8").count("DataFolder") >= 2
