"""Executive Excel workbook: outputs/Supply_Chain_Command_Center.xlsx (six tabs, live formulas, native charts).

Tabs
  01_Executive_War_Room  health score (SUMPRODUCT), six KPI cards (INDEX/MATCH), top-5 alerts (RANK/COUNTIFS)
  02_Cross_Module_KPIs   every registry KPI with live delta + RAG status, OTIF control chart, Cpk, flows
  03_Financial_TCO_WC    TCO waterfall, working-capital bridge, DIO by family, live NPV calculator, liquidation
  04_Risk_&_Alerts       supplier risk bands (live thresholds), defect Pareto, contract urgency, EUDR status
  05_Scenario_Lab        blue levers drive a 500-SKU safety-stock / fill-rate model written in formulas
  06_Master_Data_Model   the data layer every formula reads (engine outputs + formula columns)

Every displayed KPI is a formula. Reconciliation cells compare the workbook's own recomputation (fill rate,
DIO, WC release, TCO uplift, leakage, savings, health) with the Python KPI registry.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from openpyxl import Workbook
from openpyxl.chart import Reference
from openpyxl.comments import Comment
from openpyxl.styles import Alignment
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation

from src.shared.style import MODULE_COLORS, MODULE_LABELS

from .xl_helpers import (
    INK,
    MARIGOLD,
    MIST,
    SIGNAL,
    SLATE,
    TEAL,
    bar_chart,
    card,
    col,
    databar,
    fill,
    font,
    header,
    heat,
    line_chart,
    pareto_chart,
    put,
    radar_chart,
    rag_rules,
    score_rules,
    section,
    setup,
    title_band,
)

WR, KP, FN, RK, SC, MD = (
    "01_Executive_War_Room",
    "02_Cross_Module_KPIs",
    "03_Financial_TCO_WC",
    "04_Risk_&_Alerts",
    "05_Scenario_Lab",
    "06_Master_Data_Model",
)
MODULES = ["sourcing", "planning", "process", "procurement", "inventory", "logistics"]
LEAF = "3C8D5A"


def q(sheet: str) -> str:
    return f"'{sheet}'"


# Scenario-lab input cells (absolute) referenced by Master Data formulas
IN = {
    "surge": "$C$7",
    "sl_override": "$C$8",
    "lt_shock": "$C$9",
    "freight": "$C$10",
    "slA": "$C$13",
    "slB": "$C$14",
    "slC": "$C$15",
    "hold": "$C$16",
    "order_cost": "$C$17",
    "fwdA": "$C$18",
    "fwdB": "$C$19",
    "fwdC": "$C$20",
    "eo_days": "$C$21",
}
FIN = {"wacc": "$C$34", "growth": "$C$35", "volume": "$C$36"}
RSK = {"block": "$C$7", "watch": "$C$8"}


def sc(key: str) -> str:
    return f"{q(SC)}!{IN[key]}"


class DataTab:
    """Writes tables onto the Master Data sheet and remembers where every column lives."""

    def __init__(self, ws):
        self.ws = ws
        self.row = 5
        self.meta: dict[str, dict[str, Any]] = {}

    def write(self, name: str, title: str, df: pd.DataFrame, specs: list[tuple], start_col: int = 2, note: str = "") -> None:
        ws = self.ws
        section(ws, f"{col(start_col)}{self.row}", title, span=len(specs))
        if note:
            ws.cell(row=self.row, column=start_col + len(specs) + 1, value=note).font = font(8.5, False, SLATE, True)
        hr = self.row + 1
        header(ws, hr, start_col, [s[1] for s in specs])
        letters = {s[0]: col(start_col + i) for i, s in enumerate(specs)}
        first, last = hr + 1, hr + len(df)
        self.meta[name] = {"letters": letters, "first": first, "last": last}
        recs = df.to_dict(orient="records")
        for i, rec in enumerate(recs):
            r = first + i
            for j, (key, _h, fmt, src) in enumerate(specs):
                if callable(src):
                    v, kind = src(r, self, name), "formula"
                else:
                    v = rec[src if src else key]
                    v = None if (isinstance(v, float) and np.isnan(v)) else (v.item() if hasattr(v, "item") else v)
                    if isinstance(v, pd.Timestamp):
                        v = v.to_pydatetime()
                    kind = "data"
                put(ws, r, start_col + j, v, fmt, kind)
        self.row = last + 3

    def a(self, name: str, key: str, r: int) -> str:
        return f"${self.meta[name]['letters'][key]}{r}"

    def l(self, name: str, key: str, r: int) -> str:  # noqa: E743 - local relative ref
        return f"{self.meta[name]['letters'][key]}{r}"

    def rng(self, name: str, key: str, sheet: bool = True) -> str:
        m = self.meta[name]
        ref = f"${m['letters'][key]}${m['first']}:${m['letters'][key]}${m['last']}"
        return f"{q(MD)}!{ref}" if sheet else ref

    def ref(self, wb_ws, name: str, key: str) -> Reference:
        m = self.meta[name]
        c = self.ws[f"{m['letters'][key]}1"].column
        return Reference(wb_ws, min_col=c, min_row=m["first"], max_row=m["last"])

    def n(self, name: str) -> int:
        return self.meta[name]["last"] - self.meta[name]["first"] + 1


def G(z: str) -> str:
    """Standard normal loss function G(z) in Excel-2007 functions.

    Note: Excel's unary minus binds tighter than ^, so -(z)^2 would be +z^2; the square is wrapped first.
    """
    return f"(EXP(-(({z})^2)/2)/SQRT(2*PI())-({z})*(1-NORMSDIST({z})))"


# ============================================================================== master data
def build_master(wb: Workbook, state) -> DataTab:
    ws = wb.create_sheet(MD)
    setup(ws, {"A": 2} | {col(c): 14 for c in range(2, 40)})
    title_band(
        ws,
        "06 Master Data Model - the single data layer behind every formula",
        "Engine outputs (black) and formula columns (computed live). Blue inputs live on 05_Scenario_Lab, 03_Financial_TCO_WC "
        "and 04_Risk_&_Alerts. All data synthetic (seed 42).",
        "AB",
    )
    t = DataTab(ws)
    res, cc = state.results, state.cc

    reg = pd.DataFrame(state.kpis())
    reg["hib"] = reg.higher_is_better.astype(int)
    reg["headline_flag"] = reg.headline.astype(int)
    t.write(
        "kpi",
        "KPI registry (single source of truth, from outputs/command_center/kpi_registry.json)",
        reg,
        [
            ("id", "KPI id", None, "id"),
            ("module", "Module", None, "module"),
            ("label", "KPI", None, "label"),
            ("value", "Value", "0.0000", "value"),
            ("unit", "Unit", None, "unit"),
            ("target", "Target", "0.0000", "target"),
            ("prior", "Prior / baseline", "0.0000", "prior"),
            ("prior_label", "Prior basis", None, "prior_label"),
            ("hib", "Higher is better", "int", "hib"),
            ("delta", "Delta", "0.0000", lambda r, t, n: f'=IF({t.l(n, "prior", r)}="","",{t.l(n, "value", r)}-{t.l(n, "prior", r)})'),
            (
                "status",
                "Status",
                None,
                lambda r, t, n: (
                    f'=IF({t.l(n, "target", r)}="","Neutral",IF({t.l(n, "hib", r)}=1,'
                    f'IF({t.l(n, "value", r)}>={t.l(n, "target", r)},"Green",IF({t.l(n, "value", r)}>={t.l(n, "target", r)}-0.1*ABS({t.l(n, "target", r)}),"Amber","Red")),'
                    f'IF({t.l(n, "value", r)}<={t.l(n, "target", r)},"Green",IF({t.l(n, "value", r)}<={t.l(n, "target", r)}+0.1*ABS({t.l(n, "target", r)}),"Amber","Red"))))'
                ),
            ),
            ("headline", "Headline", "int", "headline_flag"),
        ],
    )
    rag_rules(ws, f"{t.rng('kpi', 'status', False)}")

    h = cc["health"]
    dom = pd.DataFrame(
        {
            "module": MODULES,
            "label": [MODULE_LABELS[m] for m in MODULES],
            "weight": [h["weights"][m] for m in MODULES],
            "today": [h["domain_today"][m] for m in MODULES],
            "plan": [h["domain_plan"][m] for m in MODULES],
        }
    )
    t.write(
        "dom",
        "Domain health scores (0-100) and weights",
        dom,
        [
            ("module", "Module id", None, None),
            ("label", "Domain", None, None),
            ("weight", "Weight", "pct0", None),
            ("today", "Score today", "score", None),
            ("plan", "Score, plan executed", "score", None),
            ("uplift", "Uplift", "score", lambda r, t, n: f"={t.l(n, 'plan', r)}-{t.l(n, 'today', r)}"),
        ],
    )

    al = cc["alerts"].copy()
    al["top5_flag"] = al.top5.astype(int)
    t.write(
        "alerts",
        "Alert candidates (expected annual INR impact; top 5 = best alert of each core type)",
        al,
        [
            ("type", "Type", None, None),
            ("module_label", "Domain", None, None),
            ("severity", "Severity", None, None),
            ("title", "Alert", None, None),
            ("impact_inr", "Impact (INR / yr)", "inr", None),
            ("impact_basis", "Impact basis", None, None),
            ("action", "Recommended action", None, None),
            ("owner", "Owner", None, None),
            ("top5_flag", "Core type", "int", None),
            (
                "rank5",
                "War Room rank",
                "int",
                lambda r, t, n: (
                    f"=IF({t.l(n, 'top5_flag', r)}=1,COUNTIFS({t.rng(n, 'top5_flag', False)},1,"
                    f'{t.rng(n, "impact_inr", False)},">"&{t.l(n, "impact_inr", r)})+1,"")'
                ),
            ),
        ],
    )

    fl = cc["flows"].copy()
    fl["label"] = [f"{MODULE_LABELS[a]} -> {MODULE_LABELS[b]}" for a, b in zip(fl.source, fl.target, strict=True)]
    t.write(
        "flows",
        "Cross-module flow ledger (INR carried across each interface)",
        fl,
        [
            ("label", "Flow", None, None),
            ("interface", "Interface", None, None),
            ("value_inr", "Value (INR)", "inr", None),
            ("value_cr", "Value (INR Cr)", "cr", lambda r, t, n: f"={t.l(n, 'value_inr', r)}/10^7"),
            ("detail", "Detail", None, None),
        ],
    )

    lev = res["sourcing"].tables["savings_levers"]
    t.write(
        "levers",
        "Addressable savings levers (annual)",
        lev,
        [
            ("lever", "Lever", None, None),
            ("saving_inr", "Saving (INR / yr)", "inr", None),
            ("saving_cr", "Saving (INR Cr)", "cr", lambda r, t, n: f"={t.l(n, 'saving_inr', r)}/10^7"),
        ],
    )

    tco = res["procurement"].tables["tco"].copy()
    tco = tco.merge(state.md.suppliers[["supplier_id", "payment_terms_days"]], on="supplier_id")
    comps = ["price", "freight_duty", "quality", "carrying", "working_capital", "risk", "carbon"]
    t.write(
        "tco",
        "Supplier TCO per INR 1 of category-benchmark price (7 components)",
        tco,
        [
            ("supplier_id", "Supplier", None, None),
            ("supplier_name", "Name", None, None),
            ("category_id", "Category", None, None),
            ("country", "Country", None, None),
            *[(c, c.replace("_", " ").title(), "dec3", None) for c in comps],
            ("tco", "TCO", "dec3", lambda r, t, n: "=SUM(" + ",".join(t.l(n, c, r) for c in comps) + ")"),
            ("uplift", "TCO above price", "pct", lambda r, t, n: f"={t.l(n, 'tco', r)}/{t.l(n, 'price', r)}-1"),
            ("annual_spend_inr", "Spend 12m (INR)", "inr", None),
            (
                "uplift_rank",
                "Rank (uplift)",
                "int",
                lambda r, t, n: (
                    f"=RANK({t.l(n, 'uplift', r)},{t.rng(n, 'uplift', False)},0)+COUNTIF(${t.meta[n]['letters']['uplift']}${t.meta[n]['first']}:{t.l(n, 'uplift', r)},{t.l(n, 'uplift', r)})-1"
                ),
            ),
        ],
    )

    risk = res["procurement"].tables["supplier_risk"].merge(tco[["supplier_id", "annual_spend_inr"]], on="supplier_id", how="left")
    risk["annual_spend_inr"] = risk.annual_spend_inr.fillna(0)
    share = state.settings["procurement_policy"]["disruption_cost_share"]
    t.write(
        "risk",
        "Supplier failure risk (XGBoost, 60-180 days) - band and block rules are live formulas",
        risk,
        [
            ("supplier_id", "Supplier", None, None),
            ("supplier_name", "Name", None, None),
            ("category_id", "Category", None, None),
            ("p_fail", "Failure probability", "pct", None),
            ("grade", "Grade", None, None),
            ("trend", "Trend", None, None),
            (
                "band",
                "Band",
                None,
                lambda r, t, n: (
                    f'=IF({t.l(n, "p_fail", r)}>={q(RK)}!{RSK["block"]},"High",IF({t.l(n, "p_fail", r)}>={q(RK)}!{RSK["watch"]},"Medium","Low"))'
                ),
            ),
            (
                "blocked",
                "Blocked from auto-POs",
                None,
                lambda r, t, n: (
                    f'=IF(OR({t.l(n, "p_fail", r)}>={q(RK)}!{RSK["block"]},AND({t.l(n, "grade", r)}="D",{t.l(n, "trend", r)}="Declining")),"Yes","No")'
                ),
            ),
            ("annual_spend_inr", "Spend 12m (INR)", "inr", None),
            ("exp_loss", "Expected loss (INR)", "inr", lambda r, t, n: f"={t.l(n, 'p_fail', r)}*{share}*{t.l(n, 'annual_spend_inr', r)}"),
            (
                "loss_rank",
                "Rank",
                "int",
                lambda r, t, n: (
                    f"=RANK({t.l(n, 'exp_loss', r)},{t.rng(n, 'exp_loss', False)},0)+COUNTIF(${t.meta[n]['letters']['exp_loss']}${t.meta[n]['first']}:{t.l(n, 'exp_loss', r)},{t.l(n, 'exp_loss', r)})-1"
                ),
            ),
            ("top_drivers", "Top SHAP drivers", None, None),
        ],
    )

    cap = res["process"].tables["capability"].merge(res["process"].tables["improvement_projection"][["step", "cpk_after"]], on="step")
    t.write(
        "cap",
        "Process capability, last 90 days (12 sub-assembly steps)",
        cap,
        [
            ("step", "Step", "int", None),
            ("step_name", "Process step", None, None),
            ("machine", "Machine", None, None),
            ("cpk", "Cpk", "dec2", None),
            ("ppk", "Ppk", "dec2", None),
            ("yield", "Yield", "pct", None),
            ("dpmo", "DPMO", "int", None),
            ("cpk_after", "Cpk projected", "dec2", None),
            ("gap", "Gap to 1.33", "dec2", lambda r, t, n: f"=MAX(0,1.33-{t.l(n, 'cpk', r)})"),
        ],
    )

    ms = res["process"].tables["capability_machine_shift"].pivot(index="step", columns="shift", values="cpk").reset_index()
    t.write(
        "ms",
        "Cpk heatmap: step x shift (last 90 days)",
        ms,
        [("step", "Step", "int", None), ("A", "Shift A", "dec2", None), ("B", "Shift B", "dec2", None), ("C", "Shift C", "dec2", None)],
    )
    heat(ws, f"{t.rng('ms', 'A', False).split(':')[0]}:{t.rng('ms', 'C', False).split(':')[1]}")

    par = res["process"].tables["defect_pareto"]
    t.write(
        "par",
        "Defect Pareto (12 months, cost-weighted)",
        par,
        [
            ("defect_type", "Defect type", None, None),
            ("count", "Count", "int", None),
            ("unit_cost", "Cost per defect (INR)", "inr", None),
            ("cost", "Cost (INR)", "inr", lambda r, t, n: f"={t.l(n, 'count', r)}*{t.l(n, 'unit_cost', r)}"),
            (
                "cum",
                "Cumulative share",
                "pct",
                lambda r, t, n: f"=SUM(${t.meta[n]['letters']['cost']}${t.meta[n]['first']}:{t.l(n, 'cost', r)})/SUM({t.rng(n, 'cost', False)})",
            ),
        ],
    )

    ot = res["planning"].tables["otif_monthly"][["month", "orders", "otif"]].copy()
    ot["month_label"] = ot.month.dt.strftime("%b %Y")
    t.write(
        "otif",
        "Customer OTIF by month with 2-sigma control limit",
        ot,
        [
            ("month_label", "Month", None, None),
            ("orders", "Orders", "int", None),
            ("otif", "OTIF", "pct", None),
            ("center", "Centre line", "pct", lambda r, t, n: f"=AVERAGE({t.rng(n, 'otif', False)})"),
            ("lcl", "LCL (2-sigma)", "pct", lambda r, t, n: f"=AVERAGE({t.rng(n, 'otif', False)})-2*STDEV({t.rng(n, 'otif', False)})"),
            ("target", "Target", "pct", lambda r, t, n: "=0.95"),
            ("flag", "Flag", None, lambda r, t, n: f'=IF({t.l(n, "otif", r)}<{t.l(n, "lcl", r)},"Below LCL","")'),
        ],
    )

    fa = res["planning"].tables["forecast_accuracy"]
    fa = fa[fa.window == "test"].copy()
    fa["model_label"] = fa.model.str.replace("_", " ").str.title().str.replace("Xgboost", "XGBoost").str.replace("Sba", "SBA")
    t.write(
        "fa",
        "Forecast accuracy, 12-week test window (Oct-Dec 2025, includes Diwali)",
        fa,
        [
            ("model_label", "Model", None, None),
            ("wmape", "WMAPE SKU-week", "pct", None),
            ("family_month_wmape", "WMAPE family-month", "pct", None),
            ("bias", "Bias", "pct", None),
        ],
    )

    net = res["logistics"].tables["network_scenarios"].copy()
    t.write(
        "net",
        "Network designs (p-median) - NPV is live from 03 inputs",
        net,
        [
            ("design", "Design", None, None),
            ("sites", "Forward sites", None, None),
            ("sla", "Demand within 2h", "pct", None),
            ("variable_saving", "Variable saving / yr", "inr", None),
            ("opex_delta", "Opex change / yr", "inr", None),
            ("capex", "Capex", "inr", None),
            (
                "npv",
                "5-yr NPV (INR)",
                "inr",
                lambda r, t, n: (
                    "=-"
                    + t.l(n, "capex", r)
                    + "+"
                    + "+".join(
                        f"({q(FN)}!{FIN['volume']}*{t.l(n, 'variable_saving', r)}*(1+{q(FN)}!{FIN['growth']})^{k - 1}-{t.l(n, 'opex_delta', r)})/(1+{q(FN)}!{FIN['wacc']})^{k}"
                        for k in range(1, 6)
                    )
                ),
            ),
            ("npv_cr", "NPV (INR Cr)", "cr", lambda r, t, n: f"={t.l(n, 'npv', r)}/10^7"),
        ],
    )

    fc = res["logistics"].tables["fleet_curve"]
    t.write(
        "fleet",
        "Fleet sizing curve (OR-Tools CVRPTW per demand multiplier)",
        fc,
        [
            ("multiplier", "Demand x", "dec2", None),
            ("orders", "Orders", "int", None),
            ("vehicles", "Vehicles", "int", None),
            ("cost_per_delivery", "Cost / delivery (INR)", "inr", None),
            ("on_time_rate", "On time", "pct", None),
        ],
    )

    ctr = res["sourcing"].tables["contract_pipeline"].copy()
    cap_rate = state.settings["sourcing"]["renegotiation_capture"]
    t.write(
        "ctr",
        "Contract pipeline (urgency and savings are live formulas)",
        ctr,
        [
            ("contract_id", "Contract", None, None),
            ("supplier_name", "Supplier", None, None),
            ("category_id", "Category", None, None),
            ("days_to_expiry", "Days to expiry", "int", None),
            ("annual_value_inr", "Annual value", "inr", None),
            ("price_vs_benchmark", "Price gap", "pct", None),
            (
                "urgency",
                "Urgency",
                None,
                lambda r, t, n: (
                    f'=IF({t.l(n, "days_to_expiry", r)}<0,"Expired",IF({t.l(n, "days_to_expiry", r)}<=90,"Critical",'
                    f'IF({t.l(n, "days_to_expiry", r)}<=180,"High",IF({t.l(n, "days_to_expiry", r)}<=365,"Medium","Low"))))'
                ),
            ),
            (
                "saving",
                "Savings opportunity",
                "inr",
                lambda r, t, n: f"={t.l(n, 'annual_value_inr', r)}*{t.l(n, 'price_vs_benchmark', r)}*{cap_rate}",
            ),
        ],
    )

    buy = res["procurement"].tables["compliance_buyer"]
    t.write(
        "buyer",
        "PO compliance by buyer (12 months)",
        buy,
        [
            ("buyer_name", "Buyer", None, None),
            ("department", "Department", None, None),
            ("spend", "Spend", "inr", None),
            ("pos", "POs", "int", None),
            ("violations", "POs with violation", "int", None),
            ("leakage_inr", "Leakage (INR)", "inr", None),
            ("score", "Score", "dec1", None),
        ],
    )

    eu = res["procurement"].tables["eudr_chains"]
    t.write(
        "eudr",
        "EUDR / HREDD chains",
        eu,
        [
            ("chain_id", "Chain", None, None),
            ("supplier_name", "Tier 1", None, None),
            ("commodity", "Commodity", None, None),
            ("origin_country", "Origin", None, None),
            ("cert_status", "Certificate", None, None),
            ("geolocated", "Geolocated", None, None),
            ("edd_required", "EDD required", None, None),
            ("gap", "Gap", None, None),
            ("volume_t_year", "Volume (t/yr)", "dec1", None),
        ],
    )

    pt = cc["preset_table"]
    t.write(
        "preset",
        "Scenario presets computed by the Python cascade engine (exposure view)",
        pt,
        [
            ("scenario", "Scenario", None, None),
            ("health", "Health", "score", None),
            ("fill_rate", "Fill (plan held)", "pct", None),
            ("fill_rate_replan", "Fill (re-planned)", "pct", None),
            ("dio", "DIO", "dec1", None),
            ("wc_to_protect_inr", "WC to protect", "inr", None),
            ("stockout_skus", "SKUs < 97% fill", "int", None),
            ("vehicles", "Vehicles", "dec1", None),
            ("cost_per_delivery", "Cost / delivery", "inr", None),
            ("procurement_cost_delta_inr", "Procurement cost delta / yr", "inr", None),
        ],
    )

    # ---------------- SKU model: inputs from the engine, policy + scenario as formulas
    p = res["inventory"].tables["sku_policy"].copy()
    eo = sc("eo_days")
    L = lambda n, k, r: t.l(n, k, r)  # noqa: E731
    specs = [
        ("sku_id", "SKU", None, None),
        ("family", "Family", None, None),
        ("abc", "ABC", None, None),
        ("unit_cost", "Unit cost", "dec2", None),
        ("unit_price", "Unit price", "dec2", None),
        ("mu_weekly", "Demand / wk (Output 2)", "dec2", None),
        ("sigma_weekly", "Forecast sigma / wk", "dec2", None),
        ("lt_weeks", "Lead time wk (O4+O6)", "dec3", None),
        ("lt_sd_weeks", "Lead-time sigma wk", "dec3", None),
        ("moq", "MOQ", "int", None),
        ("case_pack", "Case", "int", None),
        ("on_hand_units", "On hand", "int", None),
        (
            "z",
            "Z (class)",
            "dec3",
            lambda r, t, n: f'=NORMSINV(IF({L(n, "abc", r)}="A",{sc("slA")},IF({L(n, "abc", r)}="B",{sc("slB")},{sc("slC")})))',
        ),
        (
            "sig",
            "Sigma LTD",
            "dec2",
            lambda r, t, n: f"=SQRT({L(n, 'lt_weeks', r)}*{L(n, 'sigma_weekly', r)}^2+{L(n, 'mu_weekly', r)}^2*{L(n, 'lt_sd_weeks', r)}^2)",
        ),
        ("ss", "Safety stock", "dec1", lambda r, t, n: f"={L(n, 'z', r)}*{L(n, 'sig', r)}"),
        ("rop", "ROP", "dec1", lambda r, t, n: f"={L(n, 'mu_weekly', r)}*{L(n, 'lt_weeks', r)}+{L(n, 'ss', r)}"),
        (
            "q",
            "Order qty",
            "int",
            lambda r, t, n: (
                f"=MAX(CEILING(MAX(SQRT(2*52*{L(n, 'mu_weekly', r)}*{sc('order_cost')}/({sc('hold')}*{L(n, 'unit_cost', r)})),"
                f"{L(n, 'moq', r)}),{L(n, 'case_pack', r)}),{L(n, 'case_pack', r)})"
            ),
        ),
        ("fill", "Fill rate (plan)", "pct", lambda r, t, n: f"=MAX(0,MIN(1,1-{L(n, 'sig', r)}*{G(L(n, 'z', r))}/{L(n, 'q', r)}))"),
        (
            "fwd",
            "Forward stock",
            "dec1",
            lambda r, t, n: f'=IF({L(n, "abc", r)}="A",{sc("fwdA")},IF({L(n, "abc", r)}="B",{sc("fwdB")},{sc("fwdC")}))*{L(n, "mu_weekly", r)}',
        ),
        ("inv_value", "Avg inventory (INR)", "inr", lambda r, t, n: f"=({L(n, 'ss', r)}+{L(n, 'q', r)}/2+{L(n, 'fwd', r)})*{L(n, 'unit_cost', r)}"),
        ("onhand_value", "On-hand value (INR)", "inr", lambda r, t, n: f"={L(n, 'on_hand_units', r)}*{L(n, 'unit_cost', r)}"),
        ("cogs_w", "COGS / wk (INR)", "inr", lambda r, t, n: f"={L(n, 'mu_weekly', r)}*{L(n, 'unit_cost', r)}"),
        ("rev_w", "Revenue / wk (INR)", "inr", lambda r, t, n: f"={L(n, 'mu_weekly', r)}*{L(n, 'unit_price', r)}"),
        (
            "excess",
            "Excess units",
            "int",
            lambda r, t, n: f"=MAX(0,{L(n, 'on_hand_units', r)}-MAX({eo}/7*{L(n, 'mu_weekly', r)},{L(n, 'rop', r)}+{L(n, 'q', r)}))",
        ),
        # scenario (exposure: plan parameters held, new reality)
        ("mu_s", "Scn demand / wk", "dec2", lambda r, t, n: f"={L(n, 'mu_weekly', r)}*(1+{sc('surge')})"),
        ("lt_s", "Scn lead time wk", "dec3", lambda r, t, n: f"={L(n, 'lt_weeks', r)}+{sc('lt_shock')}/7"),
        (
            "sig_s",
            "Scn sigma LTD",
            "dec2",
            lambda r, t, n: (
                f"=SQRT({L(n, 'lt_s', r)}*({L(n, 'sigma_weekly', r)}*(1+{sc('surge')}))^2+{L(n, 'mu_s', r)}^2*"
                f"({L(n, 'lt_sd_weeks', r)}+0.5*{sc('lt_shock')}/7)^2)"
            ),
        ),
        ("z_pol", "Scn policy Z", "dec3", lambda r, t, n: f'=IF({sc("sl_override")}="",{L(n, "z", r)},NORMSINV({sc("sl_override")}))'),
        ("rop_f", "Scn ROP (held)", "dec1", lambda r, t, n: f"={L(n, 'mu_weekly', r)}*{L(n, 'lt_weeks', r)}+{L(n, 'z_pol', r)}*{L(n, 'sig', r)}"),
        ("z_eff", "Scn effective Z", "dec3", lambda r, t, n: f"=({L(n, 'rop_f', r)}-{L(n, 'mu_s', r)}*{L(n, 'lt_s', r)})/{L(n, 'sig_s', r)}"),
        ("fill_s", "Scn fill (held)", "pct", lambda r, t, n: f"=MAX(0,MIN(1,1-{L(n, 'sig_s', r)}*{G(L(n, 'z_eff', r))}/{L(n, 'q', r)}))"),
        ("rev_s", "Scn revenue / wk", "inr", lambda r, t, n: f"={L(n, 'mu_s', r)}*{L(n, 'unit_price', r)}"),
        (
            "inv_f",
            "Scn avg inventory (held)",
            "inr",
            lambda r, t, n: (
                f"=(MAX({L(n, 'rop_f', r)}-{L(n, 'mu_s', r)}*{L(n, 'lt_s', r)},0)+{L(n, 'q', r)}/2+{L(n, 'fwd', r)})*{L(n, 'unit_cost', r)}"
            ),
        ),
        (
            "q_r",
            "Re-plan order qty",
            "int",
            lambda r, t, n: (
                f"=MAX(CEILING(MAX(SQRT(2*52*{L(n, 'mu_s', r)}*{sc('order_cost')}/({sc('hold')}*{L(n, 'unit_cost', r)})),"
                f"{L(n, 'moq', r)}),{L(n, 'case_pack', r)}),{L(n, 'case_pack', r)})"
            ),
        ),
        (
            "inv_r",
            "Re-plan avg inventory",
            "inr",
            lambda r, t, n: f"=({L(n, 'z_pol', r)}*{L(n, 'sig_s', r)}+{L(n, 'q_r', r)}/2+{L(n, 'fwd', r)}*(1+{sc('surge')}))*{L(n, 'unit_cost', r)}",
        ),
        ("fill_r", "Re-plan fill", "pct", lambda r, t, n: f"=MAX(0,MIN(1,1-{L(n, 'sig_s', r)}*{G(L(n, 'z_pol', r))}/{L(n, 'q_r', r)}))"),
    ]
    t.write(
        "sku",
        "SKU inventory model: 500 SKUs, inputs from Outputs 2/4/6, policy and scenario columns are formulas",
        p,
        specs,
        note="Changing the blue levers on 05_Scenario_Lab recalculates every column from 'Z (class)' rightwards.",
    )
    ws.freeze_panes = "C5"
    return t


# ============================================================================== war room
def build_war_room(wb: Workbook, t: DataTab, state) -> None:
    ws = wb["Sheet"]
    ws.title = WR
    setup(ws, {"A": 2} | {col(c): 13 for c in range(2, 20)}, tab_color=INK)
    a = state.settings["author"]
    title_band(
        ws,
        "SUPPLY CHAIN COMMAND CENTER  -  Executive War Room",
        f"{state.settings['company']['name']} (synthetic)  |  as of {state.settings.as_of.date()}  |  six modules, one data model, "
        f"live formulas  |  {a['name']}  -  {a['github']}",
        "S",
    )
    kid = t.rng("kpi", "id")

    def kpi(k: str, field: str = "value") -> str:
        return f'INDEX({t.rng("kpi", field)},MATCH("{k}",{kid},0))'

    section(ws, "B4", "Cross-module Health Score (weighted 0-100)", 6)
    card(
        ws,
        5,
        2,
        "TODAY (as-is / current practice)",
        f"=SUMPRODUCT({t.rng('dom', 'today')},{t.rng('dom', 'weight')})/SUM({t.rng('dom', 'weight')})",
        "score",
        '=IF(B6>=75,"Healthy",IF(B6>=55,"Watch","At risk"))',
        SIGNAL,
        2,
    )
    card(
        ws,
        5,
        4,
        "PLAN EXECUTED (Command Center actions)",
        f"=SUMPRODUCT({t.rng('dom', 'plan')},{t.rng('dom', 'weight')})/SUM({t.rng('dom', 'weight')})",
        "score",
        '="+"&TEXT(D6-B6,"0.0")&" pts uplift  |  "&IF(D6>=75,"Healthy",IF(D6>=55,"Watch","At risk"))',
        LEAF,
        2,
    )
    card(
        ws,
        5,
        6,
        "Registry check (Python vs workbook)",
        f"=ABS(D6-{state.cc['health']['score_plan']:.6f})",
        "0.000000",
        '=IF(F6<0.001,"Reconciled to KPI registry","CHECK")',
        TEAL,
        2,
    )
    ws["F6"].comment = Comment(
        "Absolute difference between this workbook's SUMPRODUCT health score and the Python registry value "
        "(outputs/command_center/kpi_registry.json).",
        "SCC",
    )

    section(ws, "I4", "Domain scores", 9)
    header(ws, 5, 9, ["Domain", "Weight", "Today", "Plan", "Uplift"])
    for i in range(6):
        r, mr = 6 + i, t.meta["dom"]["first"] + i
        put(ws, r, 9, f"={q(MD)}!{t.a('dom', 'label', mr)}", None, "link")
        put(ws, r, 10, f"={q(MD)}!{t.a('dom', 'weight', mr)}", "pct0", "link")
        put(ws, r, 11, f"={q(MD)}!{t.a('dom', 'today', mr)}", "score", "link")
        put(ws, r, 12, f"={q(MD)}!{t.a('dom', 'plan', mr)}", "score", "link")
        put(ws, r, 13, f"=L{r}-K{r}", "score", "formula")
    score_rules(ws, "K6:L11")
    databar(ws, "M6:M11", LEAF)

    section(ws, "B13", "Domain headline KPIs (value  |  change vs prior or baseline)", 17)
    head = state.cc["headline"]
    for i, m in enumerate(MODULES):
        k = head[m]
        left = 2 + i * 3
        fmt = {"%": "pct", "INR Cr": "cr", "INR": "inr", "score": "dec1"}.get(k["unit"], "dec2")
        d = f"({kpi(k['id'])}-{kpi(k['id'], 'prior')})" if k["prior"] is not None else None
        tf = {"%": "0.0", "INR": "#,##0", "INR Cr": "0.00", "score": "0.0"}.get(k["unit"], "0.00")
        if d:
            mag = f'TEXT(ABS({d})*100,"0.0")&" pts"' if k["unit"] == "%" else f'TEXT(ABS({d}),"{tf}")'
            sub = f'=IF({d}>=0,"▲ ","▼ ")&{mag}&" {k["prior_label"]}"'
        elif k["target"] is not None:
            tgt = f'TEXT({kpi(k["id"], "target")}*100,"0")&"%"' if k["unit"] == "%" else f'TEXT({kpi(k["id"], "target")},"{tf}")'
            sub = f'="Target "&{tgt}&"  |  "&{kpi(k["id"], "status")}'
        else:
            sub = None
        card(ws, 14, left, f"{MODULE_LABELS[m].upper()}\n{k['label']}", f"={kpi(k['id'])}", fmt, sub, MODULE_COLORS[m], 3)
        ws.row_dimensions[14].height = 34

    section(ws, "B18", "Top 5 business-impact alerts (expected annual INR impact)", 17)
    header(ws, 19, 2, ["#", "Domain", "Severity", "Alert", "", "", "", "", "Impact (INR Cr / yr)", "Recommended action", "", "", "", "", "Owner"])
    for k in range(1, 6):
        r = 19 + k
        mt = f"MATCH({k},{t.rng('alerts', 'rank5')},0)"
        put(ws, r, 2, k, "int", "data", True, "center")
        put(ws, r, 3, f"=INDEX({t.rng('alerts', 'module_label')},{mt})", None, "formula")
        put(ws, r, 4, f"=INDEX({t.rng('alerts', 'severity')},{mt})", None, "formula", True, "center")
        ws.merge_cells(start_row=r, start_column=5, end_row=r, end_column=9)
        put(ws, r, 5, f"=INDEX({t.rng('alerts', 'title')},{mt})", None, "formula")
        put(ws, r, 10, f"=INDEX({t.rng('alerts', 'impact_inr')},{mt})/10^7", "cr", "formula", True)
        ws.merge_cells(start_row=r, start_column=11, end_row=r, end_column=15)
        put(ws, r, 11, f"=INDEX({t.rng('alerts', 'action')},{mt})", None, "formula")
        put(ws, r, 16, f"=INDEX({t.rng('alerts', 'owner')},{mt})", None, "formula")
        ws.cell(row=r, column=5).alignment = Alignment(wrap_text=True, vertical="center")
        ws.cell(row=r, column=11).alignment = Alignment(wrap_text=True, vertical="center")
        ws.row_dimensions[r].height = 30
    from openpyxl.formatting.rule import FormulaRule

    for sev, bg, fg in (("Critical", "F8E1DF", SIGNAL), ("High", "FCF1D9", "9A6A00"), ("Medium", MIST, SLATE)):
        ws.conditional_formatting.add("D20:D24", FormulaRule(formula=[f'D20="{sev}"'], fill=fill(bg), font=font(9.5, True, fg)))
    databar(ws, "J20:J24", SIGNAL)

    # chart feeds (live links) + charts
    section(ws, "B26", "Savings levers waterfall (INR Cr / yr)", 6)
    header(ws, 27, 2, ["Lever", "Base", "Saving"])
    n = t.n("levers")
    for i in range(n):
        r, mr = 28 + i, t.meta["levers"]["first"] + i
        put(ws, r, 2, f"={q(MD)}!{t.a('levers', 'lever', mr)}", None, "link")
        put(ws, r, 3, "=0" if i == 0 else f"=C{r - 1}+D{r - 1}", "cr", "formula")
        put(ws, r, 4, f"={q(MD)}!{t.a('levers', 'saving_cr', mr)}", "cr", "link")
    rt = 28 + n
    put(ws, rt, 2, "Addressable savings", None, "data", True)
    put(ws, rt, 3, 0, "cr", "formula")
    put(ws, rt, 4, f"=SUM(D28:D{rt - 1})", "cr", "formula", True)
    put(ws, rt + 1, 2, "Share of 12-month spend", None, "data")
    put(ws, rt + 1, 4, f"=D{rt}/{kpi('procurement.annual_spend_cr')}", "pct", "formula", True)
    put(ws, rt + 2, 2, "Registry check", None, "data")
    put(ws, rt + 2, 4, f'=IF(ABS(D{rt + 1}-{kpi("sourcing.addressable_savings_pct")})<0.0005,"Reconciled","CHECK")', None, "formula")
    cats = Reference(ws, min_col=2, min_row=28, max_row=rt)
    bar_chart(
        ws,
        "F26",
        "Addressable savings build-up (INR Cr / yr)",
        cats,
        [(Reference(ws, min_col=3, min_row=28, max_row=rt), "Base", "none"), (Reference(ws, min_col=4, min_row=28, max_row=rt), "Saving", TEAL)],
        stacked=True,
        y_fmt="0.0",
        legend=False,
        w=13,
        h=7,
    )

    dom_cats = Reference(ws, min_col=9, min_row=6, max_row=11)
    bar_chart(
        ws,
        "M26",
        "Domain health: today vs plan executed",
        dom_cats,
        [(Reference(ws, min_col=11, min_row=6, max_row=11), "Today", SLATE), (Reference(ws, min_col=12, min_row=6, max_row=11), "Plan", TEAL)],
        y_fmt="0",
        w=13,
        h=7,
    )
    radar_chart(
        ws,
        "B42",
        "Health profile (0-100)",
        dom_cats,
        [(Reference(ws, min_col=11, min_row=6, max_row=11), "Today", SLATE), (Reference(ws, min_col=12, min_row=6, max_row=11), "Plan", TEAL)],
        w=12,
        h=8,
    )
    bar_chart(
        ws,
        "J42",
        "Top 5 alerts by expected annual impact (INR Cr)",
        Reference(ws, min_col=3, min_row=20, max_row=24),
        [(Reference(ws, min_col=10, min_row=20, max_row=24), "Impact", SIGNAL)],
        horizontal=True,
        y_fmt="0.0",
        legend=False,
        w=15,
        h=8,
        labels=True,
    )
    ws["B59"] = (
        f"Sources: Python engine (run_demo.py) -> outputs/command_center/kpi_registry.json -> 06_Master_Data_Model. "
        f"Portfolio: {a['portfolio']}  |  LinkedIn: {a['linkedin']}"
    )
    ws["B59"].font = font(8.5, False, SLATE, True)
    ws.freeze_panes = "A4"
    ws.print_area = "A1:S60"


# ============================================================================== cross-module KPIs
def build_kpis(wb: Workbook, t: DataTab) -> None:
    ws = wb.create_sheet(KP)
    setup(
        ws,
        {"A": 2, "B": 18, "C": 44, "D": 13, "E": 13, "F": 13, "G": 12, "H": 26, "I": 11, "J": 2} | {col(c): 12 for c in range(11, 24)},
        tab_color=TEAL,
    )
    title_band(
        ws,
        "02 Cross-Module KPIs - every registry KPI, live delta and RAG status",
        "Values link to 06_Master_Data_Model; delta and status are formulas (status: green = target met, amber = within 10%, red otherwise).",
        "W",
    )
    section(ws, "B4", "KPI scorecard", 8)
    header(ws, 5, 2, ["Domain", "KPI", "Value", "Target", "Prior / baseline", "Delta", "Prior basis", "Status"])
    n = t.n("kpi")
    f0 = t.meta["kpi"]["first"]
    for i in range(n):
        r, mr = 6 + i, f0 + i
        put(ws, r, 2, f"=INDEX({t.rng('kpi', 'module')},{i + 1})", None, "link")
        put(ws, r, 3, f"={q(MD)}!{t.a('kpi', 'label', mr)}", None, "link")
        for c, key in ((4, "value"), (5, "target"), (6, "prior"), (7, "delta")):
            put(ws, r, c, f'=IF({q(MD)}!{t.a("kpi", key, mr)}="","",{q(MD)}!{t.a("kpi", key, mr)})', "#,##0.000", "link")
        put(ws, r, 8, f"={q(MD)}!{t.a('kpi', 'prior_label', mr)}", None, "link")
        put(ws, r, 9, f"={q(MD)}!{t.a('kpi', 'status', mr)}", None, "link", True, "center")
    rag_rules(ws, f"I6:I{5 + n}")
    ws.auto_filter.ref = f"B5:I{5 + n}"
    ws.freeze_panes = "D6"

    # chart feeds
    section(ws, "K4", "Forecast accuracy (test window)", 6)
    header(ws, 5, 11, ["Model", "SKU-week", "Family-month"])
    for i in range(t.n("fa")):
        r, mr = 6 + i, t.meta["fa"]["first"] + i
        put(ws, r, 11, f"={q(MD)}!{t.a('fa', 'model_label', mr)}", None, "link")
        put(ws, r, 12, f"={q(MD)}!{t.a('fa', 'wmape', mr)}", "pct", "link")
        put(ws, r, 13, f"={q(MD)}!{t.a('fa', 'family_month_wmape', mr)}", "pct", "link")
    nf = t.n("fa")
    bar_chart(
        ws,
        "O4",
        "Forecast WMAPE by model (lower is better)",
        Reference(ws, min_col=11, min_row=6, max_row=5 + nf),
        [
            (Reference(ws, min_col=12, min_row=6, max_row=5 + nf), "SKU-week", SLATE),
            (Reference(ws, min_col=13, min_row=6, max_row=5 + nf), "Family-month", TEAL),
        ],
        y_fmt="0%",
        w=16,
        h=7,
    )
    b = t.ref(wb[MD], "otif", "month_label")
    line_chart(
        ws,
        "O19",
        "Customer OTIF: individuals chart with 2-sigma LCL",
        b,
        [
            (t.ref(wb[MD], "otif", "otif"), "OTIF", TEAL, None),
            (t.ref(wb[MD], "otif", "center"), "Centre", SLATE, "dash"),
            (t.ref(wb[MD], "otif", "lcl"), "LCL (2-sigma)", SIGNAL, "dash"),
            (t.ref(wb[MD], "otif", "target"), "Target 95%", MARIGOLD, "sysDot"),
        ],
        y_fmt="0%",
        w=16,
        h=7.5,
    )
    bar_chart(
        ws,
        "O35",
        "Process capability by step: Cpk now vs projected (target 1.33)",
        t.ref(wb[MD], "cap", "step_name"),
        [(t.ref(wb[MD], "cap", "cpk"), "Cpk (last 90 days)", SLATE), (t.ref(wb[MD], "cap", "cpk_after"), "Cpk projected", TEAL)],
        y_fmt="0.00",
        w=16,
        h=8,
    )
    bar_chart(
        ws,
        "O52",
        "Cross-module flows: INR carried per interface (Cr)",
        t.ref(wb[MD], "flows", "label"),
        [(t.ref(wb[MD], "flows", "value_cr"), "INR Cr", TEAL)],
        horizontal=True,
        y_fmt="0.0",
        legend=False,
        w=16,
        h=9,
    )


# ============================================================================== financial
def build_financial(wb: Workbook, t: DataTab, state) -> None:
    ws = wb.create_sheet(FN)
    setup(ws, {"A": 2, "B": 30} | {col(c): 14 for c in range(3, 22)}, tab_color=MARIGOLD)
    title_band(
        ws,
        "03 Financial: total cost of ownership, working capital, network NPV",
        "Blue cells are inputs. TCO is spend-weighted per INR 1 of benchmark price; working capital and DIO recompute from the 500-SKU model.",
        "U",
    )
    sp = t.rng("tco", "annual_spend_inr")
    comps = [
        ("price", "Purchase price"),
        ("freight_duty", "Freight & duty (Output 6)"),
        ("quality", "Quality failure (Output 3)"),
        ("carrying", "Inventory carrying"),
        ("working_capital", "Working capital"),
        ("risk", "Risk premium (Output 4)"),
        ("carbon", "Carbon"),
    ]
    section(ws, "B4", "TCO waterfall (spend-weighted, per INR 1 of benchmark price)", 5)
    header(ws, 5, 2, ["Component", "Value", "Running total", "Base", "Bar"])
    for i, (k, lab) in enumerate(comps):
        r = 6 + i
        put(ws, r, 2, lab, None, "data")
        put(ws, r, 3, f"=SUMPRODUCT({t.rng('tco', k)},{sp})/SUM({sp})", "0.0000", "formula")
        put(ws, r, 4, "=C6" if i == 0 else f"=D{r - 1}+C{r}", "0.0000", "formula")
        put(ws, r, 5, "=0" if i == 0 else f"=MIN(D{r - 1},D{r})", "0.0000", "formula")
        put(ws, r, 6, f"=ABS(C{r})", "0.0000", "formula")
    put(ws, 13, 2, "Total cost of ownership", None, "data", True)
    put(ws, 13, 3, "=SUM(C6:C12)", "0.0000", "formula", True)
    put(ws, 13, 5, 0, "0.0000", "formula")
    put(ws, 13, 6, "=C13", "0.0000", "formula")
    put(ws, 14, 2, "TCO above purchase price", None, "data", True)
    put(ws, 14, 3, "=C13/C6-1", "pct", "formula", True)
    put(ws, 15, 2, "Registry check (procurement.tco_uplift)", None, "data")
    put(
        ws,
        15,
        3,
        f'=IF(ABS(C14-INDEX({t.rng("kpi", "value")},MATCH("procurement.tco_uplift",{t.rng("kpi", "id")},0)))<0.0001,"Reconciled","CHECK")',
        None,
        "formula",
    )
    bar_chart(
        ws,
        "H4",
        "Spend-weighted TCO build-up (price = 1.00)",
        Reference(ws, min_col=2, min_row=6, max_row=13),
        [(Reference(ws, min_col=5, min_row=6, max_row=13), "Base", "none"), (Reference(ws, min_col=6, min_row=6, max_row=13), "Component", MARIGOLD)],
        stacked=True,
        y_fmt="0.00",
        legend=False,
        w=15,
        h=7,
    )

    section(ws, "B17", "Working-capital bridge (INR Cr)", 4)
    sku = lambda k: t.rng("sku", k)  # noqa: E731
    header(ws, 18, 2, ["Step", "INR Cr", "Base", "Bar"])
    rows = [
        ("Inventory on hand today", f"=SUM({sku('onhand_value')})/10^7"),
        ("Excess & obsolete (>90 days)", f"=-SUMPRODUCT({sku('excess')},{sku('unit_cost')})/10^7"),
        ("Policy right-sizing (SS + EOQ)", "=C22-C19-C20"),
        ("Optimized average inventory", f"=SUM({sku('inv_value')})/10^7"),
    ]
    for i, (lab, f) in enumerate(rows):
        r = 19 + i
        put(ws, r, 2, lab, None, "data", i in (0, 3))
        put(ws, r, 3, f, "cr", "formula", i in (0, 3))
    put(ws, 19, 4, 0, "cr", "formula"), put(ws, 19, 5, "=C19", "cr", "formula")
    put(ws, 20, 4, "=C19+C20", "cr", "formula"), put(ws, 20, 5, "=-C20", "cr", "formula")
    put(ws, 21, 4, "=C22", "cr", "formula"), put(ws, 21, 5, "=-C21", "cr", "formula")
    put(ws, 22, 4, 0, "cr", "formula"), put(ws, 22, 5, "=C22", "cr", "formula")
    put(ws, 23, 2, "Working-capital release", None, "data", True)
    put(ws, 23, 3, "=C19-C22", "cr", "formula", True)
    put(ws, 24, 2, "DIO today / optimized (days)", None, "data")
    put(ws, 24, 3, f"=SUM({sku('onhand_value')})/(SUM({sku('cogs_w')})/7)", "dec1", "formula")
    put(ws, 24, 4, f"=SUM({sku('inv_value')})/(SUM({sku('cogs_w')})/7)", "dec1", "formula")
    put(ws, 25, 2, "Registry check (inventory.wc_release_cr, dio_optimized)", None, "data")
    kv = lambda k: f'INDEX({t.rng("kpi", "value")},MATCH("{k}",{t.rng("kpi", "id")},0))'  # noqa: E731
    put(
        ws,
        25,
        3,
        f'=IF(AND(ABS(C23-{kv("inventory.wc_release_cr")})<0.01,ABS(D24-{kv("inventory.dio_optimized")})<0.05),"Reconciled","CHECK")',
        None,
        "formula",
    )
    bar_chart(
        ws,
        "H19",
        "Working-capital bridge (INR Cr)",
        Reference(ws, min_col=2, min_row=19, max_row=22),
        [(Reference(ws, min_col=4, min_row=19, max_row=22), "Base", "none"), (Reference(ws, min_col=5, min_row=19, max_row=22), "Value", TEAL)],
        stacked=True,
        y_fmt="0.0",
        legend=False,
        w=15,
        h=7,
    )

    section(ws, "B32", "Network design NPV calculator (5 years)", 5)
    for r, (lab, v, fmt) in zip(
        (34, 35, 36),
        (
            ("WACC", state.settings["procurement_policy"]["wacc"], "pct"),
            ("Annual parcel growth", state.settings["logistics"]["volume_growth"], "pct"),
            ("Volume multiple vs today", 1.0, "dec2"),
        ),
        strict=True,
    ):
        put(ws, r, 2, lab, None, "data")
        put(ws, r, 3, v, fmt, "input")
    header(ws, 37, 2, ["Design", "SLA within 2h", "Capex (INR Cr)", "NPV (INR Cr)"])
    for i in range(t.n("net")):
        r, mr = 38 + i, t.meta["net"]["first"] + i
        put(ws, r, 2, f"={q(MD)}!{t.a('net', 'design', mr)}", None, "link")
        put(ws, r, 3, f"={q(MD)}!{t.a('net', 'sla', mr)}", "pct", "link")
        put(ws, r, 4, f"={q(MD)}!{t.a('net', 'capex', mr)}/10^7", "cr", "link")
        put(ws, r, 5, f"={q(MD)}!{t.a('net', 'npv_cr', mr)}", "cr", "link")
    databar(ws, f"E38:E{37 + t.n('net')}", MARIGOLD)
    bar_chart(
        ws,
        "H35",
        "5-year NPV by network design (INR Cr) - edit WACC / growth / volume",
        Reference(ws, min_col=2, min_row=38, max_row=37 + t.n("net")),
        [(Reference(ws, min_col=5, min_row=38, max_row=37 + t.n("net")), "NPV", MARIGOLD)],
        horizontal=True,
        y_fmt="0.0",
        legend=False,
        w=15,
        h=7,
    )

    section(ws, "B46", "E&O liquidation scenarios", 4)
    header(ws, 47, 2, ["Discount", "Cash released (INR Cr)", "Margin impact (INR Cr)"])
    for i, d in enumerate(state.settings["inventory"]["liquidation_discounts"]):
        r = 48 + i
        put(ws, r, 2, d, "pct0", "input")
        put(ws, r, 3, f"=SUMPRODUCT({sku('excess')},{sku('unit_price')})*(1-B{r})/10^7", "cr", "formula")
        put(ws, r, 4, f"=C{r}-SUMPRODUCT({sku('excess')},{sku('unit_cost')})/10^7", "cr", "formula")
    bar_chart(
        ws,
        "H52",
        "Liquidation: cash released vs margin impact (INR Cr)",
        Reference(ws, min_col=2, min_row=48, max_row=50),
        [
            (Reference(ws, min_col=3, min_row=48, max_row=50), "Cash released", TEAL),
            (Reference(ws, min_col=4, min_row=48, max_row=50), "Margin impact", SIGNAL),
        ],
        y_fmt="0.0",
        w=15,
        h=7,
    )

    section(ws, "B53", "DIO by product family (days)", 4)
    header(ws, 54, 2, ["Family", "DIO today", "DIO optimized"])
    fams = sorted(state.results["inventory"].tables["sku_policy"].family.unique())
    for i, f in enumerate(fams):
        r = 55 + i
        put(ws, r, 2, f, None, "data")
        put(ws, r, 3, f"=SUMIFS({sku('onhand_value')},{sku('family')},B{r})/(SUMIFS({sku('cogs_w')},{sku('family')},B{r})/7)", "dec1", "formula")
        put(ws, r, 4, f"=SUMIFS({sku('inv_value')},{sku('family')},B{r})/(SUMIFS({sku('cogs_w')},{sku('family')},B{r})/7)", "dec1", "formula")
    last = 54 + len(fams)
    heat(ws, f"C55:D{last}", reverse=True)
    bar_chart(
        ws,
        "H69",
        "DIO by family: today vs optimized",
        Reference(ws, min_col=2, min_row=55, max_row=last),
        [
            (Reference(ws, min_col=3, min_row=55, max_row=last), "Today", SLATE),
            (Reference(ws, min_col=4, min_row=55, max_row=last), "Optimized", TEAL),
        ],
        y_fmt="0",
        w=15,
        h=7.5,
    )

    section(ws, "B67", "Top 15 suppliers by TCO above price", 6)
    header(ws, 68, 2, ["Supplier", "Category", "TCO above price", "Quality", "Risk", "Spend 12m (INR Cr)"])
    for k in range(1, 16):
        r = 68 + k
        mt = f"MATCH({k},{t.rng('tco', 'uplift_rank')},0)"
        put(ws, r, 2, f"=INDEX({t.rng('tco', 'supplier_name')},{mt})", None, "formula")
        put(ws, r, 3, f"=INDEX({t.rng('tco', 'category_id')},{mt})", None, "formula")
        put(ws, r, 4, f"=INDEX({t.rng('tco', 'uplift')},{mt})", "pct", "formula")
        put(ws, r, 5, f"=INDEX({t.rng('tco', 'quality')},{mt})", "0.000", "formula")
        put(ws, r, 6, f"=INDEX({t.rng('tco', 'risk')},{mt})", "0.000", "formula")
        put(ws, r, 7, f"=INDEX({t.rng('tco', 'annual_spend_inr')},{mt})/10^7", "cr", "formula")
    databar(ws, "D69:D83", SIGNAL)


# ============================================================================== risk & alerts
def build_risk(wb: Workbook, t: DataTab, state) -> None:
    ws = wb.create_sheet(RK)
    setup(ws, {"A": 2, "B": 30, "C": 14, "D": 14, "E": 12, "F": 12, "G": 16, "H": 44} | {col(c): 12 for c in range(9, 24)}, tab_color=SIGNAL)
    title_band(
        ws,
        "04 Risk & Alerts: supplier failure risk, quality, contracts, EUDR / HREDD",
        "Risk thresholds are inputs (blue); bands, blocks, expected losses and counts recompute live.",
        "W",
    )
    pol = state.settings["procurement_policy"]
    section(ws, "B5", "Risk policy", 2)
    put(ws, 7, 2, "Block auto-POs at failure probability >=", None, "data")
    put(ws, 7, 3, pol["risk_block_probability"], "pct0", "input")
    put(ws, 8, 2, "Watch list at failure probability >=", None, "data")
    put(ws, 8, 3, pol["risk_watch_probability"], "pct0", "input")
    put(ws, 9, 2, "High-risk suppliers", None, "data")
    put(ws, 9, 3, f'=COUNTIF({t.rng("risk", "band")},"High")', "int", "formula", True)
    put(ws, 10, 2, "Medium-risk suppliers", None, "data")
    put(ws, 10, 3, f'=COUNTIF({t.rng("risk", "band")},"Medium")', "int", "formula")
    put(ws, 11, 2, "Suppliers blocked from auto-POs", None, "data")
    put(ws, 11, 3, f'=COUNTIF({t.rng("risk", "blocked")},"Yes")', "int", "formula")
    put(ws, 12, 2, "Expected disruption loss (INR Cr / yr)", None, "data")
    put(ws, 12, 3, f"=SUM({t.rng('risk', 'exp_loss')})/10^7", "cr", "formula", True)
    put(ws, 13, 2, "Registry check (high_risk_suppliers)", None, "data")
    put(
        ws,
        13,
        3,
        f'=IF(C9=INDEX({t.rng("kpi", "value")},MATCH("procurement.high_risk_suppliers",{t.rng("kpi", "id")},0)),"Reconciled","CHECK")',
        None,
        "formula",
    )

    put(ws, 14, 2, "Mean failure probability, blocked vs others", None, "data")
    put(ws, 14, 3, f'=IFERROR(AVERAGEIFS({t.rng("risk", "p_fail")},{t.rng("risk", "blocked")},"Yes"),0)', "pct", "formula")
    put(ws, 14, 4, f'=IFERROR(AVERAGEIFS({t.rng("risk", "p_fail")},{t.rng("risk", "blocked")},"No"),0)', "pct", "formula")

    section(ws, "B15", "Top 15 suppliers by expected disruption loss", 7)
    header(ws, 16, 2, ["Supplier", "Failure prob.", "Band", "Grade", "Blocked", "Expected loss (INR Cr)", "Top SHAP drivers"])
    for k in range(1, 16):
        r = 16 + k
        mt = f"MATCH({k},{t.rng('risk', 'loss_rank')},0)"
        put(ws, r, 2, f"=INDEX({t.rng('risk', 'supplier_name')},{mt})", None, "formula")
        put(ws, r, 3, f"=INDEX({t.rng('risk', 'p_fail')},{mt})", "pct", "formula")
        put(ws, r, 4, f"=INDEX({t.rng('risk', 'band')},{mt})", None, "formula", True, "center")
        put(ws, r, 5, f"=INDEX({t.rng('risk', 'grade')},{mt})", None, "formula", False, "center")
        put(ws, r, 6, f"=INDEX({t.rng('risk', 'blocked')},{mt})", None, "formula", False, "center")
        put(ws, r, 7, f"=INDEX({t.rng('risk', 'exp_loss')},{mt})/10^7", "cr", "formula")
        put(ws, r, 8, f"=INDEX({t.rng('risk', 'top_drivers')},{mt})", None, "formula")
        ws.cell(row=r, column=8).font = font(8.5)
    from openpyxl.formatting.rule import FormulaRule

    for lab, bg, fg in (("High", "F8E1DF", SIGNAL), ("Medium", "FCF1D9", "9A6A00"), ("Low", "E5F2EA", LEAF)):
        ws.conditional_formatting.add("D17:D31", FormulaRule(formula=[f'D17="{lab}"'], fill=fill(bg), font=font(9.5, True, fg)))
    databar(ws, "C17:C31", SIGNAL)
    bar_chart(
        ws,
        "J4",
        "Failure probability, top 15 by expected loss",
        Reference(ws, min_col=2, min_row=17, max_row=31),
        [(Reference(ws, min_col=3, min_row=17, max_row=31), "Failure probability", SIGNAL)],
        horizontal=True,
        y_fmt="0%",
        legend=False,
        w=16,
        h=9,
    )

    section(ws, "B34", "Contract pipeline by urgency", 4)
    header(ws, 35, 2, ["Urgency", "Contracts", "Savings at stake (INR Cr)"])
    for i, u in enumerate(["Expired", "Critical", "High", "Medium", "Low"]):
        r = 36 + i
        put(ws, r, 2, u, None, "data")
        put(ws, r, 3, f"=COUNTIF({t.rng('ctr', 'urgency')},B{r})", "int", "formula")
        put(ws, r, 4, f"=SUMIFS({t.rng('ctr', 'saving')},{t.rng('ctr', 'urgency')},B{r})/10^7", "cr", "formula")
    bar_chart(
        ws,
        "J23",
        "Contract savings at stake by urgency (INR Cr)",
        Reference(ws, min_col=2, min_row=36, max_row=40),
        [(Reference(ws, min_col=4, min_row=36, max_row=40), "Savings at stake", MARIGOLD)],
        y_fmt="0.0",
        legend=False,
        w=16,
        h=7,
    )

    section(ws, "B43", "Defect Pareto (cost-weighted, 12 months)", 4)
    header(ws, 44, 2, ["Defect type", "Cost (INR)", "Cumulative share"])
    for i in range(t.n("par")):
        r, mr = 45 + i, t.meta["par"]["first"] + i
        put(ws, r, 2, f"={q(MD)}!{t.a('par', 'defect_type', mr)}", None, "link")
        put(ws, r, 3, f"={q(MD)}!{t.a('par', 'cost', mr)}", "inr", "link")
        put(ws, r, 4, f"={q(MD)}!{t.a('par', 'cum', mr)}", "pct", "link")
    lp = 44 + t.n("par")
    pareto_chart(
        ws,
        "J38",
        "Defect Pareto: vital few highlighted by cumulative line",
        Reference(ws, min_col=2, min_row=45, max_row=lp),
        Reference(ws, min_col=3, min_row=45, max_row=lp),
        Reference(ws, min_col=4, min_row=45, max_row=lp),
        w=16,
        h=7.5,
    )

    section(ws, "B55", "EUDR / HREDD chain status", 4)
    header(ws, 56, 2, ["Certificate status", "Chains", "Volume (t / yr)"])
    for i, stt in enumerate(["Valid", "<=90 days", "<=60 days", "<=30 days", "Expired", "Uncertified"]):
        r = 57 + i
        put(ws, r, 2, stt, None, "data")
        put(ws, r, 3, f"=COUNTIF({t.rng('eudr', 'cert_status')},B{r})", "int", "formula")
        put(ws, r, 4, f"=SUMIFS({t.rng('eudr', 'volume_t_year')},{t.rng('eudr', 'cert_status')},B{r})", "dec1", "formula")
    put(ws, 63, 2, "Chains with a compliance gap", None, "data", True)
    put(ws, 63, 3, f"=COUNTIF({t.rng('eudr', 'gap')},TRUE)", "int", "formula", True)
    put(ws, 64, 2, "Chains requiring enhanced due diligence", None, "data")
    put(ws, 64, 3, f"=COUNTIF({t.rng('eudr', 'edd_required')},TRUE)", "int", "formula")
    bar_chart(
        ws,
        "J54",
        "EUDR certificates by status (chains)",
        Reference(ws, min_col=2, min_row=57, max_row=62),
        [(Reference(ws, min_col=3, min_row=57, max_row=62), "Chains", TEAL)],
        y_fmt="0",
        legend=False,
        w=16,
        h=7,
    )

    section(ws, "B67", "All alert candidates (ranked by expected annual INR impact)", 7)
    header(ws, 68, 2, ["Alert", "Type", "Domain", "Severity", "Impact (INR Cr)", "Basis"])
    for i in range(t.n("alerts")):
        r, mr = 69 + i, t.meta["alerts"]["first"] + i
        put(ws, r, 2, f"={q(MD)}!{t.a('alerts', 'title', mr)}", None, "link")
        put(ws, r, 3, f"={q(MD)}!{t.a('alerts', 'type', mr)}", None, "link")
        put(ws, r, 4, f"={q(MD)}!{t.a('alerts', 'module_label', mr)}", None, "link")
        put(ws, r, 5, f"={q(MD)}!{t.a('alerts', 'severity', mr)}", None, "link")
        put(ws, r, 6, f"={q(MD)}!{t.a('alerts', 'impact_inr', mr)}/10^7", "cr", "link")
        put(ws, r, 7, f"={q(MD)}!{t.a('alerts', 'impact_basis', mr)}", None, "link")
    databar(ws, f"F69:F{68 + t.n('alerts')}", SIGNAL)


# ============================================================================== scenario lab
def build_scenario(wb: Workbook, t: DataTab, state) -> None:
    ws = wb.create_sheet(SC)
    setup(ws, {"A": 2, "B": 40, "C": 14, "D": 3, "E": 38, "F": 15, "G": 15, "H": 3} | {col(c): 13 for c in range(9, 22)}, tab_color="6E59A5")
    title_band(
        ws,
        "05 Scenario Lab - change the blue levers, every SKU recalculates",
        "Exposure = today's plan (ROP, order qty) held while the scenario hits; re-plan = policy re-optimised. Mirrors the Python / JS cascade engine.",
        "U",
    )
    inv = state.settings["inventory"]
    section(ws, "B5", "Scenario levers", 2)
    put(ws, 6, 2, "Lever", None, "data", True)
    put(ws, 6, 3, "Value", None, "data", True)
    rows = [
        (7, "Demand surge (e.g. 0.40 = +40%)", 0.0, "pct0"),
        (8, "Service-level override (blank = class targets)", None, "pct"),
        (9, "Lead-time shock, all suppliers (days)", 0, "int"),
        (10, "Freight cost shock", 0.0, "pct0"),
    ]
    for r, lab, v, fmt in rows:
        put(ws, r, 2, lab, None, "data")
        put(ws, r, 3, v, fmt, "input")
    section(ws, "B12", "Policy parameters", 2)
    pars = [
        (13, "Service target, class A", inv["service_levels"]["A"], "pct"),
        (14, "Service target, class B", inv["service_levels"]["B"], "pct"),
        (15, "Service target, class C", inv["service_levels"]["C"], "pct"),
        (16, "Holding rate (annual)", inv["holding_rate"], "pct"),
        (17, "Ordering cost per PO (INR)", inv["ordering_cost_inr"], "inr"),
        (18, "Forward cover A (weeks)", inv["forward_cover_weeks"]["A"], "dec2"),
        (19, "Forward cover B (weeks)", inv["forward_cover_weeks"]["B"], "dec2"),
        (20, "Forward cover C (weeks)", inv["forward_cover_weeks"]["C"], "dec2"),
        (21, "E&O horizon (days of forward demand)", inv["eo_forward_days"], "int"),
    ]
    for r, lab, v, fmt in pars:
        put(ws, r, 2, lab, None, "data")
        put(ws, r, 3, v, fmt, "input")
    dv = DataValidation(type="decimal", operator="between", formula1="-0.5", formula2="2")
    ws.add_data_validation(dv)
    dv.add("C7")
    dv2 = DataValidation(type="decimal", operator="between", formula1="0.5", formula2="0.9999", allow_blank=True)
    ws.add_data_validation(dv2)
    dv2.add("C8")
    ws["C8"].comment = Comment("Leave blank to use the class targets below (A/B/C). Enter e.g. 0.99 to hold every SKU at 99%.", "SCC")

    sku = lambda k: t.rng("sku", k)  # noqa: E731
    kv = lambda k: f'INDEX({t.rng("kpi", "value")},MATCH("{k}",{t.rng("kpi", "id")},0))'  # noqa: E731
    section(ws, "E5", "Cascade outputs (live)", 3)
    header(ws, 6, 5, ["Output", "Scenario", "Base plan"])
    outs = [
        (
            "Fill rate, plan held (exposure)",
            f"=SUMPRODUCT({sku('fill_s')},{sku('rev_s')})/SUM({sku('rev_s')})",
            f"=SUMPRODUCT({sku('fill')},{sku('rev_w')})/SUM({sku('rev_w')})",
            "pct",
        ),
        ("Fill rate, re-planned", f"=SUMPRODUCT({sku('fill_r')},{sku('rev_s')})/SUM({sku('rev_s')})", "=G7", "pct"),
        ("SKUs below 97% fill (plan held)", f'=COUNTIF({sku("fill_s")},"<0.97")', f'=COUNTIF({sku("fill")},"<0.97")', "int"),
        ("Average inventory, plan held (INR Cr)", f"=SUM({sku('inv_f')})/10^7", f"=SUM({sku('inv_value')})/10^7", "cr"),
        ("Average inventory, re-planned (INR Cr)", f"=SUM({sku('inv_r')})/10^7", "=G10", "cr"),
        ("Working capital to protect service (INR Cr)", "=F11-G10", 0, "cr"),
        (
            "DIO, plan held (days)",
            f"=SUM({sku('inv_f')})/(SUMPRODUCT({sku('mu_s')},{sku('unit_cost')})/7)",
            f"=SUM({sku('inv_value')})/(SUM({sku('cogs_w')})/7)",
            "dec1",
        ),
        (
            "Safety stock, re-planned (INR Cr)",
            f"=SUMPRODUCT({sku('z_pol')},{sku('sig_s')},{sku('unit_cost')})/10^7",
            f"=SUMPRODUCT({sku('ss')},{sku('unit_cost')})/10^7",
            "cr",
        ),
        (
            "Freight cost delta on 12-month spend (INR Cr / yr)",
            f"={kv('procurement.annual_spend_cr')}*(1+C7)*C10*({q(FN)}!C7+{q(FN)}!C12)/{q(FN)}!C13",
            0,
            "cr",
        ),
    ]
    for i, (lab, f_s, f_b, fmt) in enumerate(outs):
        r = 7 + i
        put(ws, r, 5, lab, None, "data")
        put(ws, r, 6, f_s, fmt, "formula", True)
        put(ws, r, 7, f_b, fmt, "formula")
    put(ws, 17, 5, "Registry check: base fill = inventory.fill_rate", None, "data")
    put(ws, 17, 6, f'=IF(ABS(G7-{kv("inventory.fill_rate")})<0.0001,"Reconciled","CHECK")', None, "formula", True)
    put(ws, 18, 5, "Registry check: base DIO = inventory.dio_optimized", None, "data")
    put(ws, 18, 6, f'=IF(ABS(G13-{kv("inventory.dio_optimized")})<0.05,"Reconciled","CHECK")', None, "formula", True)

    section(ws, "E21", "Fill rate by family (revenue-weighted)", 3)
    header(ws, 22, 5, ["Family", "Scenario (plan held)", "Base plan"])
    fams = sorted(state.results["inventory"].tables["sku_policy"].family.unique())
    for i, f in enumerate(fams):
        r = 23 + i
        put(ws, r, 5, f, None, "data")
        put(
            ws,
            r,
            6,
            f"=SUMPRODUCT(({sku('family')}=E{r})*{sku('fill_s')}*{sku('rev_s')})/SUMPRODUCT(({sku('family')}=E{r})*{sku('rev_s')})",
            "pct",
            "formula",
        )
        put(
            ws,
            r,
            7,
            f"=SUMPRODUCT(({sku('family')}=E{r})*{sku('fill')}*{sku('rev_w')})/SUMPRODUCT(({sku('family')}=E{r})*{sku('rev_w')})",
            "pct",
            "formula",
        )
    last = 22 + len(fams)
    bar_chart(
        ws,
        "I5",
        "Fill rate by family: scenario vs base plan",
        Reference(ws, min_col=5, min_row=23, max_row=last),
        [
            (Reference(ws, min_col=6, min_row=23, max_row=last), "Scenario", SIGNAL),
            (Reference(ws, min_col=7, min_row=23, max_row=last), "Base", TEAL),
        ],
        y_fmt="0%",
        w=17,
        h=8,
    )

    section(ws, "B35", "Python cascade engine presets (supplier-specific disruption, fleet and health cascade)", 7)
    header(ws, 36, 2, ["Scenario", "Health", "Fill (plan held)", "Fill (re-planned)", "WC to protect (INR Cr)", "Vehicles", "Cost / delivery (INR)"])
    for i in range(t.n("preset")):
        r, mr = 37 + i, t.meta["preset"]["first"] + i
        put(ws, r, 2, f"={q(MD)}!{t.a('preset', 'scenario', mr)}", None, "link")
        put(ws, r, 3, f"={q(MD)}!{t.a('preset', 'health', mr)}", "score", "link")
        put(ws, r, 4, f"={q(MD)}!{t.a('preset', 'fill_rate', mr)}", "pct", "link")
        put(ws, r, 5, f"={q(MD)}!{t.a('preset', 'fill_rate_replan', mr)}", "pct", "link")
        put(ws, r, 6, f"={q(MD)}!{t.a('preset', 'wc_to_protect_inr', mr)}/10^7", "cr", "link")
        put(ws, r, 7, f"={q(MD)}!{t.a('preset', 'vehicles', mr)}", "dec1", "link")
        put(ws, r, 8, f"={q(MD)}!{t.a('preset', 'cost_per_delivery', mr)}", "inr", "link")
    lp = 36 + t.n("preset")
    score_rules(ws, f"C37:C{lp}")
    bar_chart(
        ws,
        "I22",
        "Health score by preset scenario",
        Reference(ws, min_col=2, min_row=37, max_row=lp),
        [(Reference(ws, min_col=3, min_row=37, max_row=lp), "Health", "6E59A5")],
        horizontal=True,
        y_fmt="0",
        legend=False,
        w=17,
        h=8,
        labels=True,
    )


# ============================================================================== entry point
def export_workbook(state, path: Path | None = None) -> Path:
    path = path or state.settings.paths.outputs / "Supply_Chain_Command_Center.xlsx"
    wb = Workbook()
    t = build_master(wb, state)
    build_war_room(wb, t, state)
    build_kpis(wb, t)
    build_financial(wb, t, state)
    build_risk(wb, t, state)
    build_scenario(wb, t, state)
    wb._sheets = [wb[n] for n in (WR, KP, FN, RK, SC, MD)]
    wb.active = 0
    for name, (tab, key) in {"KPI_ID": ("kpi", "id"), "KPI_VALUE": ("kpi", "value"), "SKU_FILL": ("sku", "fill")}.items():
        wb.defined_names[name] = DefinedName(name, attr_text=t.rng(tab, key))
    wb.calculation.fullCalcOnLoad = True
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


__all__ = ["export_workbook"]
