"""Tableau package: Hyper extract, a .twb wired to the star-schema CSVs, and a self-contained .twbx.

The workbook is generated as XML from the star-schema manifest:

* one single-table datasource per fact/dimension used, each a federated connection over a ``textscan``
  (CSV) named connection with a relative directory, explicit column metadata and the calculated fields
  that mirror the KPI registry formulas (Health Score, Forecast WMAPE, OTIF %, Cpk gap, DIO, last-mile
  cost per delivery, policy leakage, compliance score, TCO uplift, RAG status);
* worksheets declared as rows / columns / mark / encodings over column instances
  (``[none:x:nk]``, ``[sum:x:qk]``, ``[usr:Calculation_n:qk]``), the same naming Tableau writes;
* two dashboards (Executive War Room, Operations Deep Dive) with tiled zones, and window entries.

``.twbx`` = the .twb with ``directory='Data/data'`` plus the CSVs under ``Data/data/`` in a zip.
The extract is written with tableauhyperapi (``COPY ... FROM csv``) when that package is installed.
"""

from __future__ import annotations

import hashlib
import shutil
import uuid
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

WORKBOOK = "Supply_Chain_Command_Center"
REMOTE_TYPE = {"string": "129", "integer": "20", "real": "5", "date": "7"}
DIM_INTS = {
    "step",
    "rank",
    "week_idx",
    "year",
    "quarter",
    "month",
    "week_of_year",
    "output_no",
    "seq",
    "is_history",
    "is_forecast",
    "headline",
    "higher_is_better",
    "bt_flag",
    "bt_censored",
    "existing",
    "price_rank",
    "tco_rank",
    "crit",
    "subst",
}

# caption, formula, datatype, aggregated (measure) or row-level (dimension)
CALCS: dict[str, list[tuple[str, str, str, bool]]] = {
    "fact_health": [
        ("Health Score (Plan)", "SUM([score_plan]*[weight]) / SUM([weight])", "real", True),
        ("Health Score (Today)", "SUM([score_today]*[weight]) / SUM([weight])", "real", True),
        ("Health Uplift", "(SUM([score_plan]*[weight]) - SUM([score_today]*[weight])) / SUM([weight])", "real", True),
    ],
    "fact_demand": [
        (
            "Forecast WMAPE (SKU-week)",
            "SUM(IF [bt_flag]=1 AND [bt_censored]=0 THEN ABS([bt_actual]-[bt_ensemble]) END)\n"
            "/ SUM(IF [bt_flag]=1 AND [bt_censored]=0 THEN [bt_actual] END)",
            "real",
            True,
        ),
        (
            "Planner WMAPE (SKU-week)",
            "SUM(IF [bt_flag]=1 AND [bt_censored]=0 THEN ABS([bt_actual]-[bt_planner]) END)\n"
            "/ SUM(IF [bt_flag]=1 AND [bt_censored]=0 THEN [bt_actual] END)",
            "real",
            True,
        ),
        ("Units (actual or forecast)", "SUM(IF [is_forecast]=1 THEN [forecast] ELSE [sales] END)", "real", True),
        ("Series", 'IF [is_forecast]=1 THEN "Forecast (ensemble)" ELSE "Actual sales" END', "string", False),
    ],
    "fact_customer_order": [("OTIF %", "AVG([otif_flag])", "real", True)],
    "fact_process_capability": [("Avg Cpk", "AVG([cpk])", "real", True), ("Cpk Gap to 1.33", "1.33 - AVG([cpk])", "real", True)],
    "fact_inventory_policy": [
        ("DIO (optimized)", "SUM([avg_inv_opt_value]) / (SUM([cogs_week]) / 7)", "real", True),
        ("DIO (current)", "SUM([on_hand_value]) / (SUM([cogs_week]) / 7)", "real", True),
        ("Fill Rate (revenue-weighted)", "SUM([fill_rate_opt]*[revenue_week]) / SUM([revenue_week])", "real", True),
        ("Working Capital Release (INR Cr)", "(SUM([on_hand_value]) - SUM([avg_inv_opt_value])) / 10000000", "real", True),
    ],
    "fact_logistics_plan": [("Last-mile Cost per Delivery", "SUM([total_cost]) / SUM([orders])", "real", True)],
    "fact_purchase_order": [
        ("Policy Leakage (INR Cr)", "SUM([leakage_inr]) / 10000000", "real", True),
        ("Compliance Score", "100 * (1 - SUM([po_value]*[severity]) / SUM([po_value]))", "real", True),
    ],
    "fact_supplier_tco": [("TCO Uplift %", "SUM([tco]*[annual_spend_inr]) / SUM([price]*[annual_spend_inr]) - 1", "real", True)],
    "fact_kpi": [
        (
            "RAG Status",
            'IF ISNULL([target]) THEN "Neutral"\nELSEIF ([higher_is_better]=1 AND [value]>=[target]) OR '
            '([higher_is_better]=0 AND [value]<=[target]) THEN "Green"\nELSEIF ABS([value]-[target]) <= 0.1*ABS([target]) '
            'THEN "Amber"\nELSE "Red" END',
            "string",
            False,
        )
    ],
    "fact_alerts": [("Impact (INR Cr)", "SUM([impact_inr]) / 10000000", "real", True)],
}


