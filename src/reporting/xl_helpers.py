"""openpyxl helpers implementing the portfolio workbook design language.

Same conventions as logistics-and-network-design/src/logistics/reporting/xl_helpers.py: ink title band,
teal section rules, mist KPI cards with an accent edge, Arial throughout, blue font for editable inputs,
black for formulas, green for cross-sheet links. Charts are native Excel charts.
"""

from __future__ import annotations

from typing import Any

from openpyxl.chart import BarChart, LineChart, RadarChart, Reference
from openpyxl.chart.label import DataLabelList
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.drawing.line import LineProperties
from openpyxl.formatting.rule import CellIsRule, ColorScaleRule, DataBarRule, FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from src.shared.style import FONT_EXCEL, PALETTE, RAG

F = FONT_EXCEL
INK, TEAL, SLATE, MARIGOLD, SIGNAL, LEAF, MIST, RULE = (PALETTE[k] for k in ("ink", "teal", "slate", "marigold", "signal", "leaf", "mist", "rule"))
BLUE_INPUT, GREEN_LINK, INPUT_FILL = "0000FF", "008000", "FFF6CC"
THIN = Side(style="thin", color=RULE)
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
FMT = {
    "inr": '"₹"#,##0;("₹"#,##0);"-"',
    "cr": '"₹"#,##0.00" Cr";("₹"#,##0.00" Cr");"-"',
    "lakh": '"₹"#,##0.0" L"',
    "pct": "0.0%",
    "pct0": "0%",
    "int": "#,##0",
    "dec1": "#,##0.0",
    "dec2": "#,##0.00",
    "dec3": "0.000",
    "x": '0.0"x"',
    "days": '0.0" d"',
    "score": "0.0",
    "date": "yyyy-mm-dd",
    "min": '#,##0" min"',
}
UNIT_FMT = {
    "%": "pct",
    "INR Cr": "cr",
    "INR Lakh": "lakh",
    "INR": "inr",
    "days": "dec1",
    "count": "int",
    "x": "dec1",
    "score": "dec1",
    "weeks": "int",
    "min": "int",
    "": "dec2",
}


def font(size: float = 10, bold: bool = False, color: str = "000000", italic: bool = False) -> Font:
    return Font(name=F, size=size, bold=bold, color=color, italic=italic)


def fill(hex_color: str) -> PatternFill:
    return PatternFill("solid", start_color=hex_color, end_color=hex_color)


def setup(ws: Worksheet, widths: dict[str, float], tab_color: str = TEAL, landscape: bool = True) -> None:
    ws.sheet_view.showGridLines = False
    ws.sheet_properties.tabColor = tab_color
    for col, w in widths.items():
        ws.column_dimensions[col].width = w
    ws.page_setup.orientation = "landscape" if landscape else "portrait"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_options.horizontalCentered = True
    ws.page_margins.left = ws.page_margins.right = 0.4
    ws.page_margins.top = ws.page_margins.bottom = 0.5


def title_band(ws: Worksheet, title: str, subtitle: str, last_col: str = "R") -> None:
    ws.merge_cells(f"A1:{last_col}1")
    ws.merge_cells(f"A2:{last_col}2")
    ws["A1"] = title
    ws["A2"] = subtitle
    ws["A1"].font = font(16, True, "FFFFFF")
    ws["A2"].font = font(9.5, False, "DCE3EC")
    for r in (1, 2):
        ws[f"A{r}"].fill = fill(INK)
        ws[f"A{r}"].alignment = Alignment(vertical="center", indent=1)
    ws.row_dimensions[1].height = 30
    ws.row_dimensions[2].height = 18


def section(ws: Worksheet, cell: str, text: str, span: int = 6) -> None:
    c = ws[cell]
    c.value = text
    c.font = font(11, True, INK)
    col, row = c.column, c.row
    for k in range(span):
        ws.cell(row=row, column=col + k).border = Border(bottom=Side(style="medium", color=TEAL))


def header(ws: Worksheet, row: int, col: int, labels: list[str], color: str = INK) -> None:
    for k, lab in enumerate(labels):
        c = ws.cell(row=row, column=col + k, value=lab)
        c.font = font(9, True, "FFFFFF")
        c.fill = fill(color)
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = BOX
    ws.row_dimensions[row].height = 30


def put(
    ws: Worksheet, row: int, col: int, value: Any, fmt: str | None = None, kind: str = "data", bold: bool = False, align: str | None = None
) -> None:
    """kind: data (black), input (blue on cream), formula (black), link (green)."""
    c = ws.cell(row=row, column=col, value=value)
    color = {"input": BLUE_INPUT, "link": GREEN_LINK}.get(kind, "000000")
    c.font = font(9.5, bold, color)
    if kind == "input":
        c.fill = fill(INPUT_FILL)
    if fmt:
        c.number_format = FMT.get(fmt, fmt)
    c.border = BOX
    if align:
        c.alignment = Alignment(horizontal=align, vertical="center")


