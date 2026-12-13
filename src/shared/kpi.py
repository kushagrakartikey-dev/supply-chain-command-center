"""KPI objects and the single-source-of-truth registry.

Every number shown in Excel, Tableau, Power BI and both dashboards is a registry KPI or is derived
from the same published tables. ``outputs/command_center/kpi_registry.json`` is the reconciliation
anchor that the tests compare every deliverable against.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class KPI:
    id: str  # module.key
    module: str
    label: str
    value: float
    unit: str = ""  # "%", "INR", "INR Cr", "days", "x", "count", "score", ""
    fmt: str = "0.0"  # display format hint: "pct1", "inr_cr", "int", "dec2", ...
    higher_is_better: bool = True
    target: float | None = None
    prior: float | None = None  # prior-period or baseline value for the trend delta
    prior_label: str = ""  # what 'prior' means ("vs Q3 2025", "vs planner baseline")
    description: str = ""
    headline: bool = False  # one per module drives the War Room KPI card

    @property
    def delta(self) -> float | None:
        return None if self.prior is None else self.value - self.prior

    def status(self) -> str:
        """RAG against target (green = met; amber = within 10%; red otherwise)."""
        if self.target is None:
            return "neutral"
        gap = (self.value - self.target) if self.higher_is_better else (self.target - self.value)
        if gap >= 0:
            return "green"
        scale = abs(self.target) if self.target else 1.0
        return "amber" if abs(gap) <= 0.10 * scale else "red"

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["delta"] = self.delta
        d["status"] = self.status()
        return d


@dataclass
class ModuleResult:
    module: str
    kpis: list[KPI] = field(default_factory=list)
    tables: dict[str, Any] = field(default_factory=dict)  # name -> DataFrame
    extras: dict[str, Any] = field(default_factory=dict)  # figures data, small dicts
    score: float | None = None  # domain health score 0-100 once the plan is executed
    score_parts: dict[str, float] = field(default_factory=dict)
    score_today: float | None = None  # same formula on today's (as-is / current-practice) values

    def kpi(self, key: str) -> KPI:
        for k in self.kpis:
            if k.id == f"{self.module}.{key}":
                return k
        raise KeyError(f"{self.module}.{key}")

    def add(self, key: str, label: str, value: float, **kw: Any) -> KPI:
        k = KPI(id=f"{self.module}.{key}", module=self.module, label=label, value=float(value), **kw)
        self.kpis.append(k)
        return k
