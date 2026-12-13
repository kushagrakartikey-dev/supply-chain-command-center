"""Discrete-event simulation of Bhiwandi DC dispatch (Output 6, Module 5), SimPy.

Order intake (Poisson) -> pick (lines x Normal(45 s, 10 s) + 20 s travel) -> pack (Uniform 3-8 min)
-> QC for 5% of orders (Uniform 4-10 min) -> hourly dispatch waves. Cycle time = arrival to the
wave that carries the order. Scenarios: (A) current staffing, (B) minimum staffing meeting P95
<= 120 min, (C) Diwali peak (1.8x arrivals) at current staffing. Each scenario is replicated with
common random numbers and summarised as P10 / P50 / P90 / P95.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import simpy

ORDERS_PER_HOUR = 42
DAY_MIN = 600


def simulate_day(pickers: int, packers: int, rate_per_hour: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    env = simpy.Environment()
    pick = simpy.Resource(env, pickers)
    pack = simpy.Resource(env, packers)
    qc = simpy.Resource(env, 1)
    cycle: list[float] = []

    def order(env):
        t0 = env.now
        lines = 1 + rng.poisson(2.5)
        with pick.request() as rq:
            yield rq
            yield env.timeout(sum(max(15.0, rng.normal(45, 10)) + 20 for _ in range(lines)) / 60)
        with pack.request() as rq:
            yield rq
            yield env.timeout(rng.uniform(3, 8))
        if rng.random() < 0.05:
            with qc.request() as rq:
                yield rq
                yield env.timeout(rng.uniform(4, 10))
        ready = env.now
        wave = np.ceil(ready / 60.0) * 60.0
        cycle.append(wave - t0)

    def source(env):
        while env.now < DAY_MIN:
            yield env.timeout(rng.exponential(60.0 / rate_per_hour))
            env.process(order(env))

    env.process(source(env))
    env.run(until=DAY_MIN + 600)
    return np.array(cycle)


def scenario(pickers: int, packers: int, rate: float, runs: int, seed: int) -> dict[str, float]:
    allc, thr = [], []
    for k in range(runs):
        c = simulate_day(pickers, packers, rate, seed + k)
        allc.append(c)
        thr.append(len(c))
    c = np.concatenate(allc)
    p95_runs = [np.percentile(x, 95) for x in allc]
    return {
        "pickers": pickers,
        "packers": packers,
        "rate_per_hour": rate,
        "p10": float(np.percentile(c, 10)),
        "p50": float(np.percentile(c, 50)),
        "p90": float(np.percentile(c, 90)),
        "p95": float(np.percentile(c, 95)),
        "p95_run_p10": float(np.percentile(p95_runs, 10)),
        "p95_run_p90": float(np.percentile(p95_runs, 90)),
        "throughput_per_day": float(np.mean(thr)),
        "mean": float(c.mean()),
    }


def run_dc(runs: int, seed: int, current=(6, 3)) -> tuple[pd.DataFrame, list[np.ndarray]]:
    a = scenario(*current, ORDERS_PER_HOUR, runs, seed)
    best = None
    for staff in sorted([(pk, pa) for pk in range(5, 11) for pa in range(2, 6)], key=lambda s: (s[0] + s[1], s[0])):
        trial = scenario(*staff, ORDERS_PER_HOUR, max(10, runs // 3), seed)
        if trial["p95"] <= 120:
            best = staff
            break
    b = scenario(*(best or (10, 5)), ORDERS_PER_HOUR, runs, seed)
    c = scenario(*current, ORDERS_PER_HOUR * 1.8, runs, seed)
    df = pd.DataFrame(
        [{"scenario": "A Current staffing", **a}, {"scenario": "B Optimized staffing", **b}, {"scenario": "C Diwali peak, current staffing", **c}]
    )
    hist = [simulate_day(*current, ORDERS_PER_HOUR, seed), simulate_day(*(best or (10, 5)), ORDERS_PER_HOUR, seed)]
    return df, hist
