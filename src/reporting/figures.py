"""Plotly figure library shared by the static GitHub Pages dashboard and the local Dash app.

Every figure is built once in Python from the RunState; the static site renders the same figure JSON
(payload.json) with plotly.js and Dash renders it with dcc.Graph, so the two can never disagree.
Design rules (dataviz skill): validated dark palette in fixed order, one y-axis per chart, thin marks,
recessive grid, legends for >= 2 series, direct labels where few, hover on every mark.
"""

from __future__ import annotations

from typing import Any

import networkx as nx
import numpy as np
import pandas as pd
import plotly.graph_objects as go

from src.shared.style import DARK, MODULE_COLORS, MODULE_LABELS, SERIES_DARK, STATUS, rgba

C = [f"#{c}" for c in SERIES_DARK]
TXT, MUTED, GRID = f"#{DARK['text']}", f"#{DARK['muted']}", "rgba(148,163,184,0.12)"
GOOD, WARN, SERIOUS, CRIT = (f"#{STATUS[k]}" for k in ("good", "warning", "serious", "critical"))
NEUTRAL = "#64748B"
FONT = "IBM Plex Sans, Segoe UI, Roboto, sans-serif"
MOD = {m: f"#{c}" for m, c in MODULE_COLORS.items()}


def base_layout(height: int = 340, **kw: Any) -> dict[str, Any]:
    lay = {
        "height": height,
        "margin": {"l": 56, "r": 18, "t": 34, "b": 44},
        "paper_bgcolor": "rgba(0,0,0,0)",
        "plot_bgcolor": "rgba(0,0,0,0)",
        "font": {"family": FONT, "color": TXT, "size": 12},
        "colorway": C,
        "hoverlabel": {"bgcolor": "#141D30", "bordercolor": "#2A3550", "font": {"family": FONT, "color": TXT, "size": 12}},
        "legend": {"orientation": "h", "y": 1.12, "x": 0, "font": {"color": MUTED, "size": 11}, "bgcolor": "rgba(0,0,0,0)"},
        "xaxis": {
            "gridcolor": GRID,
            "zerolinecolor": GRID,
            "linecolor": "rgba(148,163,184,0.25)",
            "tickfont": {"color": MUTED},
            "title": {"font": {"color": MUTED, "size": 11}},
        },
        "yaxis": {
            "gridcolor": GRID,
            "zerolinecolor": GRID,
            "linecolor": "rgba(148,163,184,0.25)",
            "tickfont": {"color": MUTED},
            "title": {"font": {"color": MUTED, "size": 11}},
        },
        "hovermode": "closest",
    }
    for k, v in kw.items():
        if isinstance(v, dict) and isinstance(lay.get(k), dict):
            lay[k] = {**lay[k], **v}
        else:
            lay[k] = v
    return lay


def _strip(d: dict[str, Any]) -> dict[str, Any]:
    """Drop plotly.py's default (light) template: the dark styling is fully specified in base_layout."""
    d.get("layout", {}).pop("template", None)
    return d


def fig(data: list, **layout: Any) -> dict[str, Any]:
    f = go.Figure(data=data)
    f.update_layout(**base_layout(**layout))
    return _strip(f.to_plotly_json())


def _r(x, d: int = 4):
    return np.round(np.asarray(x, dtype=float), d)


# ============================================================================== war room
def domain_dumbbell(health: dict) -> dict:
    mods = ["sourcing", "planning", "process", "procurement", "inventory", "logistics"]
    labels = [MODULE_LABELS[m] for m in mods][::-1]
    today = [health["domain_today"][m] for m in mods][::-1]
    plan = [health["domain_plan"][m] for m in mods][::-1]
    lines = []
    for lab, a, b in zip(labels, today, plan, strict=True):
        lines.append(
            go.Scatter(x=[a, b], y=[lab, lab], mode="lines", line={"color": "rgba(148,163,184,0.35)", "width": 3}, hoverinfo="skip", showlegend=False)
        )
    return fig(
        [
            *lines,
            go.Scatter(
                x=_r(today, 1),
                y=labels,
                mode="markers+text",
                name="Today",
                marker={"size": 13, "color": NEUTRAL, "line": {"width": 2, "color": "#0E1524"}},
                text=[f"{v:.0f}" for v in today],
                textposition="middle left",
                textfont={"color": MUTED, "size": 11},
                hovertemplate="%{y}<br>Today: %{x:.1f}<extra></extra>",
            ),
            go.Scatter(
                x=_r(plan, 1),
                y=labels,
                mode="markers+text",
                name="Plan executed",
                marker={"size": 13, "color": C[0], "line": {"width": 2, "color": "#0E1524"}},
                text=[f"{v:.0f}" for v in plan],
                textposition="middle right",
                textfont={"color": TXT, "size": 11},
                hovertemplate="%{y}<br>Plan executed: %{x:.1f}<extra></extra>",
            ),
        ],
        height=300,
        xaxis={"range": [-5, 108], "title": {"text": "Domain health score (0-100)"}, "dtick": 25},
        margin={"l": 130, "r": 20, "t": 30, "b": 40},
    )


def sankey(flows: pd.DataFrame) -> dict:
    """Cross-module flow map. Procurement runs twice (before inventory, then auditing inventory's auto-POs),
    so its second phase is a node of its own: the feedback loop reads left to right instead of as a cycle."""
    mods = ["planning", "process", "logistics", "procurement", "inventory", "sourcing", "audit"]
    idx = {m: i for i, m in enumerate(mods)}
    labels = [MODULE_LABELS[m] for m in mods[:-1]] + ["PO policy audit"]
    colors = [MOD[m] for m in mods[:-1]] + [MOD["procurement"]]
    tgt = ["audit" if (s_ == "inventory" and t == "procurement") else t for s_, t in zip(flows.source, flows.target, strict=True)]
    v = flows.value_inr / 1e7
    return fig(
        [
            go.Sankey(
                arrangement="snap",
                node={
                    "label": labels,
                    "color": colors,
                    # fixed columns: sources | procurement | inventory | sourcing + audit, audit below sourcing so labels never collide
                    "x": [0.001, 0.001, 0.001, 0.32, 0.62, 0.999, 0.999],
                    "y": [0.80, 0.10, 0.35, 0.30, 0.62, 0.22, 0.88],
                    "pad": 22,
                    "thickness": 16,
                    "line": {"color": "#0E1524", "width": 1},
                    "hovertemplate": "%{label}<br>INR %{value:.1f} Cr carried<extra></extra>",
                },
                link={
                    "source": [idx[s_] for s_ in flows.source],
                    "target": [idx[t] for t in tgt],
                    "value": _r(np.maximum(v, 0.05), 3),
                    "color": [rgba(MODULE_COLORS[s_], 0.35) for s_ in flows.source],
                    "customdata": [[i, d, f"{x:,.2f}"] for i, d, x in zip(flows.interface, flows.detail, v, strict=True)],
                    "hovertemplate": "<b>%{customdata[0]}</b><br>INR %{customdata[2]} Cr<br>%{customdata[1]}<extra></extra>",
                },
                textfont={"color": TXT, "size": 12, "family": FONT},
            )
        ],
        height=380,
        margin={"l": 8, "r": 8, "t": 10, "b": 10},
    )


