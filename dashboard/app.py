"""Local Dash Command Center (http://localhost:8050).

Renders the same figure payload as the GitHub Pages site (docs/data/payload.json) with the same stylesheet,
but the what-if, NPV and selector callbacks run server-side in Python: the Scenario Lab calls
src.command_center.scenario.compute directly. Run:  python -m dashboard.app  (or run_demo.py --open-dashboard).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from dash import Dash, Input, Output, dcc, html

from src.command_center.scenario import compute
from src.logistics.network import npv
from src.shared.config import ROOT

PAYLOAD = ROOT / "docs" / "data" / "payload.json"
WEB_ASSETS = ROOT / "dashboard" / "web" / "assets"
ORDER = ["sourcing", "planning", "process", "procurement", "inventory", "logistics"]
GRAPH_CFG = {"displaylogo": False, "responsive": True, "displayModeBar": "hover"}
PANELS = {  # module -> [(css width, title, figure id or selector key, height)]
    "sourcing": [
        ("w7", "Kraljic matrix with the live supplier-risk feed", "kraljic", 460),
        ("w5", "Where the addressable savings come from", "savings_waterfall", 340),
        ("w5", "Contract renewal pipeline", "contract_pipeline", 320),
        ("w7", "Negotiation leverage, top 30 suppliers", "leverage", 380),
        ("w12", "Spend cube: category to supplier", "spend_treemap", 420),
    ],
    "planning": [
        ("w12", "Forecast vs actual by product family", "@forecast", 360),
        ("w6", "Accuracy by model, test window", "model_accuracy", 320),
        ("w6", "Consensus plan bridge", "consensus_waterfall", 340),
        ("w7", "Customer OTIF control chart", "otif", 320),
    ],
    "process": [
        ("w8", "SPC X-bar chart, last 60 days", "@spc", 340),
        ("w4", "CUSUM, harness crimp (Machine 5)", "cusum", 300),
        ("w6", "Capability by step", "cpk_steps", 430),
        ("w6", "Cpk heatmap: step by shift", "cpk_heatmap", 430),
        ("w6", "Defect Pareto", "pareto", 330),
        ("w6", "FMEA risk matrix", "fmea", 340),
        ("w12", "Value stream: current vs future state", "vsm", 250),
    ],
    "procurement": [
        ("w6", "Why is this supplier at risk? (SHAP)", "@shap", 420),
        ("w6", "Failure risk vs scorecard", "risk_scatter", 360),
        ("w7", "Hidden cost above purchase price", "tco_stack", 460),
        ("w5", "PO policy compliance by buyer", "compliance_buyers", 440),
        ("w12", "EUDR / HREDD traceability network", "eudr_network", 480),
    ],
    "inventory": [
        ("w6", "Monte Carlo cost-service frontier", "mc_frontier", 380),
        ("w6", "Fill rate per simulated year", "mc_hist", 300),
        ("w5", "ABC-XYZ segmentation", "abc_xyz", 300),
        ("w7", "DIO by family: today vs optimized", "dio_family", 360),
    ],
    "logistics": [
        ("w12", "Mumbai last-mile routes (optimized plan)", "route_map", 560),
        ("w6", "Fleet sizing curve", "fleet_curve", 320),
        ("w6", "Cost per delivery by demand level", "fleet_cost", 320),
        ("w6", "DC dispatch simulation (SimPy)", "dc_sim", 330),
        ("w6", "p-median elbow", "elbow", 300),
        ("w12", "p-median network NPV calculator", "@npv", 320),
    ],
}


def load_payload(path: Path = PAYLOAD) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"{path} not found: run `python run_demo.py --modules all --export-reports` first")
    return json.loads(path.read_text(encoding="utf-8"))


def _fmt(k: dict, v: float | None) -> str:
    if v is None:
        return "-"
    u = k["unit"]
    if u == "%":
        return f"{v * 100:.1f}%"
    if u == "INR Cr":
        return f"₹{v:,.2f} Cr"
    if u == "INR":
        return f"₹{v:,.0f}"
    if u in ("count", "weeks", "min"):
        return f"{v:,.0f}"
    if u == "days":
        return f"{v:.1f} d"
    return f"{v:,.2f}"


def kpi_strip(p: dict, m: str) -> html.Div:
    ks = [p["headline"][m], *p["supporting"][m]]
    cells = []
    for i, k in enumerate(ks):
        delta = ""
        if k.get("prior") is not None:
            d = k["value"] - k["prior"]
            delta = (
                f"{'▲' if d >= 0 else '▼'} {abs(d) * 100:.1f} pts {k['prior_label']}"
                if k["unit"] == "%"
                else f"{'▲' if d >= 0 else '▼'} {_fmt(k, abs(d))} {k['prior_label']}"
            )
        status = {"green": "✓ On target", "amber": "! Near target", "red": "✕ Off target", "neutral": "- No target"}[k["status"]]
        cells.append(
            html.Div(
                [
                    html.Div(k["label"], className="l"),
                    html.Div(_fmt(k, k["value"]), className="v"),
                    html.Div([html.Span(status, className=f"pill {k['status']}")], className="c"),
                    html.Div(delta, className="c"),
                ],
                className="kpi" + (" head" if i == 0 else ""),
            )
        )
    return html.Div(cells, className="kpis")


def graph(p: dict, fid: str, height: int, gid: str | None = None) -> dcc.Graph:
    f = p["figures"][fid]
    return dcc.Graph(id=gid or f"g-{fid}", figure=f, config=GRAPH_CFG, style={"minHeight": f"{height}px"})


def panel(cls: str, title: str, *children) -> html.Div:
    return html.Div([html.H2(title), *children], className=f"panel {cls}")


def module_view(p: dict, m: str) -> html.Div:
    items = []
    for cls, title, fid, height in PANELS[m]:
        if fid == "@forecast":
            fams = p["selectors"]["families"]
            items.append(
                panel(
                    cls,
                    title,
                    dcc.Dropdown(fams, fams[0], id="sel-family", clearable=False, className="dd"),
                    graph(p, f"forecast:{fams[0]}", height, "g-forecast"),
                )
            )
        elif fid == "@spc":
            st = p["selectors"]["steps"]
            items.append(
                panel(
                    cls,
                    title,
                    dcc.Dropdown(
                        [{"label": s["label"], "value": s["step"]} for s in st], st[0]["step"], id="sel-step", clearable=False, className="dd"
                    ),
                    graph(p, f"spc:{st[0]['step']}", height, "g-spc"),
                )
            )
        elif fid == "@shap":
            ss = p["selectors"]["shap_suppliers"]
            items.append(
                panel(
                    cls,
                    title,
                    dcc.Dropdown([{"label": s["label"], "value": s["id"]} for s in ss], ss[0]["id"], id="sel-shap", clearable=False, className="dd"),
                    graph(p, f"shap:{ss[0]['id']}", height, "g-shap"),
                )
            )
        elif fid == "@npv":
            items.append(
                panel(
                    cls,
                    title,
                    html.Div(
                        [
                            html.Label("WACC %"),
                            dcc.Slider(6, 18, 0.5, value=p["npv"]["wacc"] * 100, id="npv-wacc", marks=None, tooltip={"always_visible": False}),
                            html.Label("Annual growth %"),
                            dcc.Slider(0, 30, 1, value=p["npv"]["growth"] * 100, id="npv-growth", marks=None),
                            html.Label("Volume vs today (x)"),
                            dcc.Slider(1, 60, 1, value=1, id="npv-mult", marks=None),
                            html.P(id="npv-msg", className="sub"),
                        ]
                    ),
                    dcc.Graph(id="g-npv", config=GRAPH_CFG),
                )
            )
        else:
            items.append(panel(cls, title, graph(p, fid, height)))
    return html.Div(
        [
            html.Div([html.H1(p["meta"]["module_labels"][m]), html.P(dcc.Markdown(_md(p["narratives"][m])))], className="page-head"),
            kpi_strip(p, m),
            html.Div(items, className="grid"),
        ]
    )


def _md(s: str) -> str:
    return s.replace("<b>", "**").replace("</b>", "**")


def war_room(p: dict) -> html.Div:
    h = p["health"]
    tiles = [
        html.Div(
            [
                html.Div(
                    [html.Span(p["meta"]["module_labels"][m]), html.Em(f"{h['domain_today'][m]:.0f} → {h['domain_plan'][m]:.0f}")], className="m"
                ),
                html.Div(p["headline"][m]["label"], className="l"),
                html.Div(_fmt(p["headline"][m], p["headline"][m]["value"]), className="v"),
            ],
            className="tile",
            style={"--accent": p["meta"]["module_colors"][m]},
        )
        for m in ORDER
    ]
    alerts = [
        html.Li(
            [
                html.Div(str(a["rank"]), className="rank"),
                html.Div(
                    [
                        html.Div(a["title"], className="t"),
                        html.Div(f"{a['severity']} | {a['module_label']} | {a['owner']}", className="meta"),
                        html.Div(a["action"], className="act"),
                    ]
                ),
                html.Div([f"₹{a['impact_inr'] / 1e7:.2f} Cr", html.Small("per year")], className="impact"),
            ],
            className="alert",
        )
        for a in p["alerts"]
        if a["top5"]
    ]
    return html.Div(
        [
            html.Div(
                [
                    html.Div(
                        [html.Div(f"{h['plan']:.0f}", className="big"), html.Div(f"plan executed, {h['today']:.0f} today", className="cap")],
                        className="dial",
                        style={"display": "grid", "placeContent": "center", "height": "200px"},
                    ),
                    html.Div(
                        [
                            html.H1(f"Health {h['today']:.0f} today. {h['plan']:.0f} once the plan is executed."),
                            html.P("Local Dash build: same payload as the GitHub Pages site; what-if and NPV callbacks run in Python."),
                        ],
                        className="hero-text",
                    ),
                ],
                className="hero",
            ),
            html.Div(tiles, className="tiles"),
            html.Div(
                [
                    panel("w5", "Top 5 business-impact alerts", html.Ol(alerts, className="alerts")),
                    panel("w7", "Cross-module flows", graph(p, "sankey", 380)),
                    panel("w12", "Domain health: today vs plan executed", graph(p, "domain_dumbbell", 300)),
                ],
                className="grid",
            ),
        ]
    )


def scenario_view(p: dict) -> html.Div:
    base = p["scenario"]["base"]
    sup = [{"label": f"{base['suppliers'][i]['name']} ({base['suppliers'][i]['category_id']})", "value": i} for i in base["disruption_choices"]]
    lev = html.Div(
        [
            html.H2("Levers"),
            html.Label("Demand surge %"),
            dcc.Slider(-30, 60, 5, value=0, id="sc-demand", marks=None, tooltip={"placement": "bottom"}),
            html.Label("Service-level target % (0 = class targets)"),
            dcc.Slider(0, 99.5, 0.5, value=0, id="sc-sl", marks=None, tooltip={"placement": "bottom"}),
            html.Label("Supplier disruption"),
            dcc.Dropdown(sup, None, id="sc-sup", className="dd"),
            html.Label("Capacity lost %"),
            dcc.Slider(0, 100, 5, value=0, id="sc-cap", marks=None, tooltip={"placement": "bottom"}),
            html.Label("Extra lead time (days)"),
            dcc.Slider(0, 30, 1, value=0, id="sc-lt", marks=None, tooltip={"placement": "bottom"}),
            html.Label("Freight cost shock %"),
            dcc.Slider(0, 50, 5, value=0, id="sc-fr", marks=None, tooltip={"placement": "bottom"}),
        ],
        className="panel levers",
    )
    out = html.Div(
        [
            html.Div([html.Div(id="sc-health", className="hdial"), html.Div(id="sc-grid", className="out-grid")], className="panel"),
            html.Div(
                [
                    panel("w6", "Domain scores", dcc.Graph(id="sc-dom", config=GRAPH_CFG)),
                    panel("w6", "Fill rate by family", dcc.Graph(id="sc-fam", config=GRAPH_CFG)),
                ],
                className="grid",
            ),
        ]
    )
    return html.Div(
        [
            html.Div(
                [html.H1("Scenario Lab"), html.P("Server-side cascade: every change re-runs src.command_center.scenario.compute.")],
                className="page-head",
            ),
            html.Div([lev, out], className="lab"),
        ]
    )


def create_app(payload_path: Path = PAYLOAD) -> Dash:
    p = load_payload(payload_path)
    app = Dash(
        __name__, title="Supply Chain Command Center", assets_folder=str(WEB_ASSETS), assets_ignore=r".*\.js$", suppress_callback_exceptions=True
    )
    tabs = [
        dcc.Tab(label="War Room", value="war-room"),
        *[dcc.Tab(label=p["meta"]["module_labels"][m], value=m) for m in ORDER],
        dcc.Tab(label="Scenario Lab", value="scenario"),
    ]
    a = p["meta"]["author"]
    app.layout = html.Div(
        [
            html.Header(
                [
                    html.Div(
                        [html.Span(p["meta"]["company"]), html.Span(" / ", className="sep"), html.B("Command Center (Dash)")], className="crumbs"
                    ),
                    html.Span(f"Health {p['health']['today']:.0f} today | {p['health']['plan']:.0f} plan", className="health-chip"),
                ],
                className="topbar",
            ),
            dcc.Tabs(tabs, value="war-room", id="tabs", className="dash-tabs"),
            html.Main(id="view"),
            html.Footer(
                [
                    html.A(a["name"], href=a["portfolio"]),
                    html.A("GitHub", href=a["github"]),
                    html.A("LinkedIn", href=a["linkedin"]),
                    html.Span(f"Payload generated {p['meta']['generated']}. All data synthetic."),
                ],
                className="foot",
            ),
        ]
    )

    @app.callback(Output("view", "children"), Input("tabs", "value"))
    def _view(tab: str):
        if tab == "war-room":
            return war_room(p)
        if tab == "scenario":
            return scenario_view(p)
        return module_view(p, tab)

    @app.callback(Output("g-forecast", "figure"), Input("sel-family", "value"))
    def _fc(v):
        return p["figures"][f"forecast:{v}"]

    @app.callback(Output("g-spc", "figure"), Input("sel-step", "value"))
    def _spc(v):
        return p["figures"][f"spc:{v}"]

    @app.callback(Output("g-shap", "figure"), Input("sel-shap", "value"))
    def _shap(v):
        return p["figures"][f"shap:{v}"]

    @app.callback(
        Output("g-npv", "figure"), Output("npv-msg", "children"), Input("npv-wacc", "value"), Input("npv-growth", "value"), Input("npv-mult", "value")
    )
    def _npv(w, g, m):
        ds = [d for d in p["npv"]["designs"] if not d["is_current"]]
        vals = [npv(d["variable_saving"], d["opex_delta"], d["capex"], w / 100, g / 100, p["npv"]["years"], m) / 1e7 for d in ds]
        fig = {
            "data": [
                {
                    "type": "bar",
                    "orientation": "h",
                    "y": [d["design"] for d in ds],
                    "x": vals,
                    "marker": {"color": ["#00A888" if v > 0 else "#64748B" for v in vals]},
                }
            ],
            "layout": {
                **p["figures"]["elbow"]["layout"],
                "height": 300,
                "xaxis": {"title": {"text": "5-year NPV (₹ Cr)"}, "gridcolor": "rgba(148,163,184,0.12)"},
                "yaxis": {"automargin": True},
                "margin": {"l": 140, "r": 20, "t": 10, "b": 40},
                "showlegend": False,
                "shapes": [],
                "annotations": [],
            },
        }
        best = max(range(len(vals)), key=vals.__getitem__)
        msg = f"{ds[best]['design']} pays back: NPV ₹{vals[best]:.2f} Cr." if vals[best] > 0 else f"No expansion pays back at {m}x volume."
        return fig, msg

    @app.callback(
        Output("sc-health", "children"),
        Output("sc-grid", "children"),
        Output("sc-dom", "figure"),
        Output("sc-fam", "figure"),
        Input("sc-demand", "value"),
        Input("sc-sl", "value"),
        Input("sc-sup", "value"),
        Input("sc-cap", "value"),
        Input("sc-lt", "value"),
        Input("sc-fr", "value"),
    )
    def _scn(dem, sl, sup, cap, lt, fr):
        base = p["scenario"]["base"]
        lev = {
            "demand_surge_pct": dem,
            "service_level_pct": sl if sl and sl >= 50 else None,
            "disrupt_supplier": sup,
            "capacity_loss_pct": cap,
            "lead_time_add_days": lt,
            "freight_shock_pct": fr,
        }
        r, b = compute(base, lev), compute(base, {})
        cells = [
            ("Fill rate, plan held", f"{r['fill_rate']:.2%}", f"base {b['fill_rate']:.2%}"),
            ("SKUs below 97% fill", f"{r['stockout_skus']}", f"base {b['stockout_skus']}"),
            ("WC to protect service", f"₹{r['wc_to_protect'] / 1e7:.2f} Cr", f"re-planned fill {r['fill_rate_replan']:.2%}"),
            ("DIO, plan held", f"{r['dio']:.1f} d", f"base {b['dio']:.1f} d"),
            ("Vehicles / day", f"{r['vehicles']:.1f}", f"base {b['vehicles']:.1f}"),
            ("Cost per delivery", f"₹{r['cost_per_delivery']:.0f}", f"base ₹{b['cost_per_delivery']:.0f}"),
            ("Procurement cost change", f"₹{r['procurement_cost_delta'] / 1e7:.2f} Cr/yr", f"{r['rerouted_skus']} SKUs rerouted"),
            ("Logistics cost / yr", f"₹{r['logistics_annual'] / 1e7:.2f} Cr", f"base ₹{b['logistics_annual'] / 1e7:.2f} Cr"),
        ]
        grid = [
            html.Div([html.Div(lab, className="l"), html.Div(v, className="v"), html.Div(s, className="b")], className="out") for lab, v, s in cells
        ]
        mods = ORDER[::-1]
        lay = {**p["figures"]["elbow"]["layout"], "height": 300, "shapes": [], "annotations": [], "margin": {"l": 130, "r": 16, "t": 30, "b": 40}}
        dom = {
            "data": [
                {
                    "type": "bar",
                    "orientation": "h",
                    "name": "Base plan",
                    "y": [p["meta"]["module_labels"][m] for m in mods],
                    "x": [b["scores"][m] for m in mods],
                    "marker": {"color": "#64748B"},
                },
                {
                    "type": "bar",
                    "orientation": "h",
                    "name": "Scenario",
                    "y": [p["meta"]["module_labels"][m] for m in mods],
                    "x": [r["scores"][m] for m in mods],
                    "marker": {"color": "#00A888"},
                },
            ],
            "layout": {**lay, "barmode": "group", "xaxis": {"range": [0, 100]}, "yaxis": {}},
        }
        fams = list(r["family_fill"])
        fam = {
            "data": [
                {"type": "bar", "name": "Plan held", "x": fams, "y": [r["family_fill"][f] * 100 for f in fams], "marker": {"color": "#D28E05"}},
                {
                    "type": "bar",
                    "name": "Re-planned",
                    "x": fams,
                    "y": [r["family_fill_replan"][f] * 100 for f in fams],
                    "marker": {"color": "#00A888"},
                },
            ],
            "layout": {**lay, "barmode": "group", "margin": {"l": 50, "r": 16, "t": 30, "b": 80}, "yaxis": {"ticksuffix": "%"}, "xaxis": {}},
        }
        head = [
            html.Div([html.Div("Cross-module Health Score", className="sub"), html.Div(f"{r['health']:.1f}", className="num")]),
            html.Div(f"{r['health'] - b['health']:+.1f} vs base plan ({b['health']:.1f})", className="sub"),
        ]
        return head, grid, dom, fam

    return app


if __name__ == "__main__":
    create_app().run(host="0.0.0.0", port=8050, debug=False)
