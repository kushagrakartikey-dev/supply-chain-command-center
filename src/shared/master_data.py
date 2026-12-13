"""Unified synthetic master data layer.

One fictitious company (Bharat Auto Components Ltd) with ONE set of keys shared by every module:
calendar weeks, procurement categories, suppliers, SKUs, plant, depots, delivery points and fleet.
Transactions (weekly demand, purchase orders, receipts, incoming inspection, process measurements,
customer orders, contracts, EUDR chains) are generated causally from latent supplier and SKU traits,
so the analytics have genuine signal to find:

* supplier latent quality drives on-time delivery, incoming Cpk, financial health and failure hazard;
* planted supplier failures are preceded by 3-6 months of deterioration (two are force-majeure, with
  no warning), and six suppliers are deteriorating at the analysis date (hidden ground truth);
* demand carries trend, family seasonality, Indian festival peaks, promotions and stockout censoring;
* the sub-assembly line carries an assignable cause (Machine 3 / Shift C) and tool-wear drift (Machine 5).

Everything is generated under one seed; the same seed always yields byte-identical tables.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, fields
from pathlib import Path

import numpy as np
import pandas as pd

from .config import Settings
from .geo import cross_distance_km

FESTIVALS = {  # week-start Monday -> (name, demand uplift)
    "2024-09-02": ("Ganesh Chaturthi", 1.12),
    "2024-09-30": ("Navratri", 1.15),
    "2024-10-07": ("Dussehra", 1.18),
    "2024-10-21": ("Pre-Diwali", 1.22),
    "2024-10-28": ("Diwali", 1.35),
    "2025-03-10": ("Holi", 1.06),
    "2025-08-25": ("Ganesh Chaturthi", 1.12),
    "2025-09-22": ("Navratri", 1.15),
    "2025-09-29": ("Dussehra", 1.18),
    "2025-10-13": ("Pre-Diwali", 1.22),
    "2025-10-20": ("Diwali", 1.35),
    "2026-01-12": ("Makar Sankranti", 1.05),
    "2026-03-02": ("Holi", 1.06),
    "2026-03-16": ("Gudi Padwa", 1.08),
}
FAMILY_COST = {  # median unit cost (INR), lognormal sigma, median weight (kg)
    "Brakes": (1100, 0.45, 1.8),
    "Filtration": (380, 0.45, 0.6),
    "Suspension": (1900, 0.5, 4.2),
    "Electricals": (1600, 0.6, 0.5),
    "Wiring": (1500, 0.45, 1.1),
    "Engine": (2800, 0.55, 3.0),
    "Bearings": (750, 0.5, 0.7),
    "Sealing & Hoses": (240, 0.5, 0.3),
    "Body & Trim": (900, 0.55, 1.4),
    "Lubricants": (780, 0.35, 4.5),
}
CATEGORY_COUNTRIES = {
    "CAT-STL": {"IN": 0.85, "CN": 0.15},
    "CAT-ALU": {"IN": 0.6, "CN": 0.25, "TH": 0.15},
    "CAT-FRG": {"IN": 0.9, "DE": 0.1},
    "CAT-BRG": {"IN": 0.35, "JP": 0.3, "DE": 0.2, "CN": 0.15},
    "CAT-RUB": {"IN": 0.4, "MY": 0.2, "TH": 0.15, "CI": 0.1, "VN": 0.15},
    "CAT-FST": {"IN": 0.85, "CN": 0.15},
    "CAT-SNS": {"IN": 0.25, "DE": 0.3, "JP": 0.25, "CN": 0.2},
    "CAT-WRH": {"IN": 0.8, "VN": 0.2},
    "CAT-PLS": {"IN": 0.7, "CN": 0.15, "VN": 0.15},
    "CAT-FRC": {"IN": 0.85, "CN": 0.15},
    "CAT-FIL": {"IN": 0.9, "TH": 0.1},
    "CAT-LUB": {"IN": 0.45, "MY": 0.3, "ID": 0.25},
    "CAT-PNT": {"IN": 0.85, "DE": 0.15},
    "CAT-PKG": {"IN": 0.55, "MM": 0.15, "CM": 0.15, "VN": 0.15},
    "CAT-LTH": {"IN": 0.5, "BR": 0.5},
    "CAT-MRO": {"IN": 1.0},
}
CATEGORY_WORD = {
    "CAT-STL": "Castings",
    "CAT-ALU": "Diecast",
    "CAT-FRG": "Forge",
    "CAT-BRG": "Bearings",
    "CAT-RUB": "Elastomers",
    "CAT-FST": "Fasteners",
    "CAT-SNS": "Sensortech",
    "CAT-WRH": "Harness Systems",
    "CAT-PLS": "Polymers",
    "CAT-FRC": "Friction",
    "CAT-FIL": "Filtration",
    "CAT-LUB": "Lubes",
    "CAT-PNT": "Coatings",
    "CAT-PKG": "Packaging",
    "CAT-LTH": "Trims",
    "CAT-MRO": "Industrial Supply",
}
NAME_STEMS = {
    "IN": [
        "Deccan",
        "Sahyadri",
        "Konkan",
        "Narmada",
        "Vidarbha",
        "Kaveri",
        "Aravali",
        "Malwa",
        "Saurashtra",
        "Coromandel",
        "Godavari",
        "Tapti",
        "Satpura",
        "Nilgiri",
        "Varuna",
        "Kalinga",
        "Chambal",
        "Indrayani",
        "Bhima",
        "Mahi",
    ],
    "CN": ["Ruixin", "Hongtai", "Jialian", "Xinrong", "Taiheng"],
    "DE": ["Rheinwerk", "Elbtal", "Nordring"],
    "JP": ["Kitaseiki", "Minamikogyo", "Higashiwa"],
    "TH": ["Siamtek", "Chaopraya"],
    "VN": ["Songhong", "Mekoviet"],
    "ID": ["Nusantara", "Sumatera"],
    "MY": ["Semenanjung", "Klangvale"],
    "CI": ["Lagunaire"],
    "BR": ["Cerradura", "Pampavale"],
    "MM": ["Ayeyar"],
    "CM": ["Sanagavert"],
}
SUFFIX = {
    "IN": "Pvt Ltd",
    "CN": "Co Ltd",
    "DE": "GmbH",
    "JP": "KK",
    "TH": "Co Ltd",
    "VN": "JSC",
    "ID": "PT",
    "MY": "Sdn Bhd",
    "CI": "SA",
    "BR": "Ltda",
    "MM": "Co Ltd",
    "CM": "SARL",
}
PROCESS_STEPS = [  # name, characteristic, target, LSL, USL, design Cpk, machine, input category
    ("Casting deburr", "Burr height (um)", 40.0, 20.0, 60.0, 1.20, "M1", "CAT-STL"),
    ("CNC rough machining", "Bore diameter (mm)", 25.00, 24.95, 25.05, 0.92, "M1", "CAT-STL"),
    ("CNC finish machining", "Surface roughness Ra (um)", 0.80, 0.40, 1.20, 1.05, "M2", "CAT-ALU"),
    ("Heat treatment", "Hardness (HRC)", 31.0, 28.0, 34.0, 1.10, "M2", "CAT-FRG"),
    ("Bearing press-fit", "Press force (kN)", 12.0, 10.0, 14.0, 0.88, "M3", "CAT-BRG"),
    ("Seal installation", "Seal compression (%)", 25.0, 20.0, 30.0, 0.95, "M3", "CAT-RUB"),
    ("Fastening & torque", "Torque (Nm)", 45.0, 41.0, 49.0, 1.15, "M4", "CAT-FST"),
    ("Sensor mounting", "Sensor air gap (mm)", 0.80, 0.60, 1.00, 0.85, "M4", "CAT-SNS"),
    ("Harness crimp check", "Crimp height (mm)", 1.65, 1.55, 1.75, 0.90, "M5", "CAT-WRH"),
    ("Painting & curing", "Film thickness (um)", 65.0, 55.0, 75.0, 0.98, "M5", "CAT-PNT"),
    ("Leak test", "Leak rate (cc/min)", 2.0, 0.0, 4.0, 0.80, "M6", "CAT-RUB"),
    ("Final inspection & pack", "Assembly height (mm)", 120.0, 119.4, 120.6, 1.25, "M6", "CAT-PKG"),
]
DEFECT_COST_INR = {
    "Porosity": 950,
    "Dimensional": 620,
    "Surface finish": 280,
    "Assembly torque": 410,
    "Leak test": 1250,
    "Contamination": 330,
    "Missing part": 520,
    "Labelling": 90,
}


@dataclass
class MasterData:
    calendar: pd.DataFrame
    countries: pd.DataFrame
    categories: pd.DataFrame
    suppliers: pd.DataFrame
    supplier_events: pd.DataFrame
    supplier_monthly: pd.DataFrame
    skus: pd.DataFrame
    demand: pd.DataFrame
    future_promos: pd.DataFrame
    buyers: pd.DataFrame
    po_lines: pd.DataFrame
    inspection: pd.DataFrame
    contracts: pd.DataFrame
    eudr_chains: pd.DataFrame
    customer_orders: pd.DataFrame
    process_steps: pd.DataFrame
    process_subgroups: pd.DataFrame
    process_defects: pd.DataFrame
    depots: pd.DataFrame
    plants: pd.DataFrame
    delivery_points: pd.DataFrame
    day_orders: pd.DataFrame
    fleet: pd.DataFrame
    mfc_candidates: pd.DataFrame
    category_price_index: pd.DataFrame
    inventory_snapshot: pd.DataFrame

    def tables(self) -> dict[str, pd.DataFrame]:
        return {f.name: getattr(self, f.name) for f in fields(self)}

    def save(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        for name, df in self.tables().items():
            df.to_parquet(directory / f"{name}.parquet", index=False)

    @classmethod
    def load(cls, directory: Path) -> MasterData:
        return cls(**{f.name: pd.read_parquet(directory / f"{f.name}.parquet") for f in fields(cls)})


class _Gen:
    def __init__(self, s: Settings):
        self.s = s
        self.rng = np.random.default_rng(s.seed)
        self.start = s.history_start
        self.as_of = s.as_of
        self.n_hist = int(s["run"]["history_weeks"])
        self.h = int(s["run"]["forecast_horizon_weeks"])

    # ------------------------------------------------------------------ reference
    def calendar(self) -> pd.DataFrame:
        weeks = pd.date_range(self.start, periods=self.n_hist + self.h, freq="W-MON")
        cal = pd.DataFrame({"week_start": weeks})
        cal["week_idx"] = np.arange(len(cal))
        cal["iso_year"] = cal.week_start.dt.isocalendar().year.astype(int)
        cal["week_of_year"] = cal.week_start.dt.isocalendar().week.astype(int)
        cal["month"] = cal.week_start.dt.month
        cal["quarter"] = cal.week_start.dt.quarter
        cal["year_quarter"] = cal.week_start.dt.year.astype(str) + "-Q" + cal.quarter.astype(str)
        cal["fiscal_year"] = np.where(
            cal.month >= 4, "FY" + (cal.week_start.dt.year + 1).astype(str).str[-2:], "FY" + cal.week_start.dt.year.astype(str).str[-2:]
        )
        keys = cal.week_start.dt.strftime("%Y-%m-%d")
        cal["festival"] = keys.map(lambda k: FESTIVALS.get(k, ("", 1.0))[0])
        cal["festival_uplift"] = keys.map(lambda k: FESTIVALS.get(k, ("", 1.0))[1])
        cal["is_history"] = cal.week_idx < self.n_hist
        return cal

    def countries(self) -> pd.DataFrame:
        return pd.DataFrame(self.s["countries"]).rename(columns={"fh": "freedom_house", "risk": "country_risk"})

    def categories(self) -> pd.DataFrame:
        cat = pd.DataFrame(self.s["categories"]).rename(columns={"id": "category_id", "name": "category"})
        cat["eudr"] = cat["eudr"].fillna("")
        cat["char"] = cat["char"].fillna("")
        return cat

    # ------------------------------------------------------------------ suppliers
    def suppliers(self, cat: pd.DataFrame, ctry: pd.DataFrame) -> pd.DataFrame:
        rng = self.rng
        hubs = pd.DataFrame(self.s["indian_supplier_hubs"])
        rows = []
        used: set[str] = set()
        sid = 0
        for _, c in cat.iterrows():
            pool = CATEGORY_COUNTRIES[c.category_id]
            codes, w = list(pool), np.array(list(pool.values()))
            # Dirichlet share of category spend: low alpha -> concentrated (bearings, sensors)
            alpha = 0.55 if c.subst <= 1 else (0.9 if c.subst <= 2 else 1.6)
            shares = rng.dirichlet(np.full(int(c.n_sup), alpha))
            for k in range(int(c.n_sup)):
                sid += 1
                code = str(rng.choice(codes, p=w / w.sum())) if k > 0 else ("IN" if "IN" in codes else codes[0])
                stem = rng.choice(NAME_STEMS[code])
                name = f"{stem} {CATEGORY_WORD[c.category_id]} {SUFFIX[code]}"
                while name in used:
                    stem = rng.choice(NAME_STEMS[code])
                    name = (
                        f"{stem} {CATEGORY_WORD[c.category_id]} {['Works', 'Industries', 'Components', 'Precision'][rng.integers(4)]} {SUFFIX[code]}"
                    )
                used.add(name)
                q = rng.normal()
                cr = ctry.set_index("code").loc[code]
                if code == "IN":
                    hub = hubs.iloc[rng.integers(len(hubs))]
                    lat, lon, state, city, road_km = hub.lat + rng.normal(0, 0.05), hub.lon + rng.normal(0, 0.05), hub.state, hub.city, float(hub.km)
                else:
                    lat, lon, state, city, road_km = cr.lat + rng.normal(0, 0.4), cr.lon + rng.normal(0, 0.4), "", cr["name"], 40.0
                base_lt = rng.uniform(6, 16) if code == "IN" else rng.uniform(9, 18)  # order-to-dispatch days
                rows.append(
                    {
                        "supplier_id": f"SUP-{sid:03d}",
                        "supplier_name": name,
                        "category_id": c.category_id,
                        "country": code,
                        "state": state,
                        "city": city,
                        "lat": round(float(lat), 4),
                        "lon": round(float(lon), 4),
                        "road_km_to_dc": road_km,
                        "latent_quality": q,
                        "spend_share": shares[k],
                        "base_otd": float(np.clip(0.93 + 0.035 * q + rng.normal(0, 0.012), 0.78, 0.995)),
                        "design_cpk": float(np.clip(1.18 + 0.33 * q + rng.normal(0, 0.12), 0.55, 2.2)),
                        "financial_health_base": float(np.clip(66 + 11 * q + rng.normal(0, 7), 18, 97)),
                        "esg_score": float(
                            np.clip(62 + 8 * rng.normal() + (8 if code in ("DE", "JP") else 0) - (12 if cr.freedom_house < 40 else 0), 18, 96)
                        ),
                        "service_score": float(np.clip(72 + 9 * q + rng.normal(0, 8), 30, 99)),
                        "capacity_util_base": float(np.clip(rng.uniform(0.55, 0.88) - 0.04 * q, 0.45, 0.97)),
                        "base_lead_time_days": round(float(base_lt), 1),
                        "transit_days_nominal": round(float(road_km / 380 + 0.5 if code == "IN" else cr.transit + 5), 1),
                        "lead_time_cv": float(np.clip(0.18 - 0.04 * q + (0.08 if code != "IN" else 0) + rng.normal(0, 0.03), 0.06, 0.45)),
                        "price_index": float(
                            np.clip(
                                1.0
                                + rng.normal(0, 0.04)
                                - {"CN": 0.09, "VN": 0.10, "TH": 0.05, "MY": 0.04, "ID": 0.06, "BR": 0.04, "MM": 0.12, "CM": 0.10}.get(code, 0.0)
                                + (0.05 if code in ("DE", "JP") else 0.0),
                                0.78,
                                1.2,
                            )
                        ),
                        "msme": bool(code == "IN" and rng.random() < 0.35),
                        "payment_terms_days": int(rng.choice([30, 45, 60, 90], p=[0.25, 0.35, 0.3, 0.1])),
                        "iatf16949": bool(c.type == "direct" and rng.random() < (0.55 + 0.15 * (q > 0))),
                        "customer_concentration": float(np.clip(rng.beta(2, 6) + (0.2 if c.subst <= 2 else 0), 0.03, 0.85)),
                        "unique_ip": bool(c.subst <= 1 and rng.random() < 0.6),
                    }
                )
        sup = pd.DataFrame(rows)
        # preferred list = the three largest suppliers by share in each category (incumbents)
        sup["preferred"] = sup.groupby("category_id")["spend_share"].rank(ascending=False) <= 3
        return sup

    def supplier_events(self, sup: pd.DataFrame) -> pd.DataFrame:
        """Historic failures (labels for the risk model) and hidden current deteriorations (ground truth)."""
        rng = self.rng
        weak = sup.sort_values("latent_quality").supplier_id.tolist()
        hist = list(rng.choice(weak[:45], size=12, replace=False))
        remaining = [x for x in weak[:40] if x not in hist]
        current = list(rng.choice(remaining, size=6, replace=False))
        kinds = [
            "insolvency",
            "capacity collapse",
            "quality escape",
            "insolvency",
            "capacity collapse",
            "quality escape",
            "insolvency",
            "quality escape",
            "capacity collapse",
            "insolvency",
            "force majeure",
            "force majeure",
        ]
        rows = []
        lo, hi = pd.Timestamp("2024-05-01"), pd.Timestamp("2025-09-15")
        for i, s in enumerate(hist):
            fail = lo + pd.Timedelta(days=int(rng.integers(0, (hi - lo).days)))
            lead = 0 if kinds[i] == "force majeure" else int(rng.integers(110, 190))
            rows.append(
                {
                    "supplier_id": s,
                    "event_type": kinds[i],
                    "failure_date": fail,
                    "deterioration_start": fail - pd.Timedelta(days=lead),
                    "observed": True,
                }
            )
        for s in current:
            fail = self.as_of + pd.Timedelta(days=int(rng.integers(60, 150)))
            rows.append(
                {
                    "supplier_id": s,
                    "event_type": "deteriorating (hidden)",
                    "failure_date": fail,
                    "deterioration_start": self.as_of - pd.Timedelta(days=int(rng.integers(100, 150))),
                    "observed": False,
                }
            )
        return pd.DataFrame(rows)

    @staticmethod
    def stress(dates: pd.Series | pd.DatetimeIndex, ev: pd.Series | None) -> np.ndarray:
        """Deterioration intensity 0..1 ramping to failure, 1 for 60 days after, then 0.25 residual."""
        d = pd.to_datetime(pd.Series(dates)).to_numpy()
        if ev is None:
            return np.zeros(len(d))
        start, fail = np.datetime64(ev.deterioration_start), np.datetime64(ev.failure_date)
        span = max((fail - start) / np.timedelta64(1, "D"), 1.0)
        t = (d - start) / np.timedelta64(1, "D")
        out = np.clip(t / span, 0, 1) ** 1.3
        after = d >= fail
        since = (d - fail) / np.timedelta64(1, "D")
        out = np.where(after & (since <= 60), 1.0, out)
        out = np.where(after & (since > 60), 0.25, out)
        return out

    def supplier_monthly(self, sup: pd.DataFrame, ev: pd.DataFrame) -> pd.DataFrame:
        rng = self.rng
        months = pd.date_range(self.start, self.as_of, freq="ME")
        evi = ev.set_index("supplier_id")
        rows = []
        for _, s in sup.iterrows():
            e = evi.loc[s.supplier_id] if s.supplier_id in evi.index else None
            st = self.stress(months, e)
            drift = np.cumsum(rng.normal(0, 1.2, len(months)))
            fh = np.clip(s.financial_health_base + drift - 38 * st, 5, 99)
            cu = np.clip(s.capacity_util_base + rng.normal(0, 0.025, len(months)) + 0.16 * st, 0.35, 1.0)
            for m, f, c, x in zip(months, fh, cu, st, strict=True):
                rows.append(
                    {
                        "month_end": m,
                        "supplier_id": s.supplier_id,
                        "financial_health": round(float(f), 2),
                        "capacity_utilisation": round(float(c), 4),
                        "stress": round(float(x), 4),
                    }
                )
        return pd.DataFrame(rows)

    # ------------------------------------------------------------------ SKUs and demand
    def skus(self, sup: pd.DataFrame) -> pd.DataFrame:
        rng = self.rng
        fam = pd.DataFrame(self.s["product_families"])
        n = 500
        counts = np.floor(fam.share.to_numpy() * n).astype(int)
        counts[0] += n - counts.sum()
        rows, k = [], 0
        for (_, f), cnt in zip(fam.iterrows(), counts, strict=True):
            med, sig, wkg = FAMILY_COST[f.family]
            cands = sup[sup.category_id == f.category]
            weights = cands.spend_share.to_numpy() + 0.05
            for _ in range(cnt):
                k += 1
                prim = cands.iloc[rng.choice(len(cands), p=weights / weights.sum())]
                others = cands[cands.supplier_id != prim.supplier_id]
                dom = others[others.country == "IN"]
                backup = (dom if len(dom) else others).sample(1, random_state=int(rng.integers(1e9))).iloc[0]
                cost = float(np.exp(np.log(med) + rng.normal(0, sig)))
                rows.append(
                    {
                        "sku_id": f"SKU-{k:04d}",
                        "family": f.family,
                        "category_id": f.category,
                        "season_profile": f.season,
                        "primary_supplier_id": prim.supplier_id,
                        "backup_supplier_id": backup.supplier_id,
                        "unit_cost": round(cost, 2),
                        "unit_price": round(cost * rng.uniform(1.32, 1.62), 2),
                        "weight_kg": round(float(np.exp(np.log(wkg) + rng.normal(0, 0.35))), 3),
                        "case_pack": int(rng.choice([1, 2, 4, 6, 10, 12, 24], p=[0.2, 0.15, 0.2, 0.15, 0.12, 0.1, 0.08])),
                        "promo_eligible": bool(rng.random() < 0.4),
                        "variability": str(rng.choice(["X", "Y", "Z"], p=[0.52, 0.33, 0.15])),
                        "base_weekly_units": float(np.exp(rng.normal(3.45, 1.1))),
                        "growth": float(rng.normal(0.07, 0.08)),
                        "moq_weeks": float(rng.uniform(1.5, 4.0) if prim.country == "IN" else rng.uniform(4.0, 8.0)),
                    }
                )
        sk = pd.DataFrame(rows)
        sk["sku_name"] = sk.family + " part " + sk.sku_id.str[-4:]
        # supplier MOQ: weeks of typical demand (container economics for imports), in whole case packs
        base = np.where(sk.variability == "Z", 0.3, 1.0) * sk.base_weekly_units
        sk["moq"] = (np.maximum(1, np.ceil(sk.moq_weeks * base / sk.case_pack)) * sk.case_pack).astype(int)
        sk = sk.drop(columns="moq_weeks")
        return sk

    def season_factor(self, profile: str, woy: np.ndarray) -> np.ndarray:
        w = woy.astype(float)
        if profile == "monsoon":
            return 1 + 0.36 * np.exp(-0.5 * ((w - 31) / 5.5) ** 2)
        if profile == "summer":
            return 1 + 0.32 * np.exp(-0.5 * ((w - 18) / 4.5) ** 2)
        if profile == "festive":
            return 1 + 0.28 * np.exp(-0.5 * ((w - 41) / 4.0) ** 2)
        return 1 + 0.05 * np.sin(2 * np.pi * (w - 10) / 52)

    def demand(self, sk: pd.DataFrame, cal: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
        rng = self.rng
        T = len(cal)
        woy = cal.week_of_year.to_numpy()
        fest = cal.festival_uplift.to_numpy()
        t = cal.week_idx.to_numpy()
        frames, promos = [], []
        noise_sd = {"X": 0.11, "Y": 0.25, "Z": 0.45}
        for _, r in sk.iterrows():
            season = self.season_factor(r.season_profile, woy)
            trend = (1 + r.growth) ** (t / 52)
            promo = np.zeros(T, dtype=bool)
            if r.promo_eligible:
                promo = rng.random(T) < 0.07
            uplift = np.where(promo, rng.uniform(1.25, 1.6, T), 1.0)
            lam = (
                r.base_weekly_units
                * season
                * trend
                * fest
                * uplift
                * np.exp(rng.normal(0, noise_sd[r.variability], T) - noise_sd[r.variability] ** 2 / 2)
            )
            if r.variability == "Z":  # intermittent slow movers
                lam = 0.3 * lam * (rng.random(T) < 0.55) / 0.55
            d = rng.poisson(lam)
            so = (rng.random(T) < 0.025) & (cal.is_history.to_numpy())
            sales = np.where(so, np.floor(d * rng.uniform(0.3, 0.8, T)), d).astype(int)
            frames.append(
                pd.DataFrame({"week_idx": t, "sku_id": r.sku_id, "demand_true": d, "sales": sales, "stockout_flag": so, "promo_flag": promo})
            )
        dem = pd.concat(frames, ignore_index=True).merge(cal[["week_idx", "week_start", "is_history"]], on="week_idx")
        fut = dem[~dem.is_history][["week_idx", "week_start", "sku_id", "promo_flag"]].reset_index(drop=True)
        promos.append(fut)
        hist = dem[dem.is_history].drop(columns=["is_history"]).reset_index(drop=True)
        return hist, promos[0]

    # ------------------------------------------------------------------ procurement transactions
    def category_price_index(self, cat: pd.DataFrame) -> pd.DataFrame:
        rng = self.rng
        months = pd.date_range(self.start, self.as_of, freq="MS")
        rows = []
        for _, c in cat.iterrows():
            drift = {"CAT-STL": 0.004, "CAT-ALU": 0.006, "CAT-RUB": 0.007, "CAT-LUB": 0.005}.get(c.category_id, 0.002)
            idx = 100 * np.exp(np.cumsum(rng.normal(drift, c.vol / 3.5, len(months))))
            rows += [{"month": m, "category_id": c.category_id, "price_index": round(float(v), 3)} for m, v in zip(months, idx, strict=True)]
        return pd.DataFrame(rows)

    def buyers(self) -> pd.DataFrame:
        rng = self.rng
        depts = self.s["departments"]
        first = [
            "Aarav",
            "Diya",
            "Rohan",
            "Meera",
            "Kabir",
            "Ananya",
            "Vikram",
            "Isha",
            "Arjun",
            "Nisha",
            "Siddharth",
            "Pooja",
            "Rahul",
            "Kavya",
            "Aditya",
            "Sneha",
            "Karan",
            "Tanvi",
        ]
        last = [
            "Patil",
            "Iyer",
            "Deshmukh",
            "Nair",
            "Kulkarni",
            "Shah",
            "Rao",
            "Joshi",
            "Menon",
            "Gupta",
            "Pawar",
            "Bhat",
            "Kapoor",
            "Reddy",
            "Sawant",
            "Das",
            "Mehta",
            "Chavan",
        ]
        n = int(self.s["buyers"])
        rogue = set(rng.choice(n, 3, replace=False))
        return pd.DataFrame(
            {
                "buyer_id": [f"BYR-{i + 1:02d}" for i in range(n)],
                "buyer_name": [f"{first[i]} {last[(i * 7) % len(last)]}" for i in range(n)],
                "department": [depts[i % len(depts)] for i in range(n)],
                "maverick_propensity": [0.30 if i in rogue else float(rng.uniform(0.02, 0.09)) for i in range(n)],
            }
        )

    def po_lines(self, cat, sup, ev, buyers, cpi) -> pd.DataFrame:
        rng = self.rng
        pol = self.s["procurement_policy"]
        days = pd.bdate_range(self.start, self.as_of - pd.Timedelta(days=1))
        evi = ev.set_index("supplier_id")
        cpi_m = cpi.set_index(["category_id", "month"]).price_index
        rows = []
        po_id = 0
        dept_cat = {
            "Production": None,
            "Aftermarket": None,
            "Maintenance": {"CAT-MRO", "CAT-LUB", "CAT-PNT"},
            "Quality": {"CAT-SNS", "CAT-MRO"},
            "Logistics": {"CAT-PKG", "CAT-MRO"},
            "Admin": {"CAT-MRO", "CAT-PKG"},
        }
        for _, c in cat.iterrows():
            cs = sup[sup.category_id == c.category_id].reset_index(drop=True)
            total = c.spend_cr * 1e7 * 2 * 1.0  # two years
            n_po = int(np.clip(110 * (c.spend_cr**0.62), 120, 1400))
            mean_val = total / n_po
            # spend shares with a small share leaking to non-preferred suppliers
            p = cs.spend_share.to_numpy()
            p = p / p.sum()
            elig = [b for b in buyers.itertuples() if dept_cat[b.department] is None or c.category_id in dept_cat[b.department]]
            for _ in range(n_po):
                po_id += 1
                s = cs.iloc[rng.choice(len(cs), p=p)]
                b = elig[rng.integers(len(elig))]
                d = days[rng.integers(len(days))]
                val = float(mean_val * np.exp(rng.normal(-0.5, 1.0)))
                month = d.to_period("M").to_timestamp()
                idx = cpi_m.get((c.category_id, month), 100.0) / 100.0
                list_price = round(float(1000 * idx * s.price_index * rng.uniform(0.97, 1.03)), 2)
                contract_price = round(float(1000 * idx * s.price_index * 0.985), 2)
                maverick = rng.random() < b.maverick_propensity
                on_contract = bool(rng.random() < (0.45 if maverick else 0.95))
                if on_contract:  # call-off at contract price; mavericks sometimes accept a price creep
                    unit_price = contract_price * (rng.uniform(1.04, 1.14) if (maverick and rng.random() < 0.5) else rng.uniform(0.997, 1.006))
                else:  # spot buy at list price (or worse)
                    unit_price = list_price * (rng.uniform(1.03, 1.12) if maverick else 1.0)
                qty = max(1, int(round(val / unit_price)))
                value = qty * unit_price
                quotes = int(
                    3
                    if value < pol["three_quote_threshold_inr"] and rng.random() < 0.5
                    else (rng.choice([1, 2]) if maverick and rng.random() < 0.6 else rng.choice([3, 3, 4]))
                )
                e = evi.loc[s.supplier_id] if s.supplier_id in evi.index else None
                st = float(self.stress(pd.DatetimeIndex([d]), e)[0])
                otd = s.base_otd - 0.45 * st
                lt = s.base_lead_time_days
                late = rng.random() > otd
                delay = rng.normal(0, lt * s.lead_time_cv * 0.5) + (rng.uniform(2, 9) + 14 * st if late else 0)
                dispatch_lt = max(0.4 * lt, lt + delay)
                if s.country == "IN":
                    transit = (s.road_km_to_dc / 380 + 0.5) * float(np.exp(rng.normal(0, 0.22))) + (rng.uniform(0.5, 2) if rng.random() < 0.08 else 0)
                else:
                    transit = (s.transit_days_nominal - 5) * float(np.exp(rng.normal(0, 0.10))) + float(rng.gamma(3.0, 1.6))
                actual_lt = dispatch_lt + transit
                promise = lt + s.transit_days_nominal + max(1.5, 0.15 * (lt + s.transit_days_nominal))  # quoted with slack
                fill = 1.0 if rng.random() < (0.96 - 0.4 * st) else rng.uniform(0.75, 0.97)
                terms = int(s.payment_terms_days)
                pay_delay = rng.normal(-1, 2.5) + (rng.uniform(10, 45) if rng.random() < (0.12 if s.msme else 0.05) else 0)
                rows.append(
                    {
                        "po_id": f"PO-{po_id:06d}",
                        "po_date": d,
                        "supplier_id": s.supplier_id,
                        "category_id": c.category_id,
                        "buyer_id": b.buyer_id,
                        "department": b.department,
                        "quantity": qty,
                        "unit_price": round(unit_price, 2),
                        "contract_price": contract_price,
                        "list_price": list_price,
                        "po_value": round(value, 2),
                        "quotes": quotes,
                        "on_contract": on_contract,
                        "preferred_supplier": bool(s.preferred),
                        "payment_terms_days": terms,
                        "promised_lead_days": round(promise, 1),
                        "promised_date": d + pd.Timedelta(days=float(promise)),
                        "dispatch_date": d + pd.Timedelta(days=float(dispatch_lt)),
                        "receipt_date": d + pd.Timedelta(days=float(actual_lt)),
                        "received_qty": int(round(qty * fill)),
                        "invoice_date": d + pd.Timedelta(days=float(actual_lt) + 1),
                        "paid_date": d + pd.Timedelta(days=float(actual_lt) + 1 + terms + max(-5.0, pay_delay)),
                        "maverick_truth": bool(maverick),
                    }
                )
        po = pd.DataFrame(rows)
        # planted split-PO behaviour: rogue buyers split large requirements into 2-3 POs just under the limit
        lim = pol["approval_limit_inr"]
        rogue = buyers[buyers.maverick_propensity >= 0.25].buyer_id.tolist()
        extra = []
        for k in range(36):
            base = po[(po.buyer_id == rogue[k % len(rogue)])].sample(1, random_state=k).iloc[0]
            parts = int(rng.integers(2, 4))
            for _ in range(parts):
                po_id += 1
                r = base.copy()
                shift = pd.Timedelta(days=int(rng.integers(0, 5)))  # the whole PO timeline moves together
                r["po_id"] = f"PO-{po_id:06d}"
                for c in ("po_date", "promised_date", "dispatch_date", "receipt_date", "invoice_date", "paid_date"):
                    r[c] = base[c] + shift
                r["po_value"] = round(lim * rng.uniform(0.82, 0.98), 2)
                r["quantity"] = max(1, int(r.po_value / r.unit_price))
                r["received_qty"] = int(round(r.quantity * base.received_qty / max(base.quantity, 1)))  # same fill ratio as the parent
                r["maverick_truth"] = True
                extra.append(r)
        po = pd.concat([po, pd.DataFrame(extra)], ignore_index=True).sort_values("po_date").reset_index(drop=True)
        po = po[po.po_date < self.as_of].reset_index(drop=True)
        return po

    def inspection(self, cat, sup, ev) -> pd.DataFrame:
        rng = self.rng
        months = pd.date_range(self.start, self.as_of, freq="ME")
        evi = ev.set_index("supplier_id")
        rows = []
        n = int(self.s["process"]["subgroup_size"])
        for _, s in sup.merge(cat[["category_id", "char", "lsl", "usl"]], on="category_id").iterrows():
            if not s.char:
                continue
            e = evi.loc[s.supplier_id] if s.supplier_id in evi.index else None
            st = self.stress(months, e)
            tol = s.usl - s.lsl
            mid = (s.usl + s.lsl) / 2
            sigma = tol / (6 * s.design_cpk) * 0.85
            offset = rng.normal(0, 0.35) * sigma
            for m, x in zip(months, st, strict=True):
                sg = sigma * (1 + 0.9 * x)
                vals = rng.normal(mid + offset + 1.2 * x * sigma, sg, n)
                rows.append(
                    {
                        "lot_month": m,
                        "supplier_id": s.supplier_id,
                        "category_id": s.category_id,
                        "characteristic": s.char,
                        "lsl": s.lsl,
                        "usl": s.usl,
                        **{f"x{i + 1}": round(float(v), 5) for i, v in enumerate(vals)},
                        "lot_size": int(rng.integers(800, 6000)),
                    }
                )
        return pd.DataFrame(rows)

    def contracts(self, sup, po) -> pd.DataFrame:
        rng = self.rng
        spend = po.groupby("supplier_id").po_value.sum() / 2
        pick = sup.sort_values("spend_share", ascending=False).supplier_id.tolist()
        rows = []
        for i in range(200):
            s = sup.set_index("supplier_id").loc[pick[i % len(pick)]]
            sid = pick[i % len(pick)]
            start = self.as_of - pd.Timedelta(days=int(rng.integers(200, 1100)))
            end = self.as_of + pd.Timedelta(days=int(rng.integers(-60, 560)))
            share = rng.uniform(0.25, 0.75) if i >= len(pick) else rng.uniform(0.5, 0.95)
            rows.append(
                {
                    "contract_id": f"CTR-{i + 1:03d}",
                    "supplier_id": sid,
                    "category_id": s.category_id,
                    "start_date": start,
                    "end_date": end,
                    "annual_value_inr": round(float(spend.get(sid, 1e6) * share), 0),
                    "price_vs_benchmark": round(float(np.clip(rng.gamma(2.2, 0.028) + (s.price_index - 1) * 0.3, 0.0, 0.2)), 4),
                    "auto_renew": bool(rng.random() < 0.3),
                    "term_months": int(rng.choice([12, 24, 36])),
                }
            )
        return pd.DataFrame(rows)

    def eudr_chains(self, cat, sup, ctry) -> pd.DataFrame:
        rng = self.rng
        cert_for = {"rubber": "FSC", "oil_palm": "RSPO", "wood": "FSC", "cattle": "LWG"}
        origins = {
            "rubber": ["IN", "TH", "MY", "CI", "VN", "ID"],
            "oil_palm": ["ID", "MY"],
            "wood": ["IN", "MM", "CM", "VN", "BR"],
            "cattle": ["BR", "IN"],
        }
        cmap = ctry.set_index("code")
        rows, k = [], 0
        for _, s in sup.merge(cat[["category_id", "eudr"]], on="category_id").iterrows():
            if not s.eudr:
                continue
            for _ in range(int(rng.integers(2, 5))):
                k += 1
                o = str(rng.choice(origins[s.eudr]))
                fh = cmap.loc[o].freedom_house
                geo = rng.random() < (0.95 if fh >= 50 else 0.72)
                certified = rng.random() < (0.85 if fh >= 50 else 0.6)
                expiry = self.as_of + pd.Timedelta(days=int(rng.integers(-40, 700))) if certified else pd.NaT
                rows.append(
                    {
                        "chain_id": f"CHN-{k:03d}",
                        "supplier_id": s.supplier_id,
                        "commodity": s.eudr,
                        "tier2_processor": f"{o}-P{int(rng.integers(10, 99))}",
                        "origin_country": o,
                        "origin_lat": round(float(cmap.loc[o].lat + rng.normal(0, 1.2)), 4),
                        "origin_lon": round(float(cmap.loc[o].lon + rng.normal(0, 1.2)), 4),
                        "geolocated": bool(geo),
                        "certification": cert_for[s.eudr] if certified else "",
                        "cert_expiry": expiry,
                        "deforestation_free_evidence": bool(geo and rng.random() < 0.9),
                        "volume_t_year": round(float(rng.gamma(2.0, 60)), 1),
                    }
                )
        return pd.DataFrame(rows)

    def customer_orders(self, sk, dp) -> pd.DataFrame:
        rng = self.rng
        days = pd.date_range("2025-01-01", self.as_of - pd.Timedelta(days=1), freq="D")
        n = 6200
        d = days[rng.integers(0, len(days), n)]
        month = d.month
        channel = rng.choice(["Workshops", "Retailers", "E-commerce", "OEM dealers"], n, p=[0.45, 0.25, 0.18, 0.12])
        stress = np.where(month == 7, 0.10, 0.0) + np.where(month == 10, 0.07, 0.0)  # monsoon floods, Diwali peak
        ontime = rng.random(n) > (0.045 + stress + np.where(channel == "E-commerce", 0.02, 0))
        infull = rng.random(n) > (0.035 + stress * 0.6)
        pts = dp.sample(n, replace=True, random_state=int(rng.integers(1e9)))
        return (
            pd.DataFrame(
                {
                    "order_id": [f"SO-{i + 1:05d}" for i in range(n)],
                    "order_date": d,
                    "channel": channel,
                    "sku_id": sk.sku_id.sample(n, replace=True, random_state=int(rng.integers(1e9))).to_numpy(),
                    "point_id": pts.point_id.to_numpy(),
                    "depot_id": pts.depot_id.to_numpy(),
                    "promised_days": rng.choice([1, 2, 3], n, p=[0.5, 0.35, 0.15]),
                    "on_time": ontime,
                    "in_full": infull,
                }
            )
            .sort_values("order_date")
            .reset_index(drop=True)
        )

    # ------------------------------------------------------------------ process line
    def process(self) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
        rng = self.rng
        steps = pd.DataFrame(
            PROCESS_STEPS, columns=["step_name", "characteristic", "target", "lsl", "usl", "design_cpk", "machine", "input_category"]
        )
        steps.insert(0, "step", np.arange(1, len(steps) + 1))
        steps["va_min"] = [1.2, 3.5, 4.0, 9.0, 1.5, 1.8, 2.2, 1.6, 1.4, 7.5, 2.0, 1.8]
        steps["nva_min"] = [2.5, 4.0, 3.0, 6.0, 2.5, 2.0, 2.5, 3.0, 2.0, 5.0, 4.5, 3.5]
        steps["wip_units"] = [12, 18, 10, 45, 8, 9, 7, 10, 6, 30, 14, 22]  # queue in front of each step
        steps["machine_age_years"] = steps.machine.map({"M1": 9, "M2": 6, "M3": 12, "M4": 4, "M5": 8, "M6": 3})
        days = pd.date_range(self.start, self.as_of - pd.Timedelta(days=1), freq="D")
        shifts = self.s["process"]["shifts"]
        n = int(self.s["process"]["subgroup_size"])
        doy = days.dayofyear.to_numpy()
        humidity = 60 + 25 * np.exp(-0.5 * ((doy - 205) / 35) ** 2) + rng.normal(0, 4, len(days))
        frames, dfr = [], []
        for _, st in steps.iterrows():
            tol = st.usl - st.lsl
            sigma = tol / (6 * st.design_cpk)
            for sh in shifts:
                D = len(days)
                mean = np.full(D, st.target + rng.normal(0, 0.15) * sigma)
                if st.machine == "M3" and sh == "C":  # assignable cause: Machine 3 / Shift C spikes
                    spikes = rng.random(D) < 0.06
                    mean = mean + spikes * rng.choice([-1, 1], D) * rng.uniform(1.8, 2.8, D) * sigma
                if st.machine == "M5":  # tool-wear drift reset every 30 days
                    mean = mean + ((np.arange(D) % 30) / 30.0) * 1.1 * sigma
                if st.step_name == "Seal installation":  # humidity sensitivity (monsoon)
                    mean = mean + (humidity - 65) / 25 * 0.6 * sigma
                sh_sigma = sigma * (1.12 if sh == "C" else 1.0)
                x = rng.normal(mean[:, None], sh_sigma, (D, n))
                frames.append(
                    pd.DataFrame(
                        {
                            "date": days,
                            "step": st.step,
                            "machine": st.machine,
                            "shift": sh,
                            **{f"x{i + 1}": np.round(x[:, i], 5) for i in range(n)},
                            "humidity": np.round(humidity, 1),
                        }
                    )
                )
                produced = rng.integers(360, 440, D)
                frac_out = np.clip(
                    1
                    - (
                        0.5 * (1 + _erf_np((st.usl - mean) / (sh_sigma * np.sqrt(2))))
                        - 0.5 * (1 + _erf_np((st.lsl - mean) / (sh_sigma * np.sqrt(2))))
                    ),
                    0,
                    1,
                )
                spec_defects = rng.binomial(produced, frac_out)
                dfr.append(
                    pd.DataFrame(
                        {"date": days, "step": st.step, "machine": st.machine, "shift": sh, "produced": produced, "spec_defects": spec_defects}
                    )
                )
        sub = pd.concat(frames, ignore_index=True)
        dd = pd.concat(dfr, ignore_index=True)
        # map step nonconformances onto defect types (+ background defects)
        types = list(DEFECT_COST_INR)
        step_type = {
            1: "Surface finish",
            2: "Dimensional",
            3: "Surface finish",
            4: "Dimensional",
            5: "Assembly torque",
            6: "Leak test",
            7: "Assembly torque",
            8: "Dimensional",
            9: "Dimensional",
            10: "Surface finish",
            11: "Leak test",
            12: "Dimensional",
        }
        dd["defect_type"] = dd.step.map(step_type)
        bg = []
        for t, rate in zip(types, [0.0016, 0.0, 0.0004, 0.0, 0.0, 0.0009, 0.0006, 0.0005], strict=True):
            if rate == 0:
                continue
            g = dd.groupby(["date", "shift"], as_index=False).produced.mean()
            hum = g.date.map(dict(zip(days, humidity, strict=True)))
            r = rate * (1 + (np.clip(hum - 70, 0, None) / 10 if t == "Porosity" else 0))
            bg.append(
                pd.DataFrame({"date": g.date, "shift": g["shift"], "defect_type": t, "count": rng.binomial(g.produced.astype(int), np.clip(r, 0, 1))})
            )
        step_def = dd.groupby(["date", "shift", "defect_type"], as_index=False).spec_defects.sum().rename(columns={"spec_defects": "count"})
        defects = pd.concat([step_def] + bg, ignore_index=True).groupby(["date", "shift", "defect_type"], as_index=False)["count"].sum()
        defects["unit_cost_inr"] = defects.defect_type.map(DEFECT_COST_INR)
        sub = sub.merge(dd[["date", "step", "shift", "produced", "spec_defects"]], on=["date", "step", "shift"])
        return steps, sub, defects

    # ------------------------------------------------------------------ logistics
    def sites(self) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
        plants = pd.DataFrame(self.s["sites"]["plants"]).rename(columns={"id": "plant_id", "name": "plant_name"})
        depots = pd.DataFrame(self.s["sites"]["depots"]).rename(columns={"id": "depot_id", "name": "depot_name"})
        mfc = pd.DataFrame(self.s["logistics"]["mfc_candidates"]).rename(columns={"name": "site_name"})
        mfc.insert(0, "site_id", [f"MFC-{i + 1:02d}" for i in range(len(mfc))])
        return plants, depots, mfc

    def delivery_points(self) -> pd.DataFrame:
        rng = self.rng
        zones = pd.DataFrame(self.s["zones"])
        n = int(self.s["logistics"]["delivery_points"])
        counts = np.round(zones.share.to_numpy() / zones.share.sum() * n).astype(int)
        counts[-1] += n - counts.sum()
        rows, k = [], 0
        lat_lo, lat_hi, lon_lo, lon_hi = 18.87, 19.28, 72.79, 73.14  # Mumbai metro bounding box
        for (_, z), c in zip(zones.iterrows(), counts, strict=True):
            for _ in range(c):
                k += 1
                while True:  # rejection sampling: no points piled up on the bounding-box edge
                    lat, lon = z.lat + rng.normal(0, z.spread), z.lon + rng.normal(0, z.spread)
                    if lat_lo <= lat <= lat_hi and lon_lo <= lon <= lon_hi:
                        break
                rows.append(
                    {
                        "point_id": f"DP-{k:03d}",
                        "zone": z["name"],
                        "depot_id": z.depot,
                        "lat": round(float(lat), 5),
                        "lon": round(float(lon), 5),
                        "customer_type": str(rng.choice(["Workshop", "Retailer", "Dealer"], p=[0.55, 0.3, 0.15])),
                        "order_prob": float(rng.uniform(0.25, 0.6)),
                        "avg_order_kg": float(np.exp(rng.normal(3.1, 0.6))),
                    }
                )
        return pd.DataFrame(rows)

    def day_orders(self, dp: pd.DataFrame) -> pd.DataFrame:
        rng = np.random.default_rng(self.s.seed + 101)
        pick = dp[rng.random(len(dp)) < dp.order_prob].reset_index(drop=True)
        n = len(pick)
        tw = rng.choice(["full", "morning", "afternoon"], n, p=[0.6, 0.25, 0.15])
        start = np.select([tw == "morning", tw == "afternoon"], [540, 840], 480)
        end = np.select([tw == "morning", tw == "afternoon"], [780, 1140], 1200)
        w = np.round(pick.avg_order_kg.to_numpy() * np.exp(rng.normal(0, 0.35, n)), 1)
        return pd.DataFrame(
            {
                "order_id": [f"DO-{i + 1:04d}" for i in range(n)],
                "point_id": pick.point_id,
                "zone": pick.zone,
                "depot_id": pick.depot_id,
                "lat": pick.lat,
                "lon": pick.lon,
                "weight_kg": np.clip(w, 2, 380),
                "tw_type": tw,
                "tw_start": start,
                "tw_end": end,
                "priority": rng.choice(["express", "standard"], n, p=[0.2, 0.8]),
            }
        )

    def inventory_snapshot(self, sk: pd.DataFrame, dem: pd.DataFrame) -> pd.DataFrame:
        """Stock on hand at the analysis date under today's flat 'weeks of cover' practice.

        Slow and erratic SKUs drift into overstock (orders placed on stale averages) and a few lines are
        heavily over-bought after a promotion that under-delivered - the excess Output 5 must find.
        """
        rng = np.random.default_rng(self.s.seed + 303)
        recent = dem[dem.week_idx >= dem.week_idx.max() - 25].groupby("sku_id").sales.mean()
        base = sk.sku_id.map(recent).fillna(0).to_numpy()
        cover = np.exp(rng.normal(np.log(5.5), 0.45, len(sk)))
        cover = np.where(sk.variability.to_numpy() == "Z", cover * 2.6, cover)
        over = rng.random(len(sk)) < 0.06
        cover = np.where(over, rng.uniform(24, 40, len(sk)), cover)
        on_hand = np.round(base * cover).astype(int)
        on_order = np.round(base * np.where(rng.random(len(sk)) < 0.35, rng.uniform(2, 5, len(sk)), 0)).astype(int)
        return pd.DataFrame(
            {
                "sku_id": sk.sku_id,
                "on_hand_units": on_hand,
                "on_order_units": on_order,
                "cover_weeks_now": np.round(cover, 2),
                "overstock_planted": over,
            }
        )

    def fleet(self) -> pd.DataFrame:
        alloc = {
            "VAN_2T": ["DEP-BHW"] * 5 + ["DEP-AND"] * 2 + ["DEP-NVM"] * 3,
            "TEMPO_1T": ["DEP-BHW"] * 3 + ["DEP-AND"] * 4 + ["DEP-NVM"] * 3,
            "TWO_WHEELER": ["DEP-BHW"] + ["DEP-AND"] * 3 + ["DEP-NVM"],
        }
        rows, k = [], 0
        for f in self.s["logistics"]["fleet"]:
            for dep in alloc[f["type"]][: f["count"]]:
                k += 1
                rows.append(
                    {
                        "vehicle_id": f"VEH-{k:02d}",
                        "vehicle_type": f["type"],
                        "depot_id": dep,
                        "capacity_kg": f["capacity_kg"],
                        "cost_km": f["cost_km"],
                        "fixed_day": f["fixed_day"],
                        "max_hours": f["max_hours"],
                    }
                )
        return pd.DataFrame(rows)


def _erf_np(x):
    from .stats import erf

    return erf(x)


def generate(settings: Settings) -> MasterData:
    g = _Gen(settings)
    cal = g.calendar()
    ctry = g.countries()
    cat = g.categories()
    sup = g.suppliers(cat, ctry)
    ev = g.supplier_events(sup)
    mon = g.supplier_monthly(sup, ev)
    sk = g.skus(sup)
    dem, fut = g.demand(sk, cal)
    cpi = g.category_price_index(cat)
    buyers = g.buyers()
    po = g.po_lines(cat, sup, ev, buyers, cpi)
    insp = g.inspection(cat, sup, ev)
    ctr = g.contracts(sup, po)
    eudr = g.eudr_chains(cat, sup, ctry)
    plants, depots, mfc = g.sites()
    dp = g.delivery_points()
    co = g.customer_orders(sk, dp)
    steps, sub, defects = g.process()
    day = g.day_orders(dp)
    fleet = g.fleet()
    # attach distance from supplier to Bhiwandi DC for imports (port to DC) and domestic road distance
    dc = depots.set_index("depot_id").loc["DEP-BHW"]
    sup["km_to_dc"] = np.where(sup.country == "IN", sup.road_km_to_dc, cross_distance_km([18.95], [72.95], [dc.lat], [dc.lon], 1.35)[0, 0])
    return MasterData(
        calendar=cal,
        countries=ctry,
        categories=cat,
        suppliers=sup,
        supplier_events=ev,
        supplier_monthly=mon,
        skus=sk,
        demand=dem,
        future_promos=fut,
        buyers=buyers,
        po_lines=po,
        inspection=insp,
        contracts=ctr,
        eudr_chains=eudr,
        customer_orders=co,
        process_steps=steps,
        process_subgroups=sub,
        process_defects=defects,
        depots=depots,
        plants=plants,
        delivery_points=dp,
        day_orders=day,
        fleet=fleet,
        mfc_candidates=mfc,
        category_price_index=cpi,
        inventory_snapshot=g.inventory_snapshot(sk, dem),
    )


def fingerprint(settings: Settings) -> str:
    """Cache key: the full config plus this generator's source. Any change to either invalidates data/master."""
    h = hashlib.sha256(json.dumps(settings.raw, sort_keys=True, default=str).encode())
    h.update(Path(__file__).read_bytes())
    return h.hexdigest()[:16]


def load_or_generate(settings: Settings, regenerate: bool = False) -> MasterData:
    d = settings.paths.data / "master"
    stamp = d / "_fingerprint.txt"
    key = fingerprint(settings)
    if not regenerate and stamp.exists() and stamp.read_text().strip() == key:
        return MasterData.load(d)
    md = generate(settings)
    md.save(d)
    stamp.write_text(key)
    return md
