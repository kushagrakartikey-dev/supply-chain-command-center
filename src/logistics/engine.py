"""Output 6 - Logistics & network design engine.

Publishes the ``logistics`` contract. Interfaces consumed downstream:

* ``lane_lead_times`` -> inventory (transit + dwell mean/sigma per supplier lane for safety stock) and
  procurement TCO (inbound freight INR/kg, carbon kg/kg);
* ``last_mile``       -> inventory delivered cost and the scenario engine (cost per delivery, cost per kg);
* ``fleet_curve``     -> scenario engine (vehicles and cost per delivery by demand multiplier).
"""

from __future__ import annotations

import numpy as np

from src.shared.config import Settings
from src.shared.contracts import Contract, ContractBus
from src.shared.geo import cross_distance_km
from src.shared.kpi import ModuleResult
from src.shared.master_data import MasterData
from src.shared.stats import clamp_score

from .dc_sim import run_dc
from .lanes import lane_model
from .network import design_network
from .routing import fleet_sizing, plan_kpis, solve_day


def run(md: MasterData, s: Settings, bus: ContractBus) -> ModuleResult:
    cfg = s["logistics"]
    b = s.budget
    day = md.day_orders
    res = solve_day(day, md.depots, md.fleet, cfg, float(b["vrp_seconds"]))
    base, opt = plan_kpis(res, "base", len(day)), plan_kpis(res, "opt", len(day))

    # calibrate network cost model on the optimized plan: INR per kg-km of depot-to-customer distance
    dep = md.depots.set_index("depot_id")
    dd = np.array(
        [
            cross_distance_km([dep.loc[r.depot_id].lat], [dep.loc[r.depot_id].lon], [r.lat], [r.lon], cfg["road_factor"])[0, 0]
            for r in day.itertuples()
        ]
    )
    cost_per_kgkm = opt["total_cost"] / float((day.weight_kg.to_numpy() * dd).sum())
    fleet_curve = fleet_sizing(day, md.depots, cfg["fleet"], cfg, float(b["fleet_seconds"]), s.seed)
    # the 1.0x point is today's plan: reuse the main solve (longer budget) so both views agree
    used = res["routes_opt"][res["routes_opt"].stops > 0]
    i1 = fleet_curve.index[fleet_curve.multiplier == 1.0][0]
    fleet_curve.loc[i1, ["vehicles", "on_time", "delivered", "outsourced", "cost"]] = [
        opt["vehicles"],
        int(res["stops_opt"].on_time.sum()),
        opt["delivered"],
        opt["outsourced"],
        opt["total_cost"],
    ]
    fleet_curve.loc[i1, "on_time_rate"] = opt["on_time_all"]
    fleet_curve.loc[i1, "cost_per_delivery"] = opt["cost_per_delivery"]
    for t in [c[2:] for c in fleet_curve.columns if c.startswith("n_")]:
        fleet_curve.loc[i1, f"n_{t}"] = int((used.vehicle_type == t).sum())
    scen, assign, sites = design_network(md.delivery_points, md.depots, md.mfc_candidates, cfg, cost_per_kgkm, float(s["procurement_policy"]["wacc"]))
    dc, dc_hist = run_dc(int(b["dc_sim_runs"]), s.seed)
    lanes = lane_model(md.po_lines, md.suppliers, md.countries, cfg, s.as_of, float(cfg["dc_dwell_mean_days"]), float(cfg["dc_dwell_sd_days"]))

    cur = scen[scen.is_current].iloc[0]
    # recommendation: best-NPV design that does not degrade the 2-hour SLA; keep today's network if none pays back
    keep = scen[(~scen.is_current) & (scen.sla >= cur.sla)].sort_values("npv_5y", ascending=False)
    best_exp = keep.iloc[0]
    best = best_exp if best_exp.npv_5y > 0 else cur
    last_mile = {
        "cost_per_delivery": opt["cost_per_delivery"],
        "cost_per_delivery_baseline": base["cost_per_delivery"],
        "cost_per_kg": opt["total_cost"] / max(opt["kg"], 1e-9),
        "daily_cost": opt["total_cost"],
        "daily_orders": len(day),
        "daily_kg": float(day.weight_kg.sum()),
        "vehicles": opt["vehicles"],
        "fleet_size": len(md.fleet),
    }
    one = fleet_curve.set_index("multiplier").loc[1.0]
    peak = fleet_curve.set_index("multiplier").loc[2.0]

    r = ModuleResult("logistics")
    r.add(
        "cost_per_delivery",
        "Last-mile cost per delivery",
        opt["cost_per_delivery"],
        unit="INR",
        fmt="inr",
        higher_is_better=False,
        target=base["cost_per_delivery"] * 0.85,
        prior=base["cost_per_delivery"],
        prior_label="vs beat-planning baseline",
        headline=True,
        description="Representative day (15 Dec 2025), OR-Tools CVRPTW, re-timed with time-of-day traffic.",
    )
    r.add("last_mile_saving", "Last-mile cost reduction", 1 - opt["total_cost"] / base["total_cost"], unit="%", fmt="pct1", target=0.15)
    r.add("km_saving", "Route distance reduction", 1 - opt["km"] / base["km"], unit="%", fmt="pct1", target=0.15)
    r.add(
        "on_time",
        "Deliveries inside time window",
        opt["on_time_all"],
        unit="%",
        fmt="pct1",
        target=0.95,
        prior=base["on_time_all"],
        prior_label="vs baseline",
    )
    r.add(
        "vehicles_used",
        "Vehicles used (day)",
        opt["vehicles"],
        unit="count",
        fmt="int",
        higher_is_better=False,
        prior=base["vehicles"],
        prior_label="vs baseline",
    )
    r.add("fleet_size", "Vehicles in fleet", len(md.fleet), unit="count", fmt="int")
    r.add(
        "vehicle_utilisation",
        "Vehicle load utilisation",
        opt["utilisation"],
        unit="%",
        fmt="pct1",
        target=0.70,
        prior=base["utilisation"],
        prior_label="vs baseline",
    )
    r.add("fleet_needed_1x", "Fleet needed at today's volume", float(one.vehicles), unit="count", fmt="int", higher_is_better=False)
    r.add("fleet_needed_2x", "Fleet needed at 2x (Diwali peak)", float(peak.vehicles), unit="count", fmt="int", higher_is_better=False)
    r.add("mfc_best_p", "Recommended forward sites (p)", float(best.p), unit="count", fmt="int")
    r.add("mfc_best_npv_cr", "5-year NPV of best SLA-neutral expansion", best_exp.npv_5y / 1e7, unit="INR Cr", fmt="inr_cr")
    r.add(
        "mfc_breakeven_multiple",
        "Volume multiple where best expansion pays back",
        float(best_exp.breakeven_multiple),
        unit="x",
        fmt="dec1",
        higher_is_better=False,
    )
    r.add("sla_2h_share", "Demand within 2-hour SLA (current network)", cur.sla, unit="%", fmt="pct1", target=0.90)
    r.add(
        "sla_2h_best_expansion",
        "Demand within 2-hour SLA (best expansion)",
        best_exp.sla,
        unit="%",
        fmt="pct1",
        target=0.90,
        prior=cur.sla,
        prior_label="vs current network",
    )
    a, bb, c = dc.iloc[0], dc.iloc[1], dc.iloc[2]
    r.add("dc_p95_current", "DC dispatch P95 cycle (current staff)", a.p95, unit="min", fmt="int", higher_is_better=False, target=120)
    r.add(
        "dc_p95_optimized",
        "DC dispatch P95 cycle (optimized staff)",
        bb.p95,
        unit="min",
        fmt="int",
        higher_is_better=False,
        target=120,
        prior=a.p95,
        prior_label="vs current staffing",
    )
    r.add("dc_p95_peak", "DC dispatch P95 at Diwali peak", c.p95, unit="min", fmt="int", higher_is_better=False, target=120)
    r.add(
        "inbound_transit_sd",
        "Inbound transit sigma (days, spend-wtd)",
        float(np.average(lanes.transit_sd_days, weights=md.suppliers.set_index("supplier_id").loc[lanes.supplier_id].spend_share + 1e-6)),
        unit="days",
        fmt="dec2",
        higher_is_better=False,
    )

    A = cfg["score_anchors"]
    r.score_parts = {
        "cost": clamp_score(1 - opt["total_cost"] / base["total_cost"], *A["cost_saving"]),
        "service": clamp_score(opt["on_time_all"], *A["on_time"]),
        "utilisation": clamp_score(opt["utilisation"], *A["utilisation"]),
        "dc": clamp_score(-a.p95, -A["dc_p95"][0], -A["dc_p95"][1]),
    }
    r.score = (
        0.35 * r.score_parts["cost"]
        + 0.35 * r.score_parts["service"]
        + 0.15 * r.score_parts["utilisation"]
        + 0.15 * clamp_score(-bb.p95, -A["dc_p95"][0], -A["dc_p95"][1])
    )
    r.score_today = (
        0.35 * 0.0
        + 0.35 * clamp_score(base["on_time_all"], *A["on_time"])
        + 0.15 * clamp_score(base["utilisation"], *A["utilisation"])
        + 0.15 * r.score_parts["dc"]
    )

    r.tables = {
        "route_stops_opt": res["stops_opt"],
        "routes_opt": res["routes_opt"],
        "route_stops_base": res["stops_base"],
        "routes_base": res["routes_base"],
        "dropped_orders": res["dropped"],
        "fleet_curve": fleet_curve,
        "network_scenarios": scen,
        "network_assignments": assign,
        "network_sites": sites,
        "dc_simulation": dc,
        "lane_lead_times": lanes,
    }
    r.extras = {
        "plan_base": base,
        "plan_opt": opt,
        "cost_per_kgkm": cost_per_kgkm,
        "last_mile": last_mile,
        "network_recommendation": ("Keep current network" if best.is_current else str(best.design)),
        "dc_cycle_hist": {"current": dc_hist[0], "optimized": dc_hist[1]},
    }
    bus.publish(
        Contract(
            "logistics",
            {k.id: k.value for k in r.kpis},
            {
                "lane_lead_times": lanes,
                "last_mile": last_mile,
                "fleet_curve": fleet_curve,
                "network_best": best.to_dict(),
                "network_best_expansion": best_exp.to_dict(),
            },
        )
    )
    return r
