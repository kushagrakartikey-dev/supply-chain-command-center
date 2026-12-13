"""Monte Carlo service-level validation (Output 5, Module 4) and the 90-day replenishment engine (Module 5).

Monte Carlo: every SKU x N iterations x 52 weeks, fully vectorised. Weekly demand ~ Normal(mu, sigma)
truncated at zero (sigma = the forecast error from Output 2), lead time ~ Normal(LT, sigma_LT) in weeks
with stochastic rounding (from Outputs 4 and 6), continuous-review (s, Q), lost sales. Four policies trace
the cost-service frontier: current practice, lean (90% for all), optimized (class-based), premium (99%).

Replenishment engine: 90 days from the analysis date, daily. Stock = opening + receipts - sales. At or below
ROP with no open PO it raises a PO (order quantity in case packs, at least MOQ) to the routed supplier,
with expected arrival, escalation when lead time exceeds 21 days and auto-approval below INR 25,000.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.shared.stats import norm_ppf

H = 20  # pipeline ring buffer (weeks)


def monte_carlo(
    p: pd.DataFrame,
    rop: np.ndarray,
    q: np.ndarray,
    iters: int,
    weeks: int,
    seed: int,
    holding_rate: float,
    ordering_cost: float,
    warmup: int = 8,
    review: int = 0,
    up_to: np.ndarray | None = None,
) -> pd.DataFrame:
    """(s, Q) continuous review when ``review == 0``; otherwise periodic review every ``review`` weeks
    (SKUs staggered) ordering up to ``up_to``."""
    rng = np.random.default_rng(seed)
    n = len(p)
    mu, sd = p.mu_weekly.to_numpy(), p.sigma_weekly.to_numpy()
    lt, lsd = p.lt_weeks.to_numpy(), p.lt_sd_weeks.to_numpy()
    price, cost = p.unit_price.to_numpy(), p.unit_cost.to_numpy()
    on = np.tile(rop + q / 2, (iters, 1)) if review == 0 else np.tile(np.maximum(up_to - mu * (lt + review / 2), mu), (iters, 1))
    stagger = np.arange(n) % max(review, 1)
    pipe = np.zeros((iters, n, H))
    pipe_total = np.zeros((iters, n))
    dem_v = np.zeros(iters)
    srv_v = np.zeros(iters)
    hold = np.zeros(iters)
    orders = np.zeros(iters)
    so_weeks = np.zeros(iters)
    ii = np.arange(iters)[:, None]
    jj = np.arange(n)[None, :]
    for t in range(weeks + warmup):
        slot = t % H
        arr = pipe[:, :, slot]
        on += arr
        pipe_total -= arr
        pipe[:, :, slot] = 0
        d = np.maximum(rng.normal(mu, sd, (iters, n)), 0)
        served = np.minimum(on, d)
        on -= served
        ip = on + pipe_total
        if review == 0:
            need = ip <= rop
            k = np.where(need, np.ceil((rop - ip) / np.maximum(q, 1e-9) + 1e-9), 0)
            qty = k * q
        else:
            need = np.broadcast_to((t % review) == stagger, ip.shape) & (ip < up_to)
            qty = np.where(need, up_to - ip, 0.0)
        lw = rng.normal(lt, lsd, (iters, n))
        lw = np.clip(np.floor(lw) + (rng.random((iters, n)) < (lw - np.floor(lw))), 1, H - 1).astype(int)
        target = (t + lw) % H
        pipe[ii, jj, target] += qty
        pipe_total += qty
        if t >= warmup:
            dem_v += (d * price).sum(axis=1)
            srv_v += (served * price).sum(axis=1)
            hold += (on * cost).sum(axis=1) * holding_rate / 52
            orders += need.sum(axis=1)
            so_weeks += (served < d - 1e-9).sum(axis=1)
    return pd.DataFrame(
        {
            "fill_rate": srv_v / dem_v,
            "holding_cost_inr": hold,
            "ordering_cost_inr": orders * ordering_cost,
            "total_cost_inr": hold + orders * ordering_cost,
            "lost_sales_inr": dem_v - srv_v,
            "stockout_sku_weeks": so_weeks,
        }
    )


def policy_set(p: pd.DataFrame) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    mu, lt = p.mu_weekly.to_numpy(), p.lt_weeks.to_numpy()
    sl = p.sigma_ltd.to_numpy()
    q = p.order_qty.to_numpy()
    out = {
        "Current practice (monthly, 8-week cover)": (p.order_up_to_base.to_numpy(), p.order_qty_base.to_numpy()),
        "Lean (90% all SKUs)": (mu * lt + norm_ppf(np.full(len(p), 0.90)) * sl, q),
        "Optimized (A99 / B95 / C90)": (p.rop_units.to_numpy(), q),
        "Premium (99% all SKUs)": (mu * lt + norm_ppf(np.full(len(p), 0.99)) * sl, q),
    }
    return out


def run_monte_carlo(p: pd.DataFrame, iters: int, seed: int, holding_rate: float, ordering_cost: float) -> tuple[pd.DataFrame, pd.DataFrame]:
    summ, runs = [], []
    for k, (name, (rop, q)) in enumerate(policy_set(p).items()):
        if k == 0:
            mc = monte_carlo(
                p,
                rop,
                q,
                iters,
                52,
                seed + 17,
                holding_rate,
                ordering_cost,
                review=int(p.review_weeks_base.iat[0]),
                up_to=p.order_up_to_base.to_numpy(),
            )
        else:
            mc = monte_carlo(p, rop, q, iters, 52, seed + 17, holding_rate, ordering_cost)
        mc["policy"] = name
        runs.append(mc)
        summ.append(
            {
                "policy": name,
                "order": k,
                **{f"fill_p{x}": float(np.percentile(mc.fill_rate, x)) for x in (10, 50, 90)},
                **{f"cost_p{x}": float(np.percentile(mc.total_cost_inr, x)) for x in (10, 50, 90)},
                "lost_sales_p50": float(np.percentile(mc.lost_sales_inr, 50)),
                "stockout_sku_weeks_p50": float(np.median(mc.stockout_sku_weeks)),
            }
        )
    return pd.DataFrame(summ), pd.concat(runs, ignore_index=True)


def replenish(
    p: pd.DataFrame, plan: pd.DataFrame, as_of: pd.Timestamp, days: int, seed: int, cfg: dict, pol: dict, policy: str = "optimized"
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Daily replenishment simulation from the stock snapshot. Returns (per-SKU outcome, generated POs).

    "No duplicate PO" is enforced through the inventory position: open POs count towards it, so a need
    already on order never triggers a second PO. The current-practice run reviews monthly (staggered)
    and orders up to 8 weeks of average demand, as planners do today.
    """
    rng = np.random.default_rng(seed + 29)  # common random numbers across policies
    n = len(p)
    wk = plan.pivot(index="sku_id", columns="horizon", values="consensus").reindex(p.sku_id).to_numpy()
    need_weeks = int(np.ceil(days / 7))
    if wk.shape[1] < need_weeks:  # horizon shorter than the simulation: hold the last planned week flat
        wk = np.column_stack([wk] + [wk[:, -1:]] * (need_weeks - wk.shape[1]))
    demand_all = rng.poisson(np.repeat(np.maximum(wk, 0) / 7, 7, axis=1)[:, :days])
    lt_days = (p.lt_weeks * 7).to_numpy()
    lt_sd = (p.lt_sd_weeks * 7).to_numpy()
    lt_draw = np.maximum(1, rng.normal(lt_days[:, None], lt_sd[:, None], (n, days)))
    first_arrival = rng.integers(1, 15, n)
    rop, q = p.rop_units.to_numpy(), p.order_qty.to_numpy()
    up_to = p.order_up_to_base.to_numpy()
    review_days = int(p.review_weeks_base.iat[0]) * 7
    stagger = (np.arange(n) * 7) % review_days
    cost, case = p.unit_cost.to_numpy(), p.case_pack.to_numpy()
    on = p.on_hand_units.to_numpy().astype(float)
    pipe = np.zeros((n, days + 200))
    first = p.on_order_units.to_numpy().astype(float)
    pipe[np.arange(n), first_arrival] += first
    served_t, dem_t, so_days, inv_val = np.zeros(n), np.zeros(n), np.zeros(n), np.zeros(n)
    first_so = np.full(n, -1)
    pos = []
    k = 0
    for t in range(days):
        on += pipe[:, t]
        d = demand_all[:, t]
        s = np.minimum(on, d)
        on -= s
        served_t += s
        dem_t += d
        short = s < d
        so_days += short
        first_so = np.where(short & (first_so < 0), t, first_so)
        inv_val += on * cost
        ip = on + pipe[:, t + 1 :].sum(axis=1)
        if policy == "optimized":
            trig = ip <= rop
            qty_all = q * np.maximum(1, np.ceil((rop - ip) / np.maximum(q, 1e-9)))
        else:
            trig = ((t % review_days) == stagger) & (ip < up_to)
            qty_all = np.ceil(np.maximum(up_to - ip, 0) / case) * case
        for i in np.where(trig & (qty_all > 0))[0]:
            k += 1
            qty = float(qty_all[i])
            lt_act = int(round(lt_draw[i, t]))
            pipe[i, t + lt_act] += qty
            value = qty * cost[i]
            pos.append(
                {
                    "po_id": f"APO-{k:05d}",
                    "po_date": as_of + pd.Timedelta(days=t),
                    "sku_id": p.sku_id.iat[i],
                    "supplier_id": p.supplier_id.iat[i],
                    "category_id": p.category_id.iat[i],
                    "quantity": int(qty),
                    "unit_price": float(cost[i]),
                    "po_value": float(value),
                    "expected_arrival": as_of + pd.Timedelta(days=t + int(round(lt_days[i]))),
                    "lead_days_expected": float(lt_days[i]),
                    "escalate_lead_time": bool(lt_days[i] > cfg["escalate_lead_time_days"]),
                    "auto_approved": bool(value < pol["auto_approve_limit_inr"]),
                    "rerouted": bool(p.rerouted.iat[i]),
                }
            )
    summary = pd.DataFrame(
        {
            "sku_id": p.sku_id,
            "policy": policy,
            "fill_rate": served_t / np.maximum(dem_t, 1e-9),
            "stockout_days": so_days,
            "first_stockout_day": first_so,
            "avg_inventory_value": inv_val / days,
            "unmet_units": dem_t - served_t,
            "lost_margin_inr": (dem_t - served_t) * (p.unit_price - p.unit_cost).to_numpy(),
        }
    )
    return summary, pd.DataFrame(pos)