@dataclass
class Shelf:
    """A field on a shelf: base column (``agg`` = none/sum/avg) or calculated field (``calc`` caption)."""

    column: str = ""
    agg: str = "none"
    calc: str = ""
    continuous: bool = False


@dataclass
class Sheet:
    name: str
    table: str
    rows: list[Shelf]
    cols: list[Shelf]
    mark: str = "Bar"
    color: Shelf | None = None
    text: Shelf | None = None
    size: Shelf | None = None
    detail: list[Shelf] = field(default_factory=list)
    filter_member: tuple[str, str] | None = None  # (dimension column, member value) inclusive filter
    caption: str = ""


SHEETS: list[Sheet] = [
    Sheet(
        "Health Score (Plan)",
        "fact_health",
        [],
        [],
        "Text",
        text=Shelf(calc="Health Score (Plan)"),
        caption="Weighted cross-module Health Score once the plan is executed (0-100).",
    ),
    Sheet(
        "Health Score (Today)",
        "fact_health",
        [],
        [],
        "Text",
        text=Shelf(calc="Health Score (Today)"),
        caption="Same weights on today's as-is / current-practice values.",
    ),
    Sheet(
        "Health by Module",
        "fact_health",
        [Shelf("module_label")],
        [Shelf("score_plan", "sum")],
        "Bar",
        color=Shelf("score_today", "sum"),
        text=Shelf("score_plan", "sum"),
        caption="Domain score after the plan (bar) coloured by today's score.",
    ),
    Sheet(
        "KPI Scorecard",
        "fact_kpi",
        [Shelf("module_id"), Shelf("label")],
        [],
        "Text",
        color=Shelf(calc="RAG Status"),
        text=Shelf("value", "sum"),
        filter_member=("headline", "1"),
        caption="Headline KPI per module with RAG status from the registry targets.",
    ),
    Sheet(
        "Top Alerts",
        "fact_alerts",
        [Shelf("rank"), Shelf("title")],
        [Shelf(calc="Impact (INR Cr)")],
        "Bar",
        color=Shelf("severity"),
        caption="Business-impact alerts ranked by expected annual INR impact.",
    ),
    Sheet(
        "Forecast vs Actual",
        "fact_demand",
        [Shelf(calc="Units (actual or forecast)")],
        [Shelf("week_start", continuous=True)],
        "Line",
        color=Shelf(calc="Series"),
        caption="104 weeks of sales and the 12-week ensemble forecast (all SKUs).",
    ),
    Sheet(
        "Forecast Accuracy",
        "fact_demand",
        [],
        [],
        "Text",
        text=Shelf(calc="Forecast WMAPE (SKU-week)"),
        detail=[Shelf(calc="Planner WMAPE (SKU-week)")],
        caption="Backtest WMAPE, ensemble vs planner (Oct-Dec 2025 incl. Diwali).",
    ),
    Sheet(
        "Kraljic Matrix",
        "fact_kraljic",
        [Shelf("profit_impact", "avg")],
        [Shelf("supply_risk", "avg")],
        "Circle",
        color=Shelf("quadrant"),
        size=Shelf("annual_spend", "sum"),
        detail=[Shelf("category")],
        caption="Supply risk (with live supplier-risk feed) x profit impact.",
    ),
    Sheet(
        "Defect Pareto",
        "fact_defect_pareto",
        [Shelf("cost_inr", "sum")],
        [Shelf("defect_type")],
        "Bar",
        color=Shelf("vital_few", "sum"),
        caption="Cost-weighted defect Pareto (12 months).",
    ),
    Sheet(
        "Cpk by Step",
        "fact_process_capability",
        [Shelf("step_name")],
        [Shelf("cpk", "avg")],
        "Bar",
        color=Shelf(calc="Cpk Gap to 1.33"),
        caption="Within-subgroup Cpk per step, coloured by gap to 1.33.",
    ),
    Sheet(
        "Supplier Failure Risk",
        "fact_supplier_risk",
        [Shelf("supplier_name")],
        [Shelf("p_fail", "sum")],
        "Bar",
        color=Shelf("band"),
        caption="XGBoost 60-180 day failure probability per supplier.",
    ),
    Sheet(
        "TCO Uplift by Category",
        "fact_supplier_tco",
        [Shelf("category_id")],
        [Shelf(calc="TCO Uplift %")],
        "Bar",
        caption="Spend-weighted TCO above purchase price.",
    ),
    Sheet(
        "Compliance by Department",
        "fact_purchase_order",
        [Shelf("department")],
        [Shelf(calc="Compliance Score")],
        "Bar",
        color=Shelf(calc="Policy Leakage (INR Cr)"),
        caption="Value-weighted policy compliance score, coloured by leakage.",
    ),
    Sheet(
        "DIO by Family",
        "fact_inventory_policy",
        [Shelf("family")],
        [Shelf(calc="DIO (optimized)")],
        "Bar",
        color=Shelf(calc="DIO (current)"),
        caption="Days of inventory under the optimized policy vs today.",
    ),
    Sheet(
        "Last-mile Cost per Delivery",
        "fact_logistics_plan",
        [Shelf("plan")],
        [Shelf(calc="Last-mile Cost per Delivery")],
        "Bar",
        caption="OR-Tools CVRPTW vs beat-planning baseline (representative day).",
    ),
    Sheet("OTIF by Channel", "fact_customer_order", [Shelf("channel")], [Shelf(calc="OTIF %")], "Bar", caption="Customer OTIF 2025 by channel."),
]
DASHBOARDS: dict[str, list[list[str]]] = {  # rows of tiles
    "Executive War Room": [
        ["Health Score (Plan)", "Health Score (Today)", "Forecast Accuracy"],
        ["Health by Module", "KPI Scorecard"],
        ["Top Alerts", "Kraljic Matrix"],
    ],
    "Operations Deep Dive": [
        ["Forecast vs Actual", "Cpk by Step"],
        ["Supplier Failure Risk", "TCO Uplift by Category", "Compliance by Department"],
        ["DIO by Family", "Last-mile Cost per Delivery", "OTIF by Channel", "Defect Pareto"],
    ],
}


