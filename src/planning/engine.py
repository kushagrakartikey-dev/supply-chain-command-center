"""Output 2 - S&OP planning engine: forecast -> consensus -> capacity check -> OTIF.

Publishes the ``planning`` contract. Interfaces consumed downstream:

* ``sku_demand_stats`` -> inventory (mean weekly consensus demand and forecast-error sigma per SKU);
* ``consensus_plan``   -> inventory replenishment (12-week weekly demand per SKU);
* ``capacity_alerts``  -> command center alerts.
"""

from __future__ import annotations

from src.shared.config import Settings
from src.shared.contracts import Contract, ContractBus
from src.shared.kpi import ModuleResult
from src.shared.master_data import MasterData
from src.shared.stats import clamp_score

from .consensus import build_consensus, commercial_overrides
from .forecasting import build_panel, run_forecasting
from .otif import outbound_otif


def run(md: MasterData, s: Settings, bus: ContractBus) -> ModuleResult:
    cfg = s["planning"]
    h = int(s["run"]["forecast_horizon_weeks"])
    panel = build_panel(md.demand, md.skus, md.calendar, md.future_promos)
    fr = run_forecasting(panel, md.calendar, h, int(cfg["validation_weeks"]), int(s.budget["xgb_rounds"]), s.seed)

    overrides = commercial_overrides(fr.forecast, md.skus, s.seed)
    plan, override_log, cap_alerts, waterfall = build_consensus(
        fr.forecast, overrides, md.skus, md.suppliers, md.supplier_monthly, md.demand, float(cfg["override_flag_threshold"]), cfg["consensus_rule"]
    )
    otif_monthly, otif_channel, otif = outbound_otif(md.customer_orders, cfg["otif_targets"])

    acc = fr.accuracy.set_index(["window", "model"])
    ens_t, pl_t = acc.loc[("test", "ensemble")], acc.loc[("test", "planner")]
    ens_v = acc.loc[("validation", "ensemble")]

    # interface: demand statistics per SKU for safety stock (consensus mean, forecast-error sigma)
    cons_mean = plan.groupby("sku_id").consensus.mean().rename("mu_weekly")
    stats = fr.sku_stats.drop(columns=["mu_weekly"]).merge(cons_mean, on="sku_id")
    stats = stats.merge(fr.sku_accuracy[["sku_id", "wmape_ensemble"]], on="sku_id")
    stats["interval_width_80"] = 2 * 1.2816 * stats.sigma_weekly

    r = ModuleResult("planning")
    r.add(
        "forecast_wmape_family",
        "Forecast WMAPE (family-month)",
        ens_t.family_month_wmape,
        unit="%",
        fmt="pct1",
        higher_is_better=False,
        target=0.15,
        prior=pl_t.family_month_wmape,
        prior_label="vs planner baseline",
        description="Ensemble error at the S&OP decision level (family x month), 12-week test window incl. Diwali 2025.",
        headline=True,
    )
    r.add(
        "forecast_wmape_sku",
        "Forecast WMAPE (SKU-week)",
        ens_t.wmape,
        unit="%",
        fmt="pct1",
        higher_is_better=False,
        target=0.25,
        prior=pl_t.wmape,
        prior_label="vs planner baseline",
        description="Execution-level error, test window.",
    )
    r.add(
        "forecast_bias",
        "Forecast bias (SKU-week)",
        ens_t.bias,
        unit="%",
        fmt="pct1",
        higher_is_better=False,
        target=0.02,
        prior=pl_t.bias,
        prior_label="vs planner baseline",
    )
    r.add(
        "forecast_wmape_trend",
        "Forecast WMAPE vs prior window",
        ens_t.wmape,
        unit="%",
        fmt="pct1",
        higher_is_better=False,
        prior=ens_v.wmape,
        prior_label="vs Jul-Sep 2025 window",
    )
    r.add(
        "otif_12m", "Customer OTIF (12 months)", otif["otif_12m"], unit="%", fmt="pct1", target=0.95, prior=otif["otif_q3"], prior_label="vs Q3 2025"
    )
    r.add("otif_q4", "Customer OTIF (Q4 2025)", otif["otif_q4"], unit="%", fmt="pct1", target=0.95, prior=otif["otif_q3"], prior_label="vs Q3 2025")
    r.add("otif_flagged_months", "OTIF months below 2-sigma limit", otif["flagged_months"], unit="count", fmt="int", higher_is_better=False, target=0)
    r.add(
        "overrides_flagged", "Commercial overrides flagged (>20%)", int(override_log.flagged.sum()), unit="count", fmt="int", higher_is_better=False
    )
    r.add(
        "capacity_alerts",
        "Supplier capacity breaches (12 wks)",
        int(cap_alerts.supplier_id.nunique()),
        unit="count",
        fmt="int",
        higher_is_better=False,
        target=0,
    )
    lead = float(cap_alerts.first_breach_week.min()) if len(cap_alerts) else float(h)
    r.add("capacity_alert_lead_weeks", "Earliest capacity breach (weeks ahead)", lead, unit="weeks", fmt="int")
    r.add("consensus_value_cr", "Consensus plan value (12 wks, at cost)", waterfall["consensus"] / 1e7, unit="INR Cr", fmt="inr_cr")

    r.score_parts = {
        "forecast": clamp_score(1 - ens_t.family_month_wmape, 0.75, 0.95),
        "otif": clamp_score(otif["otif_12m"], 0.80, 0.95),
        "capacity": clamp_score(-cap_alerts.supplier_id.nunique(), -10, 0),
    }
    r.score = 0.5 * r.score_parts["forecast"] + 0.35 * r.score_parts["otif"] + 0.15 * r.score_parts["capacity"]
    r.score_today = 0.5 * clamp_score(1 - pl_t.family_month_wmape, 0.75, 0.95) + 0.35 * r.score_parts["otif"] + 0.15 * r.score_parts["capacity"]

    fam_bt = fr.backtest.merge(md.skus[["sku_id", "family"]], on="sku_id")
    r.tables = {
        "forecast_accuracy": fr.accuracy,
        "sku_accuracy": fr.sku_accuracy,
        "ensemble_weights": fr.weights,
        "forecast": fr.forecast,
        "backtest": fr.backtest,
        "consensus_plan": plan,
        "override_log": override_log,
        "capacity_alerts": cap_alerts,
        "otif_monthly": otif_monthly,
        "otif_channel": otif_channel,
        "sku_demand_stats": stats,
    }
    hist = md.demand.merge(md.skus[["sku_id", "family"]], on="sku_id").groupby(["week_start", "family"], as_index=False).sales.sum()
    fut = (
        fr.forecast.merge(md.skus[["sku_id", "family"]], on="sku_id")
        .groupby(["week_start", "family"], as_index=False)[["forecast", "lo80", "hi80", "lo95", "hi95"]]
        .sum()
    )
    bt_fam = fam_bt.groupby(["week_start", "family"], as_index=False)[["actual", "planner", "ensemble"]].sum()
    r.extras = {"waterfall": waterfall, "family_history": hist, "family_forecast": fut, "family_backtest": bt_fam}

    bus.publish(
        Contract(
            "planning",
            {k.id: k.value for k in r.kpis},
            {"sku_demand_stats": stats, "consensus_plan": plan, "capacity_alerts": cap_alerts, "otif_summary": otif},
            notes=[
                "Prophet and SARIMA from the Output 2 blueprint are replaced by pooled-seasonality Holt and "
                "seasonal naive members (no CmdStan dependency, 104-week history)."
            ],
        )
    )
    return r