# ============================================================================== sourcing
QUAD = {"Strategic": C[3], "Leverage": C[0], "Bottleneck": C[1], "Non-critical": NEUTRAL}


def kraljic(kj: pd.DataFrame) -> dict:
    size = 14 + 46 * np.sqrt(kj.annual_spend / kj.annual_spend.max())
    shapes = [
        {"type": "rect", "x0": x0, "x1": x1, "y0": y0, "y1": y1, "fillcolor": c, "opacity": 0.06, "line": {"width": 0}, "layer": "below"}
        for (x0, x1, y0, y1, c) in (
            (0, 50, 50, 100, QUAD["Bottleneck"]),
            (50, 100, 50, 100, QUAD["Strategic"]),
            (0, 50, 0, 50, QUAD["Non-critical"]),
            (50, 100, 0, 50, QUAD["Leverage"]),
        )
    ]
    shapes += [
        {"type": "line", "x0": 50, "x1": 50, "y0": 0, "y1": 100, "line": {"color": "rgba(148,163,184,0.35)", "dash": "dot"}},
        {"type": "line", "x0": 0, "x1": 100, "y0": 50, "y1": 50, "line": {"color": "rgba(148,163,184,0.35)", "dash": "dot"}},
    ]
    ann = [
        {"x": x, "y": y, "text": t, "showarrow": False, "font": {"color": MUTED, "size": 11}, "xanchor": a}
        for x, y, t, a in (
            (2, 98, "BOTTLENECK", "left"),
            (98, 98, "STRATEGIC", "right"),
            (2, 2, "NON-CRITICAL", "left"),
            (98, 2, "LEVERAGE", "right"),
        )
    ]
    moved = kj[kj.moved_by_risk_feed]
    for r in moved.itertuples():
        ann.append(
            {
                "x": r.profit_impact,
                "y": r.supply_risk,
                "ax": r.profit_impact,
                "ay": r.supply_risk_static,
                "xref": "x",
                "yref": "y",
                "axref": "x",
                "ayref": "y",
                "showarrow": True,
                "arrowhead": 3,
                "arrowsize": 1.1,
                "arrowwidth": 1.5,
                "arrowcolor": WARN,
                "text": "",
            }
        )
    traces = []
    for q, col in QUAD.items():
        d = kj[kj.quadrant == q]
        traces.append(
            go.Scatter(
                x=_r(d.profit_impact, 1),
                y=_r(d.supply_risk, 1),
                mode="markers+text",
                name=q,
                text=d.category,
                textposition="top center",
                textfont={"size": 10, "color": MUTED},
                marker={"size": _r(size[d.index], 1), "color": col, "opacity": 0.85, "line": {"width": 2, "color": "#0E1524"}},
                customdata=np.column_stack([d.annual_spend / 1e7, d.hhi, d.p_fail_w * 100, d.quadrant_static, d.strategy]),
                hovertemplate=(
                    "<b>%{text}</b><br>Profit impact %{x:.0f} | Supply risk %{y:.0f}<br>Spend INR %{customdata[0]:.1f} Cr | "
                    "HHI %{customdata[1]:.2f}<br>Spend-wtd failure prob. %{customdata[2]:.1f}%<br>Static quadrant: %{customdata[3]}"
                    "<br>%{customdata[4]}<extra></extra>"
                ),
            )
        )
    return fig(
        traces,
        height=460,
        shapes=shapes,
        annotations=ann,
        xaxis={"range": [0, 100], "title": {"text": "Profit impact (percentile score)"}},
        yaxis={"range": [0, 100], "title": {"text": "Supply risk (with live Output 4 failure probability)"}},
    )


def spend_treemap(cube: pd.DataFrame, cats: pd.DataFrame) -> dict:
    g = cube.groupby(["category_id", "supplier_name"], as_index=False).po_value.sum()
    g = g.merge(cats[["category_id", "category"]], on="category_id")
    cat = g.groupby("category", as_index=False).po_value.sum()
    ids = list(cat.category) + [f"{a}/{b}" for a, b in zip(g.category, g.supplier_name, strict=True)]
    parents = [""] * len(cat) + list(g.category)
    labels = list(cat.category) + list(g.supplier_name)
    values = [0.0] * len(cat) + list(_r(g.po_value / 1e7, 3))  # 'remainder': parents sized by children, immune to rounding
    return fig(
        [
            go.Treemap(
                ids=ids,
                parents=parents,
                labels=labels,
                values=values,
                branchvalues="remainder",
                marker={"colors": [C[0]] * len(cat) + [rgba(SERIES_DARK[0], 0.55)] * len(g), "line": {"color": "#0E1524", "width": 2}},
                hovertemplate="<b>%{label}</b><br>INR %{value:.2f} Cr<br>%{percentParent:.1%} of parent<extra></extra>",
                textfont={"color": TXT},
                tiling={"pad": 2},
            )
        ],
        height=420,
        margin={"l": 4, "r": 4, "t": 4, "b": 4},
    )


def waterfall(labels: list[str], values: list[float], measure: list[str], title_y: str, height: int = 340, fmt: str = ".2f") -> dict:
    running, text = 0.0, []
    for v, m in zip(values, measure, strict=True):
        running = v if m == "absolute" else (running + v if m == "relative" else running)
        text.append(f"{(running if m == 'total' else v):{fmt}}")
    return fig(
        [
            go.Waterfall(
                x=labels,
                y=_r(values, 3),
                measure=measure,
                connector={"line": {"color": "rgba(148,163,184,0.35)", "width": 1}},
                increasing={"marker": {"color": C[0]}},
                decreasing={"marker": {"color": CRIT}},
                totals={"marker": {"color": C[2]}},
                text=text,
                textposition="outside",
                textfont={"color": TXT, "size": 11},
                hovertemplate="%{x}<br>%{y:" + fmt + "}<extra></extra>",
            )
        ],
        height=height,
        showlegend=False,
        yaxis={"title": {"text": title_y}},
        margin={"l": 56, "r": 18, "t": 30, "b": 80},
    )


def contract_pipeline(by_q: pd.DataFrame, pipe: pd.DataFrame) -> dict:
    order = ["Expired"] + sorted([q for q in by_q.expiry_quarter if q != "Expired"])
    d = by_q.set_index("expiry_quarter").reindex(order).fillna(0).reset_index()
    crit = {"Expired": CRIT}
    colors = [crit.get(q, C[1] if q <= "2026-Q1" else C[0]) for q in d.expiry_quarter]
    cnt = pipe.groupby("expiry_quarter").size().reindex(order).fillna(0)
    return fig(
        [
            go.Bar(
                x=d.expiry_quarter,
                y=_r(d.savings_opportunity_inr / 1e7, 3),
                marker={"color": colors, "cornerradius": 4},
                customdata=cnt.values,
                hovertemplate="%{x}<br>Savings opportunity INR %{y:.2f} Cr<br>%{customdata} contracts<extra></extra>",
            )
        ],
        height=320,
        showlegend=False,
        yaxis={"title": {"text": "Savings opportunity (INR Cr)"}},
        xaxis={"title": {"text": "Contract expiry quarter"}},
    )


