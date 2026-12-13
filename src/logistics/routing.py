"""Last-mile routing (Output 6, Modules 2-3): OR-Tools CVRPTW vs nearest-neighbour baseline, fleet sizing.

The solver plans on a blended traffic factor; every plan (baseline and optimized) is then re-timed
with the time-of-day traffic bands (morning 1.8x, midday 1.1x, evening 2.2x) by the same evaluator,
so on-time and cost figures are compared on identical, time-dependent terms.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from src.shared.geo import distance_matrix_km

OUTSOURCE_INR = 1200.0  # 3PL spot rate per undelivered order (drop penalty)
SOLVER_TRAFFIC = 1.5  # conservative blended factor used inside the solver


@dataclass
class Plan:
    depot_id: str
    routes: list[list[int]]  # node indices (1..n) per vehicle, depot = 0
    vehicles: pd.DataFrame  # vehicle rows aligned with routes
    dropped: list[int]


def traffic_mult(t_min: float, bands: list[dict]) -> float:
    for b in bands:
        if b["from"] <= t_min < b["to"]:
            return float(b["mult"])
    return 1.0


def nodes_for(depot: pd.Series, orders: pd.DataFrame, road: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    lat = np.r_[depot.lat, orders.lat.to_numpy()]
    lon = np.r_[depot.lon, orders.lon.to_numpy()]
    return lat, lon, distance_matrix_km(lat, lon, road)


def evaluate(plan: Plan, orders: pd.DataFrame, dist: np.ndarray, cfg: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Re-time a plan with time-dependent traffic. Returns (stops, route summary)."""
    speed, svc, bands = cfg["speed_kmph"], cfg["service_min_per_stop"], cfg["traffic"]
    stops, summ = [], []
    for r, (_, v) in zip(plan.routes, plan.vehicles.iterrows(), strict=True):
        if not r:
            continue
        first = orders.iloc[r[0] - 1]
        t = max(cfg["day_start_min"], first.tw_start - dist[0, r[0]] / speed * 60 * traffic_mult(first.tw_start, bands))
        start_t, prev, km, load, late = t, 0, 0.0, 0.0, 0
        for seq, node in enumerate(r):
            o = orders.iloc[node - 1]
            t += dist[prev, node] / speed * 60 * traffic_mult(t, bands)
            km += dist[prev, node]
            arrive = t
            t = max(t, o.tw_start)
            ontime = arrive <= o.tw_end
            late += int(not ontime)
            stops.append(
                {
                    "depot_id": plan.depot_id,
                    "vehicle_id": v.vehicle_id,
                    "vehicle_type": v.vehicle_type,
                    "seq": seq + 1,
                    "order_id": o.order_id,
                    "lat": o.lat,
                    "lon": o.lon,
                    "arrive_min": round(arrive, 1),
                    "tw_start": o.tw_start,
                    "tw_end": o.tw_end,
                    "on_time": bool(ontime),
                    "weight_kg": o.weight_kg,
                }
            )
            load += o.weight_kg
            t += svc
            prev = node
        t += dist[prev, 0] / speed * 60 * traffic_mult(t, bands)
        km += dist[prev, 0]
        summ.append(
            {
                "depot_id": plan.depot_id,
                "vehicle_id": v.vehicle_id,
                "vehicle_type": v.vehicle_type,
                "stops": len(r),
                "km": km,
                "load_kg": load,
                "capacity_kg": v.capacity_kg,
                "utilisation": load / v.capacity_kg,
                "duration_h": (t - start_t) / 60,
                "late_stops": late,
                "cost_inr": km * v.cost_km + v.fixed_day,
            }
        )
    return pd.DataFrame(stops), pd.DataFrame(summ)


def _sequence_ok(seq: list[int], dist, w, tws, twe, cap: float, max_h: float, cfg: dict) -> bool:
    speed, svc = cfg["speed_kmph"], cfg["service_min_per_stop"]
    if w[np.array(seq) - 1].sum() > cap:
        return False
    t, cur = float(cfg["day_start_min"]), 0
    for j in seq:
        t += dist[cur, j] / speed * 60 * SOLVER_TRAFFIC
        if t > twe[j - 1]:
            return False
        t = max(t, tws[j - 1]) + svc
        cur = j
    t += dist[cur, 0] / speed * 60 * SOLVER_TRAFFIC
    return (t - cfg["day_start_min"]) / 60 <= max_h


def _nn_order(stops: list[int], dist, twe) -> list[int]:
    """Nearest-neighbour sequence from the depot, serving stops whose window closes by 13:00 first."""
    left = list(stops)
    seq, cur = [], 0
    while left:
        early = [j for j in left if twe[j - 1] <= 780]
        pool = early or left
        j = min(pool, key=lambda k: dist[cur, k])
        seq.append(j)
        left.remove(j)
        cur = j
    return seq