def _hid(text: str, n: int) -> str:
    return hashlib.sha1(text.encode()).hexdigest()[:n]


def _uuid(text: str) -> str:
    return "{" + str(uuid.UUID(hashlib.md5(text.encode()).hexdigest())).upper() + "}"


def ds_name(table: str) -> str:
    return "federated." + _hid("ds" + table, 28)


def calc_name(table: str, caption: str) -> str:
    return f"Calculation_{int(_hid(table + caption, 12), 16) % 10**16:016d}"


class _DS:
    """Column metadata for one datasource (table)."""

    def __init__(self, table: str, meta: dict[str, Any]):
        self.table, self.meta = table, meta
        self.types = {c["name"]: c["type"] for c in meta["columns"]}
        self.calcs = {cap: (calc_name(table, cap), f, dt, agg) for cap, f, dt, agg in CALCS.get(table, [])}

    def role(self, col: str) -> tuple[str, str]:
        ty = self.types[col]
        if ty == "string":
            return "dimension", "nominal"
        if ty == "date":
            return "dimension", "ordinal"
        if ty == "integer" and col in DIM_INTS:
            return "dimension", "ordinal"
        return "measure", "quantitative"

    def instance(self, sh: Shelf) -> tuple[str, str, str, str]:
        """(instance name, base column ref, derivation, type) for a shelf field."""
        if sh.calc:
            name, _f, dt, agg = self.calcs[sh.calc]
            if agg:
                return f"[usr:{name}:qk]", f"[{name}]", "User", "quantitative"
            return f"[none:{name}:nk]", f"[{name}]", "None", "nominal"
        role, typ = self.role(sh.column)
        if sh.agg != "none":
            return f"[{sh.agg}:{sh.column}:qk]", f"[{sh.column}]", sh.agg.capitalize(), "quantitative"
        if sh.continuous:
            return f"[none:{sh.column}:qk]", f"[{sh.column}]", "None", "quantitative"
        suffix = "nk" if typ == "nominal" else "ok"
        return f"[none:{sh.column}:{suffix}]", f"[{sh.column}]", "None", typ