def leverage(lev: pd.DataFrame) -> dict:
    color = lev.position.map({"Buyer-favourable": C[0], "Balanced": NEUTRAL, "Supplier-favourable": CRIT})
    return fig(
        [
            go.Scatter(
                x=[1, 10], y=[3, 12], mode="lines", line={"color": "rgba(148,163,184,0.3)", "dash": "dot"}, hoverinfo="skip", showlegend=False
            ),
            go.Scatter(
                x=[1, 10], y=[-1, 8], mode="lines", line={"color": "rgba(148,163,184,0.3)", "dash": "dot"}, hoverinfo="skip", showlegend=False
            ),
            go.Scatter(
                x=_r(lev.supplier_leverage, 2),
                y=_r(lev.buyer_leverage, 2),
                mode="markers",
                showlegend=False,
                marker={"size": _r(8 + 22 * np.sqrt(lev.spend / lev.spend.max()), 1), "color": color, "line": {"width": 1.5, "color": "#0E1524"}},
                text=lev.supplier_name,
                customdata=np.column_stack([lev.position, lev.tactic, lev.spend / 1e7, lev.grade.fillna("-")]),
                hovertemplate="<b>%{text}</b> (grade %{customdata[3]})<br>Buyer %{y:.1f} vs supplier %{x:.1f}: %{customdata[0]}<br>"
                "INR %{customdata[2]:.1f} Cr<br>%{customdata[1]}<extra></extra>",
            ),
        ],
        height=380,
        xaxis={"title": {"text": "Supplier leverage (1-10)"}, "range": [0.5, 10.5]},
        yaxis={"title": {"text": "Buyer leverage (1-10)"}, "range": [0.5, 10.5]},
        annotations=[
            {"x": 2.2, "y": 9.6, "text": "Buyer-favourable", "showarrow": False, "font": {"color": C[0], "size": 11}},
            {"x": 8.8, "y": 1.4, "text": "Supplier-favourable", "showarrow": False, "font": {"color": CRIT, "size": 11}},
        ],
    )


# ============================================================================== planning
def forecast(hist: pd.DataFrame, fut: pd.DataFrame, bt: pd.DataFrame, family: str) -> dict:
    h = hist[hist.family == family].sort_values("week_start")
    f = fut[fut.family == family].sort_values("week_start")
    b = bt[bt.family == family].sort_values("week_start")
    x_f = f.week_start.dt.strftime("%Y-%m-%d")
    return fig(
        [
            go.Scatter(
                x=list(x_f) + list(x_f[::-1]),
                y=list(_r(f.hi95, 0)) + list(_r(f.lo95, 0)[::-1]),
                fill="toself",
                name="95% interval",
                fillcolor=rgba(SERIES_DARK[0], 0.10),
                line={"width": 0},
                hoverinfo="skip",
            ),
            go.Scatter(
                x=list(x_f) + list(x_f[::-1]),
                y=list(_r(f.hi80, 0)) + list(_r(f.lo80, 0)[::-1]),
                fill="toself",
                name="80% interval",
                fillcolor=rgba(SERIES_DARK[0], 0.22),
                line={"width": 0},
                hoverinfo="skip",
            ),
            go.Scatter(
                x=h.week_start.dt.strftime("%Y-%m-%d"),
                y=_r(h.sales, 0),
                name="Actual sales",
                mode="lines",
                line={"color": TXT, "width": 1.6},
                hovertemplate="%{x}<br>Actual %{y:,.0f} units<extra></extra>",
            ),
            go.Scatter(
                x=b.week_start.dt.strftime("%Y-%m-%d"),
                y=_r(b.planner, 0),
                name="Planner baseline (backtest)",
                mode="lines",
                line={"color": C[1], "width": 2, "dash": "dot"},
                hovertemplate="%{x}<br>Planner %{y:,.0f}<extra></extra>",
            ),
            go.Scatter(
                x=b.week_start.dt.strftime("%Y-%m-%d"),
                y=_r(b.ensemble, 0),
                name="Ensemble (backtest)",
                mode="lines",
                line={"color": C[2], "width": 2},
                hovertemplate="%{x}<br>Ensemble %{y:,.0f}<extra></extra>",
            ),
            go.Scatter(
                x=x_f,
                y=_r(f.forecast, 0),
                name="Ensemble forecast",
                mode="lines",
                line={"color": C[0], "width": 2.4},
                hovertemplate="%{x}<br>Forecast %{y:,.0f}<extra></extra>",
            ),
        ],
        height=360,
        hovermode="x unified",
        yaxis={"title": {"text": f"{family}: units per week"}},
        xaxis={"range": ["2025-01-01", f.week_start.max().strftime("%Y-%m-%d")]},
    )


def model_accuracy(acc: pd.DataFrame) -> dict:
    t = acc[acc.window == "test"].copy()
    t["label"] = t.model.str.replace("_", " ").str.title().str.replace("Xgboost", "XGBoost").str.replace("Sba", "SBA")
    return fig(
        [
            go.Bar(
                x=t.label,
                y=_r(t.wmape * 100, 1),
                name="SKU-week WMAPE",
                marker={"color": NEUTRAL, "cornerradius": 4},
                hovertemplate="%{x}<br>SKU-week %{y:.1f}%<extra></extra>",
            ),
            go.Bar(
                x=t.label,
                y=_r(t.family_month_wmape * 100, 1),
                name="Family-month WMAPE",
                marker={"color": C[0], "cornerradius": 4},
                hovertemplate="%{x}<br>Family-month %{y:.1f}%<extra></extra>",
            ),
        ],
        height=320,
        barmode="group",
        bargap=0.3,
        yaxis={"title": {"text": "WMAPE, %"}, "ticksuffix": "%"},
    )


