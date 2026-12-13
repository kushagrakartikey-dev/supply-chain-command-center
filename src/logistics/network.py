"""Strategic network design (Output 6, Module 6): p-median MFC location with a 5-year NPV.

Bhiwandi DC stays open and replenishes the forward sites. For p = 1..5 the PuLP model chooses p
forward sites from the 15 candidates plus the two existing ones (Andheri MFC, Navi Mumbai Hub, no
capex), minimising demand-weighted road distance. Each design is then costed: last-mile cost per
kg-km is calibrated on the day's optimized VRP plan, DC->MFC shuttle at a bulk rate, fixed opex per
site, capex for new sites; NPV is the 5-year discounted saving versus today's network.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pulp

from src.shared.geo import cross_distance_km
from src.shared.solvers import get_mip_solver, new_var, solve, value


def p_median(w: np.ndarray, d: np.ndarray, p: int, d_dc: np.ndarray | None = None) -> np.ndarray:
    """p-median MILP: open p of m sites, assign every demand point to one open site (or the DC).

    With CBC/HiGHS the assignment variables are continuous (the LP is integral once sites are fixed);
    with only CP-SAT available they become binary with integer-scaled costs so the model stays valid.
    ``d_dc`` adds the always-open DC as an extra assignment option (direct delivery from Bhiwandi).
    """
    n, m = d.shape
    full = d if d_dc is None else np.column_stack([d, d_dc])
    cols = full.shape[1]
    wd = w[:, None] * full
    try:
        solver, integer = get_mip_solver(90), False
    except RuntimeError:
        solver, integer = get_mip_solver(90, pure_integer=True), True
    cost = np.rint(wd / max(float(wd.max()), 1e-9) * 1e6) if integer else wd / max(float(wd.max()), 1e-9) * 1e6
    prob = pulp.LpProblem("p_median", pulp.LpMinimize)
    y = [new_var(prob, f"y{j}", 0, 1, "Binary") for j in range(m)]
    x = {(i, j): new_var(prob, f"x{i}_{j}", 0, 1, "Binary" if integer else "Continuous") for i in range(n) for j in range(cols)}
    prob += pulp.lpSum((int(cost[i, j]) if integer else float(cost[i, j])) * v for (i, j), v in x.items())
    for i in range(n):
        prob += pulp.lpSum(x[i, j] for j in range(cols)) == 1
        for j in range(m):
            prob += x[i, j] <= y[j]
    prob += pulp.lpSum(y) == p
    solve(prob, solver)
    return np.array([j for j in range(m) if value(y[j]) > 0.5])


def p_median_brute_force(w: np.ndarray, d: np.ndarray, p: int, d_dc: np.ndarray | None = None) -> np.ndarray:
    """Exact enumeration (used by the tests to certify the MILP optimum)."""
    from itertools import combinations

    best, best_c = None, np.inf
    for combo in combinations(range(d.shape[1]), p):
        dd = d[:, combo] if d_dc is None else np.column_stack([d[:, combo], d_dc])
        c = float((w * dd.min(axis=1)).sum())
        if c < best_c - 1e-9:
            best, best_c = np.array(combo), c
    return best


def design_network(
    points: pd.DataFrame, depots: pd.DataFrame, candidates: pd.DataFrame, cfg: dict, cost_per_kgkm: float, wacc: float
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    road = cfg["road_factor"]
    annual_kg = (points.order_prob * points.avg_order_kg * 6 * 52).to_numpy()  # orders/week x kg
    sites = pd.concat(
        [
            depots[depots.depot_id != "DEP-BHW"]
            .rename(columns={"depot_id": "site_id", "depot_name": "site_name"})[["site_id", "site_name", "lat", "lon"]]
            .assign(existing=True),
            candidates[["site_id", "site_name", "lat", "lon"]].assign(existing=False),
        ],
        ignore_index=True,
    )
    dc = depots.set_index("depot_id").loc["DEP-BHW"]
    d = cross_distance_km(points.lat, points.lon, sites.lat, sites.lon, road)
    d_dc = cross_distance_km(points.lat, points.lon, [dc.lat], [dc.lon], road)[:, 0]
    shuttle_km = cross_distance_km(sites.lat, sites.lon, [dc.lat], [dc.lon], road)[:, 0]
    sla_km = (cfg["sla_minutes"] - 45) / 60 * cfg["speed_kmph"] / 1.8
    bulk = 0.22 * cost_per_kgkm
    capex, opex = float(cfg["mfc_capex_inr"]), float(cfg["mfc_fixed_opex_inr_year"])

    def cost_of(open_idx: np.ndarray) -> dict[str, float | np.ndarray]:
        dd = np.column_stack([d[:, open_idx], d_dc])
        a = dd.argmin(axis=1)
        dist = dd[np.arange(len(points)), a]
        via = np.where(a < len(open_idx), open_idx[np.minimum(a, len(open_idx) - 1)], -1)
        last_mile = float((annual_kg * dist).sum() * cost_per_kgkm)
        shuttle = float(sum(annual_kg[via == j].sum() * shuttle_km[j] for j in open_idx) * bulk)
        fixed = opex * len(open_idx)
        new_sites = int((~sites.existing.iloc[open_idx]).sum())
        return {
            "assign": via,
            "avg_km": float((annual_kg * dist).sum() / annual_kg.sum()),
            "sla": float((annual_kg * (dist <= sla_km)).sum() / annual_kg.sum()),
            "last_mile": last_mile,
            "shuttle": shuttle,
            "opex": fixed,
            "capex": capex * new_sites,
            "new_sites": new_sites,
        }

    current = cost_of(np.array([0, 1]))
    cur_var = current["last_mile"] + current["shuttle"]
    cur_total = cur_var + current["opex"]
    years, growth = int(cfg["npv_years"]), float(cfg["volume_growth"])
    annuity = sum((1 + growth) ** (t - 1) / (1 + wacc) ** t for t in range(1, years + 1))
    disc = sum(1 / (1 + wacc) ** t for t in range(1, years + 1))
    rows, assigns = [], []
    rows.append(
        {
            "p": 2,
            "design": "Current (Andheri MFC + Navi Mumbai Hub)",
            "sites": "Andheri MFC, Navi Mumbai Hub",
            **{k: v for k, v in current.items() if k != "assign"},
            "variable_cost": cur_var,
            "annual_cost": cur_total,
            "variable_saving": 0.0,
            "opex_delta": 0.0,
            "annual_saving": 0.0,
            "npv_5y": 0.0,
            "breakeven_multiple": np.nan,
            "is_current": True,
        }
    )
    for p in range(1, 6):
        open_idx = p_median(annual_kg, d, p, d_dc)
        c = cost_of(open_idx)
        var = c["last_mile"] + c["shuttle"]
        total = var + c["opex"]
        dvar, dopex = cur_var - var, c["opex"] - current["opex"]
        # variable savings grow with volume; opex is fixed; NPV(k) = -capex + k*dvar*annuity - dopex*disc
        npv5 = -c["capex"] + dvar * annuity - dopex * disc
        be = (c["capex"] + dopex * disc) / (dvar * annuity) if dvar > 0 else np.nan
        rows.append(
            {
                "p": p,
                "design": f"p-median p={p}",
                "sites": ", ".join(sites.site_name.iloc[open_idx]),
                **{k: v for k, v in c.items() if k != "assign"},
                "variable_cost": var,
                "annual_cost": total,
                "variable_saving": dvar,
                "opex_delta": dopex,
                "annual_saving": cur_total - total,
                "npv_5y": npv5,
                "breakeven_multiple": be,
                "is_current": False,
            }
        )
        assigns.append(
            pd.DataFrame({"p": p, "point_id": points.point_id, "site_id": [sites.site_id.iloc[j] if j >= 0 else "DEP-BHW" for j in c["assign"]]})
        )
    scen = pd.DataFrame(rows)
    sites_out = sites.assign(shuttle_km=shuttle_km)
    return scen, pd.concat(assigns, ignore_index=True), sites_out


def npv(variable_saving: float, opex_delta: float, capex: float, wacc: float, growth: float, years: int, volume_multiple: float = 1.0) -> float:
    """Same formula as the dashboard NPV calculator (docs/assets/scenario.js): variable savings scale with
    volume and grow each year; the opex change is fixed; capex is spent at t = 0."""
    return -capex + sum((volume_multiple * variable_saving * (1 + growth) ** (t - 1) - opex_delta) / (1 + wacc) ** t for t in range(1, years + 1))