def _datasource(parent: ET.Element, table: str, meta: dict[str, Any], directory: str, ds: _DS) -> None:
    name = ds_name(table)
    d = ET.SubElement(parent, "datasource", caption=table, inline="true", name=name, version="18.1")
    conn = ET.SubElement(d, "connection", {"class": "federated"})
    ncs = ET.SubElement(conn, "named-connections")
    tsname = "textscan." + _hid("ts" + table, 28)
    nc = ET.SubElement(ncs, "named-connection", caption=table, name=tsname)
    ET.SubElement(nc, "connection", {"class": "textscan", "directory": directory, "filename": meta["file"], "password": "", "server": ""})
    rel = ET.SubElement(conn, "relation", connection=tsname, name=meta["file"], table=f"[{table}#csv]", type="table")
    cols = ET.SubElement(rel, "columns", {"character-set": "UTF-8", "header": "yes", "locale": "en_US", "separator": ","})
    for i, c in enumerate(meta["columns"]):
        ET.SubElement(cols, "column", datatype=c["type"], name=c["name"], ordinal=str(i))
    mr = ET.SubElement(conn, "metadata-records")
    for i, c in enumerate(meta["columns"]):
        rec = ET.SubElement(mr, "metadata-record", {"class": "column"})
        for tag, val in (
            ("remote-name", c["name"]),
            ("remote-type", REMOTE_TYPE[c["type"]]),
            ("local-name", f"[{c['name']}]"),
            ("parent-name", f"[{meta['file']}]"),
            ("remote-alias", c["name"]),
            ("ordinal", str(i)),
            ("local-type", c["type"]),
            ("aggregation", "Count" if c["type"] in ("string", "date") else "Sum"),
            ("contains-null", "true"),
        ):
            ET.SubElement(rec, tag).text = val
    ET.SubElement(d, "aliases", enabled="yes")
    for c in meta["columns"]:
        role, typ = ds.role(c["name"])
        ET.SubElement(d, "column", caption=c["name"].replace("_", " ").title(), datatype=c["type"], name=f"[{c['name']}]", role=role, type=typ)
    for cap, (cname, formula, dt, agg) in ds.calcs.items():
        col = ET.SubElement(
            d,
            "column",
            caption=cap,
            datatype=dt,
            name=f"[{cname}]",
            role="measure" if agg else "dimension",
            type="quantitative" if agg else "nominal",
        )
        ET.SubElement(col, "calculation", {"class": "tableau", "formula": formula})
    ET.SubElement(d, "layout", {"dim-ordering": "alphabetic", "measure-ordering": "alphabetic", "show-structure": "true"})