def otif_chart(m: pd.DataFrame) -> dict:
    x = m.month.dt.strftime("%b %Y")
    flag = m[m.flag]
    return fig(
        [
            go.Scatter(
                x=x,
                y=_r(m.otif * 100, 2),
                name="OTIF",
                mode="lines+markers",
                line={"color": C[0], "width": 2},
                marker={"size": 8},
                hovertemplate="%{x}<br>OTIF %{y:.1f}%<extra></extra>",
            ),
            go.Scatter(
                x=x,
                y=_r(m.center * 100, 2),
                name="Centre line",
                mode="lines",
                line={"color": NEUTRAL, "dash": "dash", "width": 1.5},
                hoverinfo="skip",
            ),
            go.Scatter(
                x=x, y=_r(m.lcl_2s * 100, 2), name="2-sigma LCL", mode="lines", line={"color": CRIT, "dash": "dot", "width": 1.5}, hoverinfo="skip"
            ),
            go.Scatter(
                x=x, y=[95] * len(m), name="Target 95%", mode="lines", line={"color": C[1], "dash": "dashdot", "width": 1.5}, hoverinfo="skip"
            ),
            go.Scatter(
                x=flag.month.dt.strftime("%b %Y"),
                y=_r(flag.otif * 100, 2),
                name="Below LCL",
                mode="markers",
                marker={"size": 13, "color": CRIT, "symbol": "x"},
                hovertemplate="%{x}<br>Below 2-sigma LCL: %{y:.1f}%<extra></extra>",
            ),
        ],
        height=320,
        yaxis={"title": {"text": "On time in full, %"}, "ticksuffix": "%"},
    )


# ============================================================================== process
def spc(ch: pd.DataFrame, step: int, name: str) -> dict:
    d = ch[ch.step == step].reset_index(drop=True)
    x = (d.date.dt.strftime("%d %b") + " " + d["shift"]).tolist()
    v = d[d.violation != ""]
    c, u, lo = float(d.center.iloc[0]), float(d.ucl.iloc[0]), float(d.lcl.iloc[0])
    return fig(
        [
            go.Scatter(
                x=x,
                y=_r(d.xbar),
                name="Subgroup mean (n=5)",
                mode="lines+markers",
                line={"color": C[2], "width": 1.4},
                marker={"size": 5},
                hovertemplate="%{x}<br>X-bar %{y:.4f}<extra></extra>",
            ),
            go.Scatter(
                x=[x[0], x[-1]],
                y=[u, u],
                name="UCL / LCL (3-sigma)",
                mode="lines",
                line={"color": CRIT, "dash": "dash", "width": 1.4},
                hoverinfo="skip",
            ),
            go.Scatter(
                x=[x[0], x[-1]], y=[lo, lo], mode="lines", showlegend=False, line={"color": CRIT, "dash": "dash", "width": 1.4}, hoverinfo="skip"
            ),
            go.Scatter(x=[x[0], x[-1]], y=[c, c], name="Centre", mode="lines", line={"color": NEUTRAL, "width": 1.2}, hoverinfo="skip"),
            go.Scatter(
                x=[x[i] for i in v.index],
                y=_r(v.xbar),
                name="Western Electric violation",
                mode="markers",
                marker={"size": 11, "color": WARN, "symbol": "diamond", "line": {"width": 1.5, "color": "#0E1524"}},
                customdata=v.violation,
                hovertemplate="%{x}<br>X-bar %{y:.4f}<br>Rules: %{customdata}<extra></extra>",
            ),
        ],
        height=340,
        xaxis={"showgrid": False, "nticks": 12},
        yaxis={"title": {"text": name}},
    )


def cusum(cu: pd.DataFrame) -> dict:
    x = (cu.date.dt.strftime("%d %b") + " " + cu["shift"]).tolist()
    return fig(
        [
            go.Scatter(x=x, y=_r(cu.cusum_pos, 2), name="CUSUM+ (upward drift)", mode="lines", line={"color": C[1], "width": 2}),
            go.Scatter(x=x, y=_r(cu.cusum_neg, 2), name="CUSUM-", mode="lines", line={"color": C[2], "width": 2}),
            go.Scatter(
                x=[x[0], x[-1]], y=[5, 5], name="Decision interval h = 5", mode="lines", line={"color": CRIT, "dash": "dash"}, hoverinfo="skip"
            ),
        ],
        height=300,
        hovermode="x unified",
        xaxis={"showgrid": False, "nticks": 10},
        yaxis={"title": {"text": "Cumulative sum (sigma units)"}},
    )


def cpk_steps(cap: pd.DataFrame, proj: pd.DataFrame) -> dict:
    d = cap.merge(proj[["step", "cpk_after"]], on="step")
    lab = [f"{s}. {n}" for s, n in zip(d.step, d.step_name, strict=True)]
    return fig(
        [
            go.Bar(
                y=lab,
                x=_r(d.cpk, 2),
                orientation="h",
                name="Cpk, last 90 days",
                marker={"color": NEUTRAL, "cornerradius": 4},
                hovertemplate="%{y}<br>Cpk %{x:.2f}<extra></extra>",
            ),
            go.Bar(
                y=lab,
                x=_r(d.cpk_after, 2),
                orientation="h",
                name="Projected after improvement",
                marker={"color": C[2], "cornerradius": 4},
                hovertemplate="%{y}<br>Projected %{x:.2f}<extra></extra>",
            ),
        ],
        height=430,
        barmode="group",
        bargap=0.25,
        yaxis={"autorange": "reversed"},
        margin={"l": 190, "r": 18, "t": 34, "b": 44},
        xaxis={"title": {"text": "Cpk"}},
        shapes=[{"type": "line", "x0": 1.33, "x1": 1.33, "y0": -0.5, "y1": 11.5, "line": {"color": GOOD, "dash": "dash", "width": 1.5}}],
        annotations=[{"x": 1.33, "y": -0.9, "text": "Target 1.33", "showarrow": False, "font": {"color": GOOD, "size": 11}}],
    )


def pareto(par: pd.DataFrame) -> dict:
    share = par.cost_inr / par.cost_inr.sum() * 100
    cum = par.cum_share * 100
    col = [C[3] if v else NEUTRAL for v in par.vital_few]
    return fig(
        [
            go.Bar(
                x=par.defect_type,
                y=_r(share, 2),
                name="Share of COPQ",
                marker={"color": col, "cornerradius": 4},
                customdata=_r(par.cost_inr / 1e5, 2),
                hovertemplate="%{x}<br>%{y:.1f}% of COPQ (INR %{customdata:.1f} L)<extra></extra>",
            ),
            go.Scatter(
                x=par.defect_type,
                y=_r(cum, 2),
                name="Cumulative share",
                mode="lines+markers",
                line={"color": C[1], "width": 2},
                marker={"size": 8},
                hovertemplate="%{x}<br>Cumulative %{y:.1f}%<extra></extra>",
            ),
        ],
        height=330,
        yaxis={"title": {"text": "% of cost of poor quality (one axis)"}, "ticksuffix": "%", "range": [0, 105]},
        shapes=[{"type": "line", "xref": "paper", "x0": 0, "x1": 1, "y0": 80, "y1": 80, "line": {"color": "rgba(148,163,184,0.4)", "dash": "dot"}}],
    )