def card(
    ws: Worksheet, top: int, left: int, label: str, value_formula: str, fmt: str, sub_formula: str | None, accent: str = TEAL, width_cols: int = 2
) -> None:
    """KPI card: label row, big value row, delta/sub row, mist fill with an accent left edge."""
    for r in range(top, top + 3):
        for k in range(width_cols):
            c = ws.cell(row=r, column=left + k)
            c.fill = fill(MIST)
            c.border = Border(left=Side(style="thick", color=accent) if k == 0 else None)
    ws.merge_cells(start_row=top, start_column=left, end_row=top, end_column=left + width_cols - 1)
    ws.merge_cells(start_row=top + 1, start_column=left, end_row=top + 1, end_column=left + width_cols - 1)
    ws.merge_cells(start_row=top + 2, start_column=left, end_row=top + 2, end_column=left + width_cols - 1)
    a = ws.cell(row=top, column=left, value=label)
    a.font = font(8.5, True, SLATE)
    a.alignment = Alignment(indent=1, vertical="bottom", wrap_text=True)
    b = ws.cell(row=top + 1, column=left, value=value_formula)
    b.font = font(18, True, INK)
    b.number_format = FMT.get(fmt, fmt)
    b.alignment = Alignment(indent=1, vertical="center")
    if sub_formula:
        s = ws.cell(row=top + 2, column=left, value=sub_formula)
        s.font = font(8.5, False, SLATE)
        s.alignment = Alignment(indent=1, vertical="top")
    ws.row_dimensions[top].height = 24
    ws.row_dimensions[top + 1].height = 30


def rag_rules(ws: Worksheet, rng: str) -> None:
    """Text status 'G'/'A'/'R' (or Green/Amber/Red) coloured as RAG badges."""
    first = rng.split(":")[0].replace("$", "")
    for key, color, bg in (("G", RAG["green"], "E5F2EA"), ("A", RAG["amber"], "FCF1D9"), ("R", RAG["red"], "F8E1DF")):
        ws.conditional_formatting.add(
            rng, FormulaRule(formula=[f'LEFT({first},1)="{key}"'], fill=fill(bg), font=Font(name=F, bold=True, color=color))
        )


def score_rules(ws: Worksheet, rng: str) -> None:
    ws.conditional_formatting.add(
        rng, CellIsRule(operator="greaterThanOrEqual", formula=["75"], fill=fill("E5F2EA"), font=Font(name=F, bold=True, color=RAG["green"]))
    )
    ws.conditional_formatting.add(
        rng, CellIsRule(operator="between", formula=["55", "74.9999"], fill=fill("FCF1D9"), font=Font(name=F, bold=True, color="9A6A00"))
    )
    ws.conditional_formatting.add(
        rng, CellIsRule(operator="lessThan", formula=["55"], fill=fill("F8E1DF"), font=Font(name=F, bold=True, color=RAG["red"]))
    )


def databar(ws: Worksheet, rng: str, color: str = TEAL) -> None:
    ws.conditional_formatting.add(rng, DataBarRule(start_type="min", end_type="max", color=color, showValue=True))


def heat(ws: Worksheet, rng: str, reverse: bool = False) -> None:
    lo, hi = (RAG["green"], RAG["red"]) if reverse else (RAG["red"], RAG["green"])
    ws.conditional_formatting.add(
        rng,
        ColorScaleRule(
            start_type="min",
            start_color="F8E1DF" if not reverse else "E5F2EA",
            mid_type="percentile",
            mid_value=50,
            mid_color="FCF1D9",
            end_type="max",
            end_color="E5F2EA" if not reverse else "F8E1DF",
        ),
    )
    del lo, hi


def _finish(ch, title: str, y_fmt: str | None, x_title: str | None, y_title: str | None, legend: bool) -> None:
    ch.title = title
    ch.roundedCorners = False
    ch.style = 10
    if ch.title is not None:
        ch.title.overlay = False
    if legend:
        ch.legend.position = "b"
        ch.legend.overlay = False
    else:
        ch.legend = None
    if hasattr(ch, "x_axis"):
        ch.x_axis.delete = False
        ch.y_axis.delete = False
        ch.y_axis.majorGridlines.spPr = GraphicalProperties(ln=LineProperties(solidFill=RULE))
        if y_fmt:
            ch.y_axis.numFmt = FMT.get(y_fmt, y_fmt)
            ch.y_axis.number_format = FMT.get(y_fmt, y_fmt)
        if x_title:
            ch.x_axis.title = x_title
            ch.x_axis.title.overlay = False
        if y_title:
            ch.y_axis.title = y_title
            ch.y_axis.title.overlay = False


def color_series(s, hex_color: str | None, line: bool = False, width: int = 22000, dash: str | None = None, no_fill: bool = False) -> None:
    if no_fill:
        s.graphicalProperties.noFill = True
        s.graphicalProperties.line.noFill = True
        return
    if hex_color is None:
        return
    if line:
        s.graphicalProperties.line.solidFill = hex_color
        s.graphicalProperties.line.width = width
        if dash:
            s.graphicalProperties.line.dashStyle = dash
        s.smooth = False
    else:
        s.graphicalProperties.solidFill = hex_color
        s.graphicalProperties.line.solidFill = hex_color


