"""EUDR / HREDD due-diligence tracker (Output 4, Module 5).

networkx graph: Buyer -> Tier 1 supplier -> Tier 2 processor -> origin plot, for the five EUDR
commodities present in the spend (natural rubber, oil palm derivatives, wood packaging, cattle
leather). Checks per chain: plot geolocation, certification for the commodity (FSC / RSPO / LWG),
deforestation-free evidence, certificate expiry (90 / 60 / 30 days) and HREDD enhanced due diligence
where the origin country's Freedom House score is below the threshold.
"""

from __future__ import annotations

import networkx as nx
import numpy as np
import pandas as pd


def assess(
    chains: pd.DataFrame, suppliers: pd.DataFrame, countries: pd.DataFrame, spend: pd.Series, as_of: pd.Timestamp, pol: dict
) -> tuple[pd.DataFrame, nx.DiGraph, dict]:
    c = chains.merge(countries[["code", "freedom_house"]], left_on="origin_country", right_on="code").merge(
        suppliers[["supplier_id", "supplier_name", "country"]], on="supplier_id"
    )
    days = (c.cert_expiry - as_of).dt.days
    c["days_to_expiry"] = days
    c["cert_status"] = np.select(
        [c.certification == "", days < 0, days <= 30, days <= 60, days <= 90],
        ["Uncertified", "Expired", "<=30 days", "<=60 days", "<=90 days"],
        "Valid",
    )
    c["edd_required"] = c.freedom_house < pol["hredd_freedom_house_threshold"]
    c["gap"] = (~c.geolocated) | (~c.deforestation_free_evidence) | c.cert_status.isin(["Uncertified", "Expired"])
    c["gap_reasons"] = [
        ", ".join(
            r
            for r, f in (
                ("no geolocation", not g),
                ("no deforestation-free evidence", not d),
                ("certificate " + s.lower(), s in ("Uncertified", "Expired")),
            )
            if f
        )
        for g, d, s in zip(c.geolocated, c.deforestation_free_evidence, c.cert_status, strict=True)
    ]
    vol = c.groupby("supplier_id").volume_t_year.transform("sum")
    c["spend_at_risk_inr"] = np.where(c.gap, c.supplier_id.map(spend).fillna(0) * c.volume_t_year / vol, 0.0)

    g = nx.DiGraph()
    g.add_node("BACL", layer=0, kind="buyer")
    for r in c.itertuples():
        g.add_node(r.supplier_id, layer=1, kind="tier1", label=r.supplier_name)
        g.add_node(r.tier2_processor, layer=2, kind="tier2")
        g.add_node(r.chain_id, layer=3, kind="origin", country=r.origin_country, gap=bool(r.gap), edd=bool(r.edd_required))
        g.add_edge("BACL", r.supplier_id)
        g.add_edge(r.supplier_id, r.tier2_processor)
        g.add_edge(r.tier2_processor, r.chain_id, volume=r.volume_t_year)
    summary = {
        "chains": int(len(c)),
        "volume_t": float(c.volume_t_year.sum()),
        "geolocated_share": float(c.loc[c.geolocated, "volume_t_year"].sum() / c.volume_t_year.sum()),
        "compliant_share": float(c.loc[~c.gap, "volume_t_year"].sum() / c.volume_t_year.sum()),
        "gaps": int(c.gap.sum()),
        "edd_chains": int(c.edd_required.sum()),
        "expiring_90d": int(c.cert_status.isin(["<=30 days", "<=60 days", "<=90 days"]).sum()),
        "expired": int((c.cert_status == "Expired").sum()),
        "spend_at_risk_inr": float(c.spend_at_risk_inr.sum()),
        "graph_nodes": g.number_of_nodes(),
        "graph_edges": g.number_of_edges(),
        "traced_to_origin": all(nx.has_path(g, "BACL", n) for n, d in g.nodes(data=True) if d.get("kind") == "origin"),
    }
    return c, g, summary