def vsm(v: pd.DataFrame, summ: dict) -> dict:
    states = ["Current state", "Future state"]
    va = [summ["va_min"]] * 2
    nva = [float(v.nva_min.sum()), float(v.nva_min_future.sum())]
    wait = [float(v.wait_min.sum()), float(v.wait_min_future.sum())]
    tr = []
    for name, vals, col in (("Value-added", va, C[0]), ("Non-value-added work", nva, C[1]), ("Waiting (WIP queues)", wait, NEUTRAL)):
        tr.append(
            go.Bar(y=states, x=_r(vals, 1), name=name, orientation="h", marker={"color": col}, hovertemplate=name + ": %{x:.0f} min<extra></extra>")
        )
    ann = [
        {
            "x": summ["lead_time_min_current"],
            "y": "Current state",
            "text": f"  PCE {summ['pce_current']:.0%}",
            "showarrow": False,
            "xanchor": "left",
            "font": {"color": TXT},
        },
        {
            "x": summ["lead_time_min_future"],
            "y": "Future state",
            "text": f"  PCE {summ['pce_future']:.0%}",
            "showarrow": False,
            "xanchor": "left",
            "font": {"color": TXT},
        },
    ]
    return fig(
        tr,
        height=250,
        barmode="stack",
        bargap=0.45,
        annotations=ann,
        xaxis={"title": {"text": "Lead time per unit (minutes)"}},
        margin={"l": 100, "r": 60, "t": 34, "b": 44},
    )


def fmea_matrix(fm: pd.DataFrame) -> dict:
    col = [CRIT if f else NEUTRAL for f in fm.flag]
    return fig(
        [
            go.Scatter(
                x=fm.occurrence,
                y=fm.severity,
                mode="markers+text",
                text=fm.step.astype(str),
                textfont={"color": "#0E1524", "size": 10},
                marker={"size": _r(12 + fm.rpn / 6, 1), "color": col, "opacity": 0.9, "line": {"width": 1.5, "color": "#0E1524"}},
                customdata=np.column_stack([fm.step_name, fm.failure_mode, fm.rpn, fm.detection, fm.rpn_after, fm.recommended_action]),
                hovertemplate="<b>%{customdata[0]}: %{customdata[1]}</b><br>S %{y} x O %{x} x D %{customdata[3]} = RPN %{customdata[2]}"
                "<br>After action: RPN %{customdata[4]}<br>%{customdata[5]}<extra></extra>",
                showlegend=False,
            )
        ],
        height=340,
        xaxis={"title": {"text": "Occurrence (from measured Ppk)"}, "range": [0.5, 10.5], "dtick": 1},
        yaxis={"title": {"text": "Severity"}, "range": [3.5, 10.5], "dtick": 1},
    )


def cpk_heatmap(ms: pd.DataFrame, cap: pd.DataFrame) -> dict:
    p = ms.pivot(index="step", columns="shift", values="cpk")
    names = cap.set_index("step").step_name.reindex(p.index)
    return fig(
        [
            go.Heatmap(
                z=_r(p.values, 2),
                x=[f"Shift {s}" for s in p.columns],
                y=[f"{s}. {n}" for s, n in zip(p.index, names, strict=True)],
                colorscale=[[0, CRIT], [0.5, "#334155"], [1, C[2]]],
                zmid=1.0,
                zmin=0.4,
                zmax=1.6,
                texttemplate="%{z:.2f}",
                textfont={"color": TXT, "size": 11},
                colorbar={"title": {"text": "Cpk"}, "tickfont": {"color": MUTED}},
                hovertemplate="%{y} | %{x}<br>Cpk %{z:.2f}<extra></extra>",
                xgap=2,
                ygap=2,
            )
        ],
        height=430,
        yaxis={"autorange": "reversed"},
        margin={"l": 190, "r": 18, "t": 20, "b": 40},
    )


# ============================================================================== procurement
def shap_waterfall(shap: pd.DataFrame, risk: pd.DataFrame, sid: str, labels: dict[str, str]) -> dict:
    row = shap.set_index("supplier_id").loc[sid]
    feats = [c for c in shap.columns if c not in ("supplier_id", "base_value")]
    vals = row[feats].astype(float).sort_values(key=np.abs, ascending=True)
    r = risk.set_index("supplier_id").loc[sid]
    return fig(
        [
            go.Waterfall(
                orientation="h",
                y=["Base rate (log-odds)"] + [labels[f] for f in vals.index] + ["Prediction"],
                x=_r([float(row.base_value)] + list(vals.values) + [0], 3),
                measure=["absolute"] + ["relative"] * len(vals) + ["total"],
                increasing={"marker": {"color": CRIT}},
                decreasing={"marker": {"color": C[0]}},
                totals={"marker": {"color": C[2]}},
                connector={"line": {"color": "rgba(148,163,184,0.3)"}},
                hovertemplate="%{y}<br>%{x:+.3f} log-odds<extra></extra>",
            )
        ],
        height=420,
        showlegend=False,
        margin={"l": 190, "r": 18, "t": 40, "b": 40},
        title={"text": f"{r.supplier_name}: P(failure 60-180 d) = {r.p_fail:.0%}", "font": {"size": 13, "color": TXT}, "x": 0.01},
        xaxis={"title": {"text": "SHAP contribution (log-odds; red raises risk)"}},
    )


def risk_scatter(risk: pd.DataFrame, spend: pd.Series) -> dict:
    d = risk.assign(spend=risk.supplier_id.map(spend).fillna(0)).dropna(subset=["score"])
    col = d.band.map({"High": CRIT, "Medium": WARN, "Low": NEUTRAL})
    return fig(
        [
            go.Scatter(
                x=_r(d.score, 1),
                y=_r(d.p_fail * 100, 2),
                mode="markers",
                text=d.supplier_name,
                showlegend=False,
                marker={"size": _r(7 + 22 * np.sqrt(d.spend / max(d.spend.max(), 1)), 1), "color": col, "line": {"width": 1.2, "color": "#0E1524"}},
                customdata=np.column_stack([d.grade.fillna("-"), d.band, d.spend / 1e7, d.top_drivers]),
                hovertemplate="<b>%{text}</b><br>Scorecard %{x:.0f} (grade %{customdata[0]})<br>Failure risk %{y:.1f}% (%{customdata[1]})"
                "<br>INR %{customdata[2]:.1f} Cr<br>%{customdata[3]}<extra></extra>",
            )
        ],
        height=360,
        xaxis={"title": {"text": "Quarterly scorecard (0-100)"}},
        yaxis={"title": {"text": "60-180 day failure probability, %"}, "ticksuffix": "%"},
        shapes=[
            {"type": "line", "xref": "paper", "x0": 0, "x1": 1, "y0": 30, "y1": 30, "line": {"color": CRIT, "dash": "dot"}},
            {"type": "line", "xref": "paper", "x0": 0, "x1": 1, "y0": 12, "y1": 12, "line": {"color": WARN, "dash": "dot"}},
        ],
        annotations=[
            {
                "xref": "paper",
                "x": 1,
                "y": 31.5,
                "text": "block auto-POs",
                "showarrow": False,
                "xanchor": "right",
                "font": {"color": CRIT, "size": 10},
            },
            {"xref": "paper", "x": 1, "y": 13.5, "text": "watch list", "showarrow": False, "xanchor": "right", "font": {"color": WARN, "size": 10}},
        ],
    )