def bar_chart(
    ws: Worksheet,
    anchor: str,
    title: str,
    cats: Reference,
    series: list[tuple[Reference, str, str | None]],
    horizontal: bool = False,
    stacked: bool = False,
    y_fmt: str | None = None,
    w: float = 16,
    h: float = 7.5,
    legend: bool = True,
    labels: bool = False,
    gap: int = 60,
    x_title: str | None = None,
    y_title: str | None = None,
) -> BarChart:
    ch = BarChart()
    ch.type = "bar" if horizontal else "col"
    ch.grouping = "stacked" if stacked else "clustered"
    if stacked:
        ch.overlap = 100
    ch.gapWidth = gap
    for ref, name, color in series:
        ch.add_data(ref, titles_from_data=False)
        s = ch.series[-1]
        from openpyxl.chart.series import SeriesLabel

        s.tx = SeriesLabel(v=name)
        color_series(s, color, no_fill=(color == "none"))
    ch.set_categories(cats)
    if labels:
        ch.dataLabels = DataLabelList()
        ch.dataLabels.showVal = True
        ch.dataLabels.showSerName = False
        ch.dataLabels.showCatName = False
        ch.dataLabels.showLegendKey = False
        ch.dataLabels.showPercent = False
        if y_fmt:
            ch.dataLabels.numFmt = FMT.get(y_fmt, y_fmt)
    _finish(ch, title, y_fmt, x_title, y_title, legend)
    ch.width, ch.height = w, h
    ws.add_chart(ch, anchor)
    return ch


def line_chart(
    ws: Worksheet,
    anchor: str,
    title: str,
    cats: Reference,
    series: list[tuple[Reference, str, str, str | None]],
    y_fmt: str | None = None,
    w: float = 16,
    h: float = 7.5,
    y_min: float | None = None,
    y_max: float | None = None,
) -> LineChart:
    ch = LineChart()
    from openpyxl.chart.series import SeriesLabel

    for ref, name, color, dash in series:
        ch.add_data(ref, titles_from_data=False)
        s = ch.series[-1]
        s.tx = SeriesLabel(v=name)
        color_series(s, color, line=True, dash=dash)
        s.marker.symbol = "circle" if dash is None else "none"
        if dash is None:
            s.marker.size = 5
            s.marker.graphicalProperties.solidFill = color
            s.marker.graphicalProperties.line.solidFill = color
    ch.set_categories(cats)
    _finish(ch, title, y_fmt, None, None, True)
    if y_min is not None:
        ch.y_axis.scaling.min = y_min
    if y_max is not None:
        ch.y_axis.scaling.max = y_max
    ch.width, ch.height = w, h
    ws.add_chart(ch, anchor)
    return ch


def pareto_chart(ws: Worksheet, anchor: str, title: str, cats: Reference, bars: Reference, cum: Reference, w: float = 16, h: float = 7.5):
    from openpyxl.chart.series import SeriesLabel

    b = BarChart()
    b.add_data(bars, titles_from_data=False)
    b.series[0].tx = SeriesLabel(v="Cost of poor quality (INR, 12 months)")
    color_series(b.series[0], TEAL)
    b.set_categories(cats)
    b.gapWidth = 40
    _finish(b, title, "inr", None, None, True)
    ln = LineChart()
    ln.add_data(cum, titles_from_data=False)
    ln.series[0].tx = SeriesLabel(v="Cumulative share")
    color_series(ln.series[0], MARIGOLD, line=True)
    ln.series[0].marker.symbol = "circle"
    ln.y_axis.axId = 200
    ln.y_axis.crosses = "max"
    ln.y_axis.numFmt = "0%"
    ln.y_axis.scaling.max = 1
    ln.y_axis.scaling.min = 0
    ln.y_axis.delete = False
    ln.y_axis.majorGridlines = None
    b += ln
    b.width, b.height = w, h
    ws.add_chart(b, anchor)
    return b


def radar_chart(ws: Worksheet, anchor: str, title: str, cats: Reference, series: list[tuple[Reference, str, str]], w: float = 11, h: float = 7.5):
    from openpyxl.chart.series import SeriesLabel

    ch = RadarChart()
    ch.type = "marker"
    for ref, name, color in series:
        ch.add_data(ref, titles_from_data=False)
        s = ch.series[-1]
        s.tx = SeriesLabel(v=name)
        color_series(s, color, line=True, width=28000)
    ch.set_categories(cats)
    ch.title = title
    ch.roundedCorners = False
    ch.title.overlay = False
    ch.legend.position = "b"
    ch.legend.overlay = False
    ch.y_axis.delete = False
    ch.x_axis.delete = False
    ch.y_axis.scaling.min = 0
    ch.y_axis.scaling.max = 100
    ch.width, ch.height = w, h
    ws.add_chart(ch, anchor)
    return ch


def col(n: int) -> str:
    return get_column_letter(n)
