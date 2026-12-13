"""Strategic sourcing intelligence (Output 1): spend cube, Kraljic, negotiation leverage, contract pipeline,
TCO-driven award LP.

Cross-module inputs: supplier failure probability and scorecards (Output 4) move the Kraljic supply-risk
axis and the negotiation leverage; TCO (Output 4, itself carrying Output 3 quality and Output 6 freight)
drives the award LP; policy leakage (Output 4) prices the maverick lever; contract status explains why
replenishment auto-POs (Output 5) are flagged off-contract.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pulp
from sklearn.cluster import KMeans

from src.shared.solvers import get_lp_solver, new_var, solve, value

STRATEGY = {
    "Strategic": "Partnership: long-term agreement, joint cost-down, dual-source qualification, quarterly business review",
    "Leverage": "Competitive tender: e-auction / RFQ, consolidate volume on fewer suppliers, index-linked pricing",
    "Bottleneck": "Secure supply: safety stock, qualify an alternative, frame agreement with capacity reservation",
    "Non-critical": "Automate: catalogue / P-card buying, consolidate tail, minimise transaction cost",
}


# ----------------------------------------------------------------------------- spend cube
def spend_cube(po: pd.DataFrame, suppliers: pd.DataFrame, as_of: pd.Timestamp) -> pd.DataFrame:
    y = po[po.po_date >= as_of - pd.Timedelta(days=365)].merge(suppliers[["supplier_id", "supplier_name", "country", "state"]], on="supplier_id")
    y["quarter"] = y.po_date.dt.year.astype(str) + "-Q" + y.po_date.dt.quarter.astype(str)
    y["geography"] = np.where(y.country == "IN", "India - " + y.state, "Import - " + y.country)
    return y.groupby(["category_id", "supplier_id", "supplier_name", "geography", "quarter"], as_index=False).po_value.sum()


def hhi(po: pd.DataFrame, as_of: pd.Timestamp, threshold: float = 0.25) -> pd.DataFrame:
    y = po[po.po_date >= as_of - pd.Timedelta(days=365)]
    s = y.groupby(["category_id", "supplier_id"]).po_value.sum()
    share = s / s.groupby(level=0).transform("sum")
    out = (share**2).groupby(level=0).sum().rename("hhi").reset_index()
    out["suppliers_active"] = s.groupby(level=0).size().values
    out["top_share"] = share.groupby(level=0).max().values
    out["concentration_flag"] = out.hhi > threshold
    return out


def pvm(po: pd.DataFrame) -> pd.DataFrame:
    """Exact price / volume / mix decomposition of the change in spend, 2025 vs 2024, per category.

    Volume = (Q1/Q0 - 1) x S0; Price = sum over continuing suppliers of q1 x (p1 - p0);
    Mix = residual (supplier share shifts, new and lost suppliers). Reconciles to the rupee.
    """
    p = po.assign(year=po.po_date.dt.year)
    g = p.groupby(["category_id", "year", "supplier_id"]).agg(v=("po_value", "sum"), q=("quantity", "sum")).reset_index()
    rows = []
    for cat, c in g.groupby("category_id"):
        a, b = c[c.year == 2024].set_index("supplier_id"), c[c.year == 2025].set_index("supplier_id")
        s0, s1, q0, q1 = a.v.sum(), b.v.sum(), a.q.sum(), b.q.sum()
        both = a.index.intersection(b.index)
        price = float(((b.v / b.q - a.v / a.q).loc[both] * b.q.loc[both]).sum())
        volume = float((q1 / q0 - 1) * s0) if q0 else 0.0
        rows.append(
            {
                "category_id": cat,
                "spend_2024": s0,
                "spend_2025": s1,
                "change": s1 - s0,
                "price_effect": price,
                "volume_effect": volume,
                "mix_effect": s1 - s0 - price - volume,
            }
        )
    return pd.DataFrame(rows)


def tail_spend(po: pd.DataFrame, as_of: pd.Timestamp, share: float = 0.20) -> pd.DataFrame:
    y = po[po.po_date >= as_of - pd.Timedelta(days=365)]
    s = y.groupby("supplier_id").po_value.sum().sort_values()
    cum = s.cumsum() / s.sum()
    tail = cum[cum <= share].index
    out = s.reset_index().rename(columns={"po_value": "spend_12m"})
    out["is_tail"] = out.supplier_id.isin(tail)
    return out


# ----------------------------------------------------------------------------- Kraljic
def _pct(x: pd.Series) -> pd.Series:
    return x.rank(pct=True) * 100


def kraljic(
    categories: pd.DataFrame,
    hh: pd.DataFrame,
    risk: pd.DataFrame,
    spend: pd.Series,
    suppliers: pd.DataFrame,
    countries: pd.DataFrame,
    sku_cogs: pd.Series,
) -> pd.DataFrame:
    """Supply risk x profit impact per category, percentile-ranked drivers (scale-invariant), split at 50.

    ``supply_risk_static`` is the classic desk score; ``supply_risk`` adds the live supplier-failure
    probability from Output 4, spend-weighted - the cross-module feed that can move a category's quadrant.
    """
    c = categories[["category_id", "category", "type", "eudr", "crit", "subst", "vol"]].merge(hh, on="category_id", how="left")
    sp = spend.rename("spend").reset_index().merge(suppliers[["supplier_id", "category_id", "country"]], on="supplier_id")
    sp = sp.merge(countries[["code", "country_risk"]], left_on="country", right_on="code").merge(
        risk[["supplier_id", "p_fail"]], on="supplier_id", how="left"
    )
    agg = (
        sp.groupby("category_id")
        .apply(
            lambda g: pd.Series(
                {
                    "annual_spend": g.spend.sum(),
                    "country_risk_w": np.average(g.country_risk, weights=g.spend + 1e-9),
                    "p_fail_w": np.average(g.p_fail.fillna(0), weights=g.spend + 1e-9),
                    "import_share": g.loc[g.country != "IN", "spend"].sum() / max(g.spend.sum(), 1e-9),
                }
            ),
            include_groups=False,
        )
        .reset_index()
    )
    c = c.merge(agg, on="category_id")
    c["cogs_share"] = c.category_id.map(sku_cogs / sku_cogs.sum()).fillna(0)
    static = (
        0.30 * _pct(c.hhi)
        + 0.25 * _pct(-c.subst)
        + 0.20 * _pct(c.country_risk_w)
        + 0.15 * _pct(c.import_share)
        + 0.10 * _pct(c.eudr.ne("").astype(float))
    )
    c["supply_risk_static"] = static
    c["supply_risk"] = 0.75 * static + 0.25 * _pct(c.p_fail_w)
    c["profit_impact"] = 0.45 * _pct(c.annual_spend) + 0.30 * _pct(c.crit) + 0.15 * _pct(c.cogs_share) + 0.10 * _pct(c.vol)

    def quad(r, ax):
        hi_r, hi_p = r[ax] >= 50, r.profit_impact >= 50
        return "Strategic" if hi_r and hi_p else ("Leverage" if hi_p else ("Bottleneck" if hi_r else "Non-critical"))

    c["quadrant_static"] = [quad(r, "supply_risk_static") for _, r in c.iterrows()]
    c["quadrant"] = [quad(r, "supply_risk") for _, r in c.iterrows()]
    c["moved_by_risk_feed"] = c.quadrant != c.quadrant_static
    c["strategy"] = c.quadrant.map(STRATEGY)
    km = KMeans(4, n_init=10, random_state=0).fit(c[["supply_risk", "profit_impact"]])
    c["kmeans_cluster"] = km.labels_
    agree = c.groupby("kmeans_cluster").quadrant.agg(lambda q: q.value_counts().iloc[0]).sum() / len(c)
    c.attrs["kmeans_agreement"] = float(agree)
    return c


# ----------------------------------------------------------------------------- negotiation
TACTICS = {
    "Buyer-favourable": "Run a competitive event; anchor on benchmark; trade volume for price and terms",
    "Balanced": "Joint value engineering; multi-year deal with indexation; trade forecast visibility for price",
    "Supplier-favourable": "Protect supply: capacity reservation, longer term, qualify an alternative before negotiating",
}


def leverage(
    suppliers: pd.DataFrame,
    latest: pd.DataFrame,
    risk: pd.DataFrame,
    kj: pd.DataFrame,
    spend: pd.Series,
    contracts: pd.DataFrame,
    monthly: pd.DataFrame,
    as_of: pd.Timestamp,
    top_n: int = 30,
) -> pd.DataFrame:
    s = suppliers.merge(spend.rename("spend").reset_index(), on="supplier_id").nlargest(top_n, "spend")
    s = (
        s.merge(latest[["supplier_id", "grade", "score"]], on="supplier_id", how="left")
        .merge(kj[["category_id", "hhi", "quadrant", "subst"]], on="category_id")
        .merge(risk[["supplier_id", "p_fail"]], on="supplier_id", how="left")
    )
    qualified = latest[latest.grade.isin(["A", "B"])].groupby("category_id").size()
    s["qualified_alternatives"] = s.category_id.map(qualified).fillna(0) - s.grade.isin(["A", "B"]).astype(int)
    util = monthly.sort_values("month_end").groupby("supplier_id").capacity_utilisation.last()
    s["capacity_util"] = s.supplier_id.map(util)
    end = contracts[contracts.end_date >= as_of].groupby("supplier_id").end_date.max()
    s["months_left"] = ((s.supplier_id.map(end) - as_of).dt.days / 30.4).fillna(0)
    s["spend_share_of_category"] = s.spend / s.category_id.map(spend.groupby(suppliers.set_index("supplier_id").category_id).sum())
    clip = lambda x: np.clip(x, 1, 10)  # noqa: E731
    s["buyer_leverage"] = clip(
        1
        + 1.2 * np.minimum(s.qualified_alternatives, 4)
        + 0.4 * s.subst
        + 1.2 * (s.grade.isin(["C", "D"]))
        + 1.0 * (s.months_left < 6)
        + 1.5 * s.customer_concentration
    )
    s["supplier_leverage"] = clip(
        1
        + 5.0 * np.clip(s.capacity_util - 0.5, 0, 0.5)
        + 2.5 * s.unique_ip
        + 6 * s.hhi
        + 2.5 * (1 - s.customer_concentration)
        + 1.5 * (s.spend_share_of_category > 0.5)
    )
    s["net_leverage"] = s.buyer_leverage - s.supplier_leverage
    s["position"] = np.select([s.net_leverage > 2, s.net_leverage < -2], ["Buyer-favourable", "Supplier-favourable"], "Balanced")
    s["tactic"] = s.position.map(TACTICS)
    return s[
        [
            "supplier_id",
            "supplier_name",
            "category_id",
            "quadrant",
            "spend",
            "grade",
            "p_fail",
            "qualified_alternatives",
            "capacity_util",
            "months_left",
            "buyer_leverage",
            "supplier_leverage",
            "net_leverage",
            "position",
            "tactic",
        ]
    ]


# ----------------------------------------------------------------------------- contracts
def contract_pipeline(contracts: pd.DataFrame, suppliers: pd.DataFrame, risk: pd.DataFrame, as_of: pd.Timestamp, capture: float) -> pd.DataFrame:
    c = contracts.merge(suppliers[["supplier_id", "supplier_name"]], on="supplier_id").merge(
        risk[["supplier_id", "p_fail", "band"]], on="supplier_id", how="left"
    )
    c["days_to_expiry"] = (c.end_date - as_of).dt.days
    c["urgency"] = np.select(
        [c.days_to_expiry < 0, c.days_to_expiry <= 90, c.days_to_expiry <= 180, c.days_to_expiry <= 365],
        ["Expired", "Critical", "High", "Medium"],
        "Low",
    )
    c["savings_opportunity_inr"] = c.annual_value_inr * c.price_vs_benchmark * capture
    w = {"Expired": 1.0, "Critical": 1.0, "High": 0.8, "Medium": 0.6, "Low": 0.3}
    c["priority_score"] = c.savings_opportunity_inr * c.urgency.map(w)
    c["action"] = np.where(
        c.band.eq("High"),
        "Re-source (supplier at high failure risk)",
        np.where(c.price_vs_benchmark > 0.05, "Renegotiate to benchmark", "Renew / index-link"),
    )
    c["expiry_quarter"] = np.where(c.days_to_expiry < 0, "Expired", c.end_date.dt.year.astype(str) + "-Q" + c.end_date.dt.quarter.astype(str))
    return c.sort_values("priority_score", ascending=False).reset_index(drop=True)


# ----------------------------------------------------------------------------- award LP
def award_lp(tco: pd.DataFrame, risk: pd.DataFrame, monthly: pd.DataFrame, max_shift: float = 0.20, cap: float = 0.60) -> pd.DataFrame:
    """Re-allocate each category's spend to minimise total TCO (PuLP LP).

    Constraints: blocked suppliers get zero share; every supplier moves at most +-max_shift from today;
    no supplier exceeds the concentration cap (keeps every category dual-sourced); growth limited by
    spare capacity (1 - utilisation).
    """
    t = tco.merge(risk[["supplier_id", "blocked"]], on="supplier_id", how="left")
    util = monthly.sort_values("month_end").groupby("supplier_id").capacity_utilisation.last()
    t["util"] = t.supplier_id.map(util).fillna(0.8)
    rows = []
    for cat, g in t.groupby("category_id"):
        g = g[g.annual_spend_inr > 0].reset_index(drop=True)
        total = g.annual_spend_inr.sum()
        if len(g) < 2 or total <= 0:
            continue
        cur = (g.annual_spend_inr / total).to_numpy()
        prob = pulp.LpProblem(f"award_{cat}", pulp.LpMinimize)
        x = [new_var(prob, f"s{i}", 0, 1) for i in range(len(g))]
        prob += pulp.lpSum(x[i] * float(g.tco.iat[i]) for i in range(len(g)))
        prob += pulp.lpSum(x) == 1
        for i in range(len(g)):
            headroom = max(0.0, (1 - g.util.iat[i]) / max(g.util.iat[i], 1e-9)) * cur[i]
            ub = 0.0 if bool(g.blocked.iat[i]) else min(cap, cur[i] + max_shift, cur[i] + headroom + 0.02)
            prob += x[i] <= max(ub, 0.0)
            prob += x[i] >= (0.0 if bool(g.blocked.iat[i]) else max(0.0, cur[i] - max_shift))
        status = solve(prob, get_lp_solver())
        if status not in ("Optimal", "OPTIMAL"):
            continue
        new = np.array([value(v) for v in x])
        for i in range(len(g)):
            rows.append(
                {
                    "category_id": cat,
                    "supplier_id": g.supplier_id.iat[i],
                    "supplier_name": g.supplier_name.iat[i],
                    "current_share": cur[i],
                    "new_share": new[i],
                    "tco": g.tco.iat[i],
                    "blocked": bool(g.blocked.iat[i]),
                    "category_spend": total,
                }
            )
    out = pd.DataFrame(rows)
    # category saving = spend x (1 - new weighted TCO / current weighted TCO)
    cat = (
        out.groupby("category_id")
        .apply(lambda d: d.category_spend.iat[0] * (1 - (d.new_share * d.tco).sum() / (d.current_share * d.tco).sum()), include_groups=False)
        .rename("category_saving_inr")
    )
    return out.merge(cat, on="category_id")