def tco_stack(tco: pd.DataFrame, n: int = 15) -> dict:
    d = tco.sort_values("tco_uplift", ascending=False).head(n).iloc[::-1]
    comps = [
        ("freight_duty", "Freight & duty (O6)", C[1]),
        ("quality", "Quality failure (O3)", C[3]),
        ("carrying", "Carrying", C[2]),
        ("risk", "Risk premium (O4)", C[4]),
        ("carbon", "Carbon", C[5]),
    ]
    tr = [
        go.Bar(
            y=d.supplier_name,
            x=_r(d[c] / d.price * 100, 2),
            name=lab,
            orientation="h",
            marker={"color": col},
            hovertemplate="%{y}<br>" + lab + ": %{x:.1f}% of price<extra></extra>",
        )
        for c, lab, col in comps
    ]
    return fig(
        tr,
        height=460,
        barmode="stack",
        bargap=0.3,
        xaxis={"title": {"text": "TCO above purchase price (% of price)"}, "ticksuffix": "%"},
        margin={"l": 230, "r": 18, "t": 40, "b": 44},
    )


def eudr_network(g: nx.DiGraph, chains: pd.DataFrame) -> dict:
    layers: dict[int, list[str]] = {}
    for n, d in g.nodes(data=True):
        layers.setdefault(int(d.get("layer", 0)), []).append(n)
    pos = {}
    for layer, nodes in layers.items():
        nodes = sorted(nodes)
        for i, n in enumerate(nodes):
            pos[n] = (layer, (i + 0.5) / len(nodes))
    ex, ey = [], []
    for a, b in g.edges():
        ex += [pos[a][0], pos[b][0], None]
        ey += [pos[a][1], pos[b][1], None]
    gap = set(chains[chains.gap].chain_id)
    tr = [go.Scatter(x=ex, y=ey, mode="lines", line={"color": "rgba(148,163,184,0.22)", "width": 1}, hoverinfo="skip", showlegend=False)]
    ch = chains.set_index("chain_id")
    for kind, name, col in (("buyer", "BACL (buyer)", TXT), ("tier1", "Tier 1 supplier", C[2]), ("tier2", "Tier 2 processor", C[4])):
        ns = [n for n, d in g.nodes(data=True) if d.get("kind") == kind]
        lab = [g.nodes[n].get("label", n) for n in ns]
        tr.append(
            go.Scatter(
                x=[pos[n][0] for n in ns],
                y=[pos[n][1] for n in ns],
                mode="markers",
                name=name,
                text=lab,
                marker={"size": 16 if kind == "buyer" else 9, "color": col, "line": {"width": 1, "color": "#0E1524"}},
                hovertemplate="%{text}<extra>" + name + "</extra>",
            )
        )
    for ok, name, col in ((True, "Origin plot: compliant", GOOD), (False, "Origin plot: gap", CRIT)):
        ns = [n for n, d in g.nodes(data=True) if d.get("kind") == "origin" and ((n not in gap) == ok)]
        tr.append(
            go.Scatter(
                x=[pos[n][0] for n in ns],
                y=[pos[n][1] for n in ns],
                mode="markers",
                name=name,
                marker={"size": 9, "color": col, "symbol": "circle" if ok else "x", "line": {"width": 1, "color": "#0E1524"}},
                text=[f"{n}: {ch.loc[n, 'commodity']} from {ch.loc[n, 'origin_country']}" for n in ns],
                customdata=[ch.loc[n, "gap_reasons"] or "compliant" for n in ns],
                hovertemplate="%{text}<br>%{customdata}<extra></extra>",
            )
        )
    return fig(
        tr,
        height=480,
        xaxis={"tickvals": [0, 1, 2, 3], "ticktext": ["Buyer", "Tier 1", "Tier 2", "Origin plot"], "showgrid": False, "zeroline": False},
        yaxis={"visible": False},
        margin={"l": 20, "r": 20, "t": 40, "b": 30},
    )


def compliance_buyers(b: pd.DataFrame) -> dict:
    d = b.sort_values("score")
    col = [CRIT if s < 80 else (WARN if s < 90 else GOOD) for s in d.score]
    return fig(
        [
            go.Bar(
                y=d.buyer_name,
                x=_r(d.score, 1),
                orientation="h",
                marker={"color": col, "cornerradius": 4},
                customdata=np.column_stack([d.department, d.leakage_inr / 1e5, d.off_contract_share * 100]),
                hovertemplate="%{y} (%{customdata[0]})<br>Score %{x:.1f}<br>Leakage INR %{customdata[1]:.1f} L<br>Off-contract %{customdata[2]:.0f}% of POs<extra></extra>",
            )
        ],
        height=440,
        showlegend=False,
        xaxis={"title": {"text": "Value-weighted compliance score"}, "range": [0, 100]},
        margin={"l": 140, "r": 18, "t": 20, "b": 44},
        shapes=[{"type": "line", "x0": 90, "x1": 90, "yref": "paper", "y0": 0, "y1": 1, "line": {"color": GOOD, "dash": "dot"}}],
    )


# ============================================================================== inventory
def mc_frontier(mc: pd.DataFrame) -> dict:
    d = mc.sort_values("order")
    cols = [NEUTRAL, C[1], C[0], C[2]]
    tr = [
        go.Scatter(
            x=_r(d.cost_p50 / 1e7, 3),
            y=_r(d.fill_p50 * 100, 3),
            mode="lines",
            line={"color": "rgba(148,163,184,0.35)", "dash": "dot"},
            hoverinfo="skip",
            showlegend=False,
        )
    ]
    for (_, r), col in zip(d.iterrows(), cols, strict=True):
        tr.append(
            go.Scatter(
                x=[r.cost_p50 / 1e7],
                y=[r.fill_p50 * 100],
                mode="markers+text",
                name=r.policy,
                text=[r.policy.split(" (")[0]],
                textposition="top center",
                textfont={"color": MUTED, "size": 11},
                error_y={
                    "type": "data",
                    "symmetric": False,
                    "array": [(r.fill_p90 - r.fill_p50) * 100],
                    "arrayminus": [(r.fill_p50 - r.fill_p10) * 100],
                    "color": col,
                    "thickness": 1.5,
                },
                error_x={
                    "type": "data",
                    "symmetric": False,
                    "array": [(r.cost_p90 - r.cost_p50) / 1e7],
                    "arrayminus": [(r.cost_p50 - r.cost_p10) / 1e7],
                    "color": col,
                    "thickness": 1.5,
                },
                marker={"size": 14, "color": col, "line": {"width": 2, "color": "#0E1524"}},
                hovertemplate=f"<b>{r.policy}</b><br>Fill P10 / P50 / P90: {r.fill_p10:.2%} / {r.fill_p50:.2%} / {r.fill_p90:.2%}"
                f"<br>Annual holding + ordering cost P50: INR {r.cost_p50 / 1e7:.2f} Cr<extra></extra>",
            )
        )
    return fig(
        tr,
        height=380,
        xaxis={"title": {"text": "Annual holding + ordering cost, P50 (INR Cr)"}},
        yaxis={"title": {"text": "Revenue-weighted fill rate, P50 (%)"}, "ticksuffix": "%"},
        showlegend=False,
    )