def _worksheet(parent: ET.Element, sh: Sheet, ds: _DS) -> None:
    name = ds_name(sh.table)
    w = ET.SubElement(parent, "worksheet", name=sh.name)
    if sh.caption:
        lt = ET.SubElement(w, "layout-options")
        title = ET.SubElement(lt, "title")
        ft = ET.SubElement(title, "formatted-text")
        ET.SubElement(ft, "run", bold="true").text = sh.name
        ET.SubElement(ft, "run").text = "\u00c6\n"  # Tableau encodes a line break in formatted text as AE + newline
        ET.SubElement(ft, "run", fontsize="9").text = sh.caption
    tbl = ET.SubElement(w, "table")
    view = ET.SubElement(tbl, "view")
    dss = ET.SubElement(view, "datasources")
    ET.SubElement(dss, "datasource", caption=sh.table, name=name)
    deps = ET.SubElement(view, "datasource-dependencies", datasource=name)
    shelves = [*sh.rows, *sh.cols, *(x for x in (sh.color, sh.text, sh.size) if x), *sh.detail]
    if sh.filter_member:
        shelves.append(Shelf(sh.filter_member[0]))
    seen_cols, seen_inst = set(), set()
    for x in shelves:
        inst, base, deriv, typ = ds.instance(x)
        if base not in seen_cols:
            seen_cols.add(base)
            if x.calc:
                cname, formula, dt, agg = ds.calcs[x.calc]
                col = ET.SubElement(
                    deps,
                    "column",
                    caption=x.calc,
                    datatype=dt,
                    name=base,
                    role="measure" if agg else "dimension",
                    type="quantitative" if agg else "nominal",
                )
                ET.SubElement(col, "calculation", {"class": "tableau", "formula": formula})
            else:
                role, ctype = ds.role(x.column)
                ET.SubElement(deps, "column", datatype=ds.types[x.column], name=base, role=role, type=ctype)
        if inst not in seen_inst:
            seen_inst.add(inst)
            ET.SubElement(deps, "column-instance", column=base, derivation=deriv, name=inst, pivot="key", type=typ)
    if sh.filter_member:
        col, member = sh.filter_member
        inst = ds.instance(Shelf(col))[0]
        flt = ET.SubElement(view, "filter", {"class": "categorical", "column": f"[{name}].{inst}"})
        ET.SubElement(
            flt,
            "groupfilter",
            {
                "function": "member",
                "level": inst,
                "member": member,
                "user:ui-domain": "database",
                "user:ui-enumeration": "inclusive",
                "user:ui-marker": "enumerate",
            },
        )
    ET.SubElement(view, "aggregation", value="true")
    ET.SubElement(tbl, "style")
    panes = ET.SubElement(tbl, "panes")
    pane = ET.SubElement(panes, "pane", {"selection-relaxation-option": "selection-relaxation-allow"})
    pv = ET.SubElement(pane, "view")
    ET.SubElement(pv, "breakdown", value="auto")
    ET.SubElement(pane, "mark", {"class": sh.mark})
    enc_items = [("color", sh.color), ("text", sh.text), ("size", sh.size)] + [("lod", d) for d in sh.detail]
    if any(e for _, e in enc_items):
        enc = ET.SubElement(pane, "encodings")
        for tag, x in enc_items:
            if x:
                ET.SubElement(enc, tag, column=f"[{name}].{ds.instance(x)[0]}")
    ET.SubElement(tbl, "rows").text = " / ".join(f"[{name}].{ds.instance(x)[0]}" for x in sh.rows) if sh.rows else ""
    ET.SubElement(tbl, "cols").text = " / ".join(f"[{name}].{ds.instance(x)[0]}" for x in sh.cols) if sh.cols else ""
    ET.SubElement(w, "simple-id", uuid=_uuid("ws" + sh.name))


def _dashboard(parent: ET.Element, title: str, grid: list[list[str]], zid: list[int]) -> None:
    d = ET.SubElement(parent, "dashboard", name=title)
    ET.SubElement(d, "style")
    ET.SubElement(d, "size", maxheight="900", maxwidth="1600", minheight="900", minwidth="1600")
    zones = ET.SubElement(d, "zones")
    zid[0] += 1
    root = ET.SubElement(zones, "zone", h="100000", id=str(zid[0]), w="100000", x="0", y="0", **{"type-v2": "layout-basic"})
    zid[0] += 1
    head = ET.SubElement(root, "zone", h="6000", id=str(zid[0]), w="100000", x="0", y="0", **{"type-v2": "text"})
    ft = ET.SubElement(head, "formatted-text")
    ET.SubElement(ft, "run", bold="true", fontsize="18").text = f"Supply Chain Command Center - {title}"
    ET.SubElement(ft, "run", fontsize="10").text = "  |  Bharat Auto Components Ltd (synthetic data)  |  Kushagra Kartikey"
    top, height = 6000, (100000 - 6000) // len(grid)
    for r, row in enumerate(grid):
        width = 100000 // len(row)
        for c, sheet in enumerate(row):
            zid[0] += 1
            ET.SubElement(root, "zone", h=str(height), id=str(zid[0]), name=sheet, w=str(width), x=str(c * width), y=str(top + r * height))
    ET.SubElement(d, "simple-id", uuid=_uuid("db" + title))


def _windows(parent: ET.Element) -> None:
    wins = ET.SubElement(parent, "windows", {"source-height": "30"})
    for title, grid in DASHBOARDS.items():
        w = ET.SubElement(wins, "window", {"class": "dashboard", "maximized": "true" if title == "Executive War Room" else "false", "name": title})
        vps = ET.SubElement(w, "viewpoints")
        for row in grid:
            for sheet in row:
                ET.SubElement(vps, "viewpoint", name=sheet)
        ET.SubElement(w, "active", id="-1")
        ET.SubElement(w, "simple-id", uuid=_uuid("win" + title))
    for sh in SHEETS:
        w = ET.SubElement(wins, "window", {"class": "worksheet", "name": sh.name})
        cards = ET.SubElement(w, "cards")
        left = ET.SubElement(cards, "edge", name="left")
        strip = ET.SubElement(left, "strip", size="160")
        for c in ("pages", "filters", "marks"):
            ET.SubElement(strip, "card", type=c)
        topedge = ET.SubElement(cards, "edge", name="top")
        for c in ("columns", "rows", "title"):
            s = ET.SubElement(topedge, "strip", size="2147483647")
            ET.SubElement(s, "card", type=c)
        ET.SubElement(w, "simple-id", uuid=_uuid("winws" + sh.name))