def nearest_neighbour(
    depot_id: str,
    orders: pd.DataFrame,
    fleet: pd.DataFrame,
    dist: np.ndarray,
    cfg: dict,
    lat: np.ndarray | None = None,
    lon: np.ndarray | None = None,
) -> Plan:
    """Current practice ("beat planning"): the dispatcher sweeps the area around the depot like a clock
    hand, filling tempos first, then vans, then two-wheelers, and sequences each beat nearest-neighbour
    with morning-window stops first. A stop that does not fit is skipped; four misses in a row close the beat. Stops left
    when the fleet runs out are outsourced. No optimisation across beats."""
    order = {"TEMPO_1T": 0, "VAN_2T": 1, "TWO_WHEELER": 2}
    veh = fleet.assign(_o=fleet.vehicle_type.map(order)).sort_values(["_o", "vehicle_id"]).drop(columns="_o").reset_index(drop=True)
    w = orders.weight_kg.to_numpy()
    tws, twe = orders.tw_start.to_numpy(), orders.tw_end.to_numpy()
    if lat is None:
        ang = np.arange(len(orders))
    else:
        ang = np.arctan2(lat[1:] - lat[0], lon[1:] - lon[0])
    sweep = (np.argsort(ang) + 1).tolist()
    routes = []
    for _, v in veh.iterrows():
        beat: list[int] = []
        misses, k = 0, 0
        while k < len(sweep) and misses < 4:  # a stop that does not fit is skipped; 4 misses close the beat
            trial = _nn_order(beat + [sweep[k]], dist, twe)
            if _sequence_ok(trial, dist, w, tws, twe, v.capacity_kg, v.max_hours, cfg):
                beat.append(sweep.pop(k))
                misses = 0
            else:
                misses += 1
                k += 1
        routes.append(_nn_order(beat, dist, twe))
    return Plan(depot_id, routes, veh, sorted(sweep))


def solve_cvrptw(depot_id: str, orders: pd.DataFrame, fleet: pd.DataFrame, dist: np.ndarray, cfg: dict, seconds: float) -> Plan:
    from ortools.constraint_solver import pywrapcp, routing_enums_pb2

    n = len(orders) + 1
    veh = fleet.reset_index(drop=True)
    nv = len(veh)
    speed, svc = cfg["speed_kmph"], cfg["service_min_per_stop"]
    manager = pywrapcp.RoutingIndexManager(n, nv, 0)
    model = pywrapcp.RoutingModel(manager)
    for _vtype, idx in veh.groupby("vehicle_type").groups.items():
        cost = np.rint(dist * float(veh.loc[idx[0], "cost_km"]) * 10).astype(int).tolist()
        cb = model.RegisterTransitMatrix(cost)
        for v in idx:
            model.SetArcCostEvaluatorOfVehicle(cb, int(v))
            model.SetFixedCostOfVehicle(int(veh.loc[v, "fixed_day"] * 10), int(v))
    demand = [0] + [int(round(w)) for w in orders.weight_kg]
    dcb = model.RegisterUnaryTransitVector(demand)
    model.AddDimensionWithVehicleCapacity(dcb, 0, [int(c) for c in veh.capacity_kg], True, "Load")
    tmat = np.rint(dist / speed * 60 * SOLVER_TRAFFIC).astype(int)
    tmat[1:, :] += svc
    tcb = model.RegisterTransitMatrix(tmat.tolist())
    model.AddDimension(tcb, 600, cfg["day_end_min"], False, "Time")
    time = model.GetDimensionOrDie("Time")
    for i, o in enumerate(orders.itertuples(), start=1):
        time.CumulVar(manager.NodeToIndex(i)).SetRange(int(o.tw_start), int(o.tw_end))
        model.AddDisjunction([manager.NodeToIndex(i)], int(OUTSOURCE_INR * 10))
    for v in range(nv):
        time.CumulVar(model.Start(v)).SetRange(cfg["day_start_min"], cfg["day_end_min"])
        time.CumulVar(model.End(v)).SetRange(cfg["day_start_min"], cfg["day_end_min"])
        time.SetSpanUpperBoundForVehicle(int(veh.loc[v, "max_hours"] * 60), v)
    params = pywrapcp.DefaultRoutingSearchParameters()
    params.first_solution_strategy = routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
    params.local_search_metaheuristic = routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    params.time_limit.FromMilliseconds(int(seconds * 1000))
    sol = model.SolveWithParameters(params)
    routes, served = [], set()
    for v in range(nv):
        r = []
        if sol is not None:
            idx = model.Start(v)
            idx = sol.Value(model.NextVar(idx))
            while not model.IsEnd(idx):
                node = manager.IndexToNode(idx)
                r.append(node)
                served.add(node)
                idx = sol.Value(model.NextVar(idx))
        routes.append(r)
    return Plan(depot_id, routes, veh, sorted(set(range(1, n)) - served))