def abc_xyz(p: pd.DataFrame) -> dict:
    g = p.groupby(["abc", "xyz"]).agg(n=("sku_id", "count"), rev=("revenue_52w", "sum")).reset_index()
    z = g.pivot(index="abc", columns="xyz", values="rev").reindex(index=["A", "B", "C"], columns=["X", "Y", "Z"]).fillna(0) / 1e7
    n = g.pivot(index="abc", columns="xyz", values="n").reindex(index=["A", "B", "C"], columns=["X", "Y", "Z"]).fillna(0)
    txt = [[f"{int(n.iat[i, j])} SKUs<br>INR {z.iat[i, j]:.1f} Cr" for j in range(3)] for i in range(3)]
    return fig(
        [
            go.Heatmap(
                z=_r(z.values, 2),
                x=["X (CV < 0.5)", "Y (0.5-1.0)", "Z (> 1.0)"],
                y=["A (top 70%)", "B (next 20%)", "C (last 10%)"],
                text=txt,
                texttemplate="%{text}",
                textfont={"color": TXT, "size": 12},
                colorscale=[[0, "#111A2C"], [1, C[0]]],
                showscale=False,
                xgap=3,
                ygap=3,
                hovertemplate="%{y} x %{x}<br>%{text}<extra></extra>",
            )
        ],
        height=300,
        yaxis={"autorange": "reversed"},
        margin={"l": 100, "r": 10, "t": 20, "b": 40},
    )


def dio_family(fam: pd.DataFrame) -> dict:
    d = fam.sort_values("dio_current")
    lines = [
        go.Scatter(x=[a, b], y=[f, f], mode="lines", line={"color": "rgba(148,163,184,0.35)", "width": 3}, hoverinfo="skip", showlegend=False)
        for f, a, b in zip(d.family, d.dio_current, d.dio_optimized, strict=True)
    ]
    return fig(
        [
            *lines,
            go.Scatter(
                x=_r(d.dio_current, 1),
                y=d.family,
                mode="markers",
                name="Today",
                marker={"size": 12, "color": NEUTRAL},
                hovertemplate="%{y}<br>DIO today %{x:.0f} days<extra></extra>",
            ),
            go.Scatter(
                x=_r(d.dio_optimized, 1),
                y=d.family,
                mode="markers",
                name="Optimized",
                marker={"size": 12, "color": C[0]},
                hovertemplate="%{y}<br>DIO optimized %{x:.0f} days<extra></extra>",
            ),
        ],
        height=360,
        xaxis={"title": {"text": "Days inventory outstanding"}},
        margin={"l": 120, "r": 18, "t": 34, "b": 44},
    )


def mc_hist(runs: pd.DataFrame) -> dict:
    tr = []
    for name, col in (("Current practice (monthly, 8-week cover)", NEUTRAL), ("Optimized (A99 / B95 / C90)", C[0])):
        d = runs[runs.policy == name]
        tr.append(
            go.Histogram(
                x=_r(d.fill_rate * 100, 3),
                name=name.split(" (")[0],
                marker={"color": col, "line": {"color": "#0E1524", "width": 1}},
                opacity=0.85,
                nbinsx=40,
                hovertemplate="Fill %{x:.2f}%<br>%{y} simulated years<extra></extra>",
            )
        )
    return fig(
        tr,
        height=300,
        barmode="overlay",
        xaxis={"title": {"text": "Revenue-weighted fill rate per simulated year (%)"}, "ticksuffix": "%"},
        yaxis={"title": {"text": "Simulated years"}},
    )


# ============================================================================== logistics
DEPOT_COL = {"DEP-BHW": C[0], "DEP-AND": C[1], "DEP-NVM": C[2]}
# Inline MapLibre style: CARTO dark raster tiles over a solid background. No remote style JSON is fetched, so
# routes and stops still draw if the tile host is unreachable (tiles then simply stay blank).
MAP_STYLE = {
    "version": 8,
    "name": "scc-dark",
    "sources": {
        "carto": {
            "type": "raster",
            "tileSize": 256,
            "attribution": "© OpenStreetMap contributors © CARTO",
            "tiles": [f"https://{h}.basemaps.cartocdn.com/dark_all/{{z}}/{{x}}/{{y}}.png" for h in "abcd"],
        }
    },
    "layers": [
        {"id": "background", "type": "background", "paint": {"background-color": "#0B1428"}},
        {"id": "carto", "type": "raster", "source": "carto", "paint": {"raster-opacity": 0.9}},
    ],
}