def build_twb(manifest: dict[str, Any], directory: str) -> ET.ElementTree:
    root = ET.Element(
        "workbook",
        {
            "original-version": "18.1",
            "source-build": "2023.3.0 (20233.23.1017.0948)",
            "source-platform": "win",
            "version": "18.1",
            "xmlns:user": "http://www.tableausoftware.com/xml/user",
        },
    )
    prefs = ET.SubElement(root, "preferences")
    ET.SubElement(prefs, "preference", name="ui.encoding.shelf.height", value="24")
    ET.SubElement(prefs, "preference", name="ui.shelf.height", value="26")
    tables = sorted({s.table for s in SHEETS})
    dss = {t: _DS(t, manifest["tables"][t]) for t in tables}
    xds = ET.SubElement(root, "datasources")
    for t in tables:
        _datasource(xds, t, manifest["tables"][t], directory, dss[t])
    xws = ET.SubElement(root, "worksheets")
    for sh in SHEETS:
        _worksheet(xws, sh, dss[sh.table])
    xdb = ET.SubElement(root, "dashboards")
    zid = [0]
    for title, grid in DASHBOARDS.items():
        _dashboard(xdb, title, grid, zid)
    _windows(root)
    ET.indent(root, space="  ")
    return ET.ElementTree(root)


def write_twb(manifest: dict[str, Any], path: Path, directory: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    build_twb(manifest, directory).write(path, encoding="utf-8", xml_declaration=True)
    return path


def write_twbx(manifest: dict[str, Any], data_dir: Path, path: Path) -> Path:
    tmp = path.with_suffix(".twb.tmp")
    write_twb(manifest, tmp, "Data/data")
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.write(tmp, f"{WORKBOOK}.twb")
        for meta in manifest["tables"].values():
            z.write(data_dir / meta["file"], f"Data/data/{meta['file']}")
    tmp.unlink()
    return path


def write_hyper(manifest: dict[str, Any], data_dir: Path, path: Path) -> dict[str, int] | None:
    """Load every star table into one .hyper (schema "Extract"). Returns row counts, or None if unavailable."""
    try:
        from tableauhyperapi import Connection, CreateMode, HyperProcess, SqlType, TableDefinition, TableName, Telemetry, escape_string_literal
    except ImportError:
        return None
    sql = {"string": SqlType.text(), "integer": SqlType.big_int(), "real": SqlType.double(), "date": SqlType.date()}
    path.parent.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    with (
        HyperProcess(Telemetry.DO_NOT_SEND_USAGE_DATA_TO_TABLEAU, parameters={"log_config": ""}) as hp,
        Connection(hp.endpoint, str(path), CreateMode.CREATE_AND_REPLACE) as con,
    ):
        con.catalog.create_schema_if_not_exists("Extract")
        for name, meta in manifest["tables"].items():
            tdef = TableDefinition(TableName("Extract", name), [TableDefinition.Column(c["name"], sql[c["type"]]) for c in meta["columns"]])
            con.catalog.create_table(tdef)
            src = escape_string_literal(str((data_dir / meta["file"]).resolve()))
            counts[name] = con.execute_command(f"COPY {tdef.table_name} FROM {src} WITH (format csv, NULL '', delimiter ',', header)")
    return counts


def export(manifest: dict[str, Any], data_dir: Path, out_dir: Path) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    twb = write_twb(manifest, out_dir / f"{WORKBOOK}.twb", "../data")
    twbx = write_twbx(manifest, data_dir, out_dir / f"{WORKBOOK}.twbx")
    counts = write_hyper(manifest, data_dir, out_dir / f"{WORKBOOK}.hyper")
    for junk in out_dir.glob("hyperd*.log"):
        junk.unlink()
    shutil.rmtree(out_dir / "logs", ignore_errors=True)
    return {
        "twb": twb,
        "twbx": twbx,
        "hyper": (out_dir / f"{WORKBOOK}.hyper") if counts else None,
        "hyper_rows": counts,
        "worksheets": len(SHEETS),
        "dashboards": len(DASHBOARDS),
        "calculated_fields": sum(len(v) for v in CALCS.values()),
    }