def solve_day(day_orders: pd.DataFrame, depots: pd.DataFrame, fleet: pd.DataFrame, cfg: dict, seconds: float) -> dict[str, pd.DataFrame]:
    out = {"stops_opt": [], "routes_opt": [], "stops_base": [], "routes_base": [], "dropped": []}
    for _, dep in depots.iterrows():
        od = day_orders[day_orders.depot_id == dep.depot_id].reset_index(drop=True)
        fl = fleet[fleet.depot_id == dep.depot_id]
        lat, lon, dist = nodes_for(dep, od, cfg["road_factor"])
        for tag, plan in (
            ("opt", solve_cvrptw(dep.depot_id, od, fl, dist, cfg, seconds)),
            ("base", nearest_neighbour(dep.depot_id, od, fl, dist, cfg, lat, lon)),
        ):
            st, rs = evaluate(plan, od, dist, cfg)
            out[f"stops_{tag}"].append(st)
            out[f"routes_{tag}"].append(rs)
            out["dropped"].append(
                pd.DataFrame(
                    {
                        "depot_id": dep.depot_id,
                        "plan": tag,
                        "order_id": [od.order_id.iloc[i - 1] for i in plan.dropped],
                        "weight_kg": [od.weight_kg.iloc[i - 1] for i in plan.dropped],
                    }
                )
            )
    return {k: pd.concat(v, ignore_index=True) for k, v in out.items()}


def plan_kpis(res: dict[str, pd.DataFrame], tag: str, n_orders: int) -> dict[str, float]:
    rs, st = res[f"routes_{tag}"], res[f"stops_{tag}"]
    dropped = res["dropped"][res["dropped"].plan == tag]
    fleet_cost = float(rs.cost_inr.sum())
    total = fleet_cost + len(dropped) * OUTSOURCE_INR
    return {
        "orders": n_orders,
        "delivered": int(len(st)),
        "outsourced": int(len(dropped)),
        "vehicles": int((rs.stops > 0).sum()),
        "km": float(rs.km.sum()),
        "fleet_cost": fleet_cost,
        "total_cost": total,
        "cost_per_delivery": total / n_orders,
        "on_time": float(st.on_time.mean()) if len(st) else 0.0,
        "on_time_all": float(st.on_time.sum() / n_orders),
        "kg": float(st.weight_kg.sum()),
        "utilisation": float(rs.load_kg.sum() / rs.capacity_kg.sum()) if len(rs) else 0.0,
    }


def scale_orders(orders: pd.DataFrame, mult: float, seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    if mult <= 1:
        return orders.sample(frac=mult, random_state=seed).reset_index(drop=True)
    reps = [orders]
    extra = int(round(len(orders) * (mult - 1)))
    add = orders.sample(extra, replace=True, random_state=seed).copy()
    add["lat"] = add.lat + rng.normal(0, 0.004, extra)
    add["lon"] = add.lon + rng.normal(0, 0.004, extra)
    add["order_id"] = [f"{o}-X{i}" for i, o in enumerate(add.order_id)]
    reps.append(add)
    return pd.concat(reps, ignore_index=True)


def fleet_sizing(day_orders: pd.DataFrame, depots: pd.DataFrame, fleet_cfg: list[dict], cfg: dict, seconds: float, seed: int) -> pd.DataFrame:
    """Minimum fleet and mix per demand multiplier: solver may use up to 4x today's vehicles of each type."""
    rows = []
    for m in cfg["demand_multipliers"]:
        orders = scale_orders(day_orders, m, seed)
        agg = {"multiplier": m, "orders": len(orders), "vehicles": 0, "on_time": 0, "delivered": 0, "outsourced": 0, "cost": 0.0}
        mix = {f["type"]: 0 for f in fleet_cfg}
        for _, dep in depots.iterrows():
            od = orders[orders.depot_id == dep.depot_id].reset_index(drop=True)
            pool = pd.DataFrame(
                [
                    {
                        "vehicle_id": f"{dep.depot_id}-{f['type']}-{k}",
                        "vehicle_type": f["type"],
                        "depot_id": dep.depot_id,
                        "capacity_kg": f["capacity_kg"],
                        "cost_km": f["cost_km"],
                        "fixed_day": f["fixed_day"],
                        "max_hours": f["max_hours"],
                    }
                    for f in fleet_cfg
                    for k in range(max(2, int(np.ceil(f["count"] / 3 * 4 * m))))
                ]
            )
            _, _, dist = nodes_for(dep, od, cfg["road_factor"])
            plan = solve_cvrptw(dep.depot_id, od, pool, dist, cfg, seconds)
            st, rs = evaluate(plan, od, dist, cfg)
            used = rs[rs.stops > 0]
            agg["vehicles"] += len(used)
            agg["on_time"] += int(st.on_time.sum())
            agg["delivered"] += len(st)
            agg["outsourced"] += len(plan.dropped)
            agg["cost"] += float(used.cost_inr.sum()) + len(plan.dropped) * OUTSOURCE_INR
            for t, c in used.vehicle_type.value_counts().items():
                mix[t] += int(c)
        agg["on_time_rate"] = agg["on_time"] / max(agg["orders"], 1)
        agg["cost_per_delivery"] = agg["cost"] / max(agg["orders"], 1)
        rows.append({**agg, **{f"n_{k}": v for k, v in mix.items()}})
    return pd.DataFrame(rows)