def route_map(stops_opt: pd.DataFrame, stops_base: pd.DataFrame, depots: pd.DataFrame) -> dict:
    dep = depots.set_index("depot_id")
    tr = []
    for tag, stops, vis in (("Optimized", stops_opt, True), ("Baseline", stops_base, False)):
        for (d, v), g in stops.groupby(["depot_id", "vehicle_id"]):
            g = g.sort_values("seq")
            lat = [dep.loc[d, "lat"], *g.lat, dep.loc[d, "lat"]]
            lon = [dep.loc[d, "lon"], *g.lon, dep.loc[d, "lon"]]
            tr.append(
                go.Scattermap(
                    lat=_r(lat, 5),
                    lon=_r(lon, 5),
                    mode="lines",
                    line={"width": 2.2 if tag == "Optimized" else 1.6, "color": DEPOT_COL[d] if tag == "Optimized" else "rgba(240,96,93,0.65)"},
                    name=f"{tag}: {v} ({g.vehicle_type.iloc[0]})",
                    legendgroup=tag,
                    showlegend=False,
                    visible=vis,
                    hovertemplate=f"{tag} route {v}<br>{g.vehicle_type.iloc[0]}, {len(g)} stops, {g.weight_kg.sum():.0f} kg<extra></extra>",
                    meta=tag,
                )
            )
        tr.append(
            go.Scattermap(
                lat=_r(stops.lat, 5),
                lon=_r(stops.lon, 5),
                mode="markers",
                name=f"{tag} stops",
                visible=vis,
                meta=tag,
                marker={"size": 6, "color": [CRIT if not o else ("#E6ECF5" if tag == "Optimized" else "#94A3B8") for o in stops.on_time]},
                text=stops.order_id,
                customdata=np.column_stack(
                    [stops.vehicle_id, stops.arrive_min // 60, stops.arrive_min % 60, stops.tw_start // 60, stops.tw_end // 60]
                ),
                hovertemplate="%{text} on %{customdata[0]}<br>Arrives %{customdata[1]:02d}:%{customdata[2]:02.0f}"
                "<br>Window %{customdata[3]:02d}:00-%{customdata[4]:02d}:00<extra></extra>",
                showlegend=False,
            )
        )
    for _, d in depots.iterrows():
        tr.append(
            go.Scattermap(
                lat=[d.lat],
                lon=[d.lon],
                mode="markers",
                text=[d.depot_name],
                marker={"size": 18, "color": DEPOT_COL[d.depot_id]},
                name=d.depot_name,
                hovertemplate="%{text}<extra></extra>",
                showlegend=True,
                meta="Depots",
            )
        )
    f = go.Figure(data=tr)
    f.update_layout(
        **base_layout(
            height=560,
            margin={"l": 0, "r": 0, "t": 0, "b": 0},
            legend={"y": 0.98, "x": 0.01, "orientation": "v", "bgcolor": "rgba(14,21,36,0.75)", "font": {"color": TXT}},
        ),
        map={"style": MAP_STYLE, "center": {"lat": 19.11, "lon": 72.94}, "zoom": 9.7},
    )
    return _strip(f.to_plotly_json())


def fleet_curve(fc: pd.DataFrame, fleet_size: int) -> dict:
    return fig(
        [
            go.Scatter(
                x=fc.multiplier,
                y=fc.vehicles,
                mode="lines+markers+text",
                name="Vehicles needed",
                line={"color": C[0], "width": 2.4},
                marker={"size": 9},
                text=[f"{int(v)}" for v in fc.vehicles],
                textposition="top left",
                textfont={"color": TXT},
                customdata=np.column_stack([fc.on_time_rate * 100, fc.orders]),
                hovertemplate="Demand x%{x}<br>%{y} vehicles for %{customdata[1]} orders<br>On time %{customdata[0]:.1f}%<extra></extra>",
            ),
            go.Scatter(
                x=[fc.multiplier.min(), fc.multiplier.max()],
                y=[fleet_size, fleet_size],
                mode="lines",
                name=f"Fleet today ({fleet_size})",
                line={"color": C[1], "dash": "dash"},
                hoverinfo="skip",
            ),
        ],
        height=320,
        xaxis={"title": {"text": "Demand multiplier (1.0 = representative day; 2.0 ~ Diwali peak)"}},
        yaxis={"title": {"text": "Vehicles (CVRPTW minimum)"}},
    )


def fleet_cost(fc: pd.DataFrame) -> dict:
    return fig(
        [
            go.Bar(
                x=[f"x{m}" for m in fc.multiplier],
                y=_r(fc.cost_per_delivery, 1),
                marker={"color": C[2], "cornerradius": 4},
                text=[f"INR {v:.0f}" for v in fc.cost_per_delivery],
                textposition="outside",
                textfont={"color": TXT},
                hovertemplate="Demand %{x}<br>INR %{y:.0f} per delivery<extra></extra>",
            )
        ],
        height=320,
        showlegend=False,
        yaxis={"title": {"text": "Cost per delivery (INR)"}},
        xaxis={"title": {"text": "Demand multiplier"}},
    )


def network_map(scen: pd.DataFrame, sites: pd.DataFrame, depots: pd.DataFrame, points: pd.DataFrame) -> dict:
    tr = [
        go.Scattermap(
            lat=points.lat,
            lon=points.lon,
            mode="markers",
            marker={"size": 4, "color": "rgba(148,163,184,0.55)"},
            name="Delivery points",
            hoverinfo="skip",
        )
    ]
    cand = sites[~sites.existing]
    tr.append(
        go.Scattermap(
            lat=cand.lat,
            lon=cand.lon,
            mode="markers",
            text=cand.site_name,
            marker={"size": 10, "color": C[4]},
            name="Candidate MFC sites",
            hovertemplate="%{text} (candidate)<extra></extra>",
        )
    )
    ex = depots
    tr.append(
        go.Scattermap(
            lat=ex.lat,
            lon=ex.lon,
            mode="markers",
            text=ex.depot_name,
            marker={"size": 15, "color": C[0]},
            name="Existing DC / MFC / hub",
            hovertemplate="%{text}<extra></extra>",
        )
    )
    f = go.Figure(data=tr)
    f.update_layout(
        **base_layout(
            height=470,
            margin={"l": 0, "r": 0, "t": 0, "b": 0},
            legend={"orientation": "h", "y": 0.99, "yanchor": "top", "x": 0.01, "bgcolor": "rgba(14,21,36,0.75)"},
        ),
        map={"style": MAP_STYLE, "center": {"lat": 19.09, "lon": 72.965}, "zoom": 9.15},  # frames every point and all three sites
    )
    return _strip(f.to_plotly_json())


def elbow(scen: pd.DataFrame) -> dict:
    d = scen[~scen.is_current].sort_values("p")
    cur = scen[scen.is_current].iloc[0]
    return fig(
        [
            go.Scatter(
                x=d.p,
                y=_r(d.avg_km, 2),
                mode="lines+markers",
                name="Demand-weighted distance (km)",
                line={"color": C[0], "width": 2.4},
                marker={"size": 9},
                customdata=np.column_stack([d.sites, d.sla * 100]),
                hovertemplate="p = %{x}<br>%{y:.1f} km avg<br>%{customdata[1]:.0f}% within 2 h<br>%{customdata[0]}<extra></extra>",
            ),
            go.Scatter(
                x=[2],
                y=[cur.avg_km],
                mode="markers",
                name="Current network",
                marker={"size": 13, "color": C[1], "symbol": "diamond"},
                hovertemplate=f"Current network<br>{cur.avg_km:.1f} km avg, {cur.sla:.0%} within 2 h<extra></extra>",
            ),
        ],
        height=300,
        xaxis={"title": {"text": "Forward sites (p)"}, "dtick": 1},
        yaxis={"title": {"text": "Average km to customer"}},
    )


def dc_sim(dc: pd.DataFrame) -> dict:
    d = dc.copy()
    lab = [f"{s}<br>({int(a)} pick / {int(b)} pack)" for s, a, b in zip(d.scenario, d.pickers, d.packers, strict=True)]
    return fig(
        [
            go.Bar(
                x=lab,
                y=_r(d.p50, 1),
                name="P50 cycle time",
                marker={"color": C[2], "cornerradius": 4},
                hovertemplate="%{x}<br>P50 %{y:.0f} min<extra></extra>",
            ),
            go.Bar(
                x=lab,
                y=_r(d.p95, 1),
                name="P95 cycle time",
                marker={"color": C[1], "cornerradius": 4},
                hovertemplate="%{x}<br>P95 %{y:.0f} min<extra></extra>",
            ),
        ],
        height=330,
        barmode="group",
        bargap=0.35,
        yaxis={"title": {"text": "Order-to-dispatch minutes"}},
        shapes=[{"type": "line", "xref": "paper", "x0": 0, "x1": 1, "y0": 120, "y1": 120, "line": {"color": GOOD, "dash": "dash"}}],
        annotations=[
            {"xref": "paper", "x": 1, "y": 128, "text": "2-hour promise", "showarrow": False, "xanchor": "right", "font": {"color": GOOD, "size": 11}}
        ],
    )
