"""Cross-module data contracts.

Continues the contract envelope introduced in logistics-and-network-design: every module publishes
``outputs/command_center/<module>_contract.json`` with module, version, generated_at, status, kpis,
interfaces and notes. Downstream modules read interfaces from the in-memory :class:`ContractBus`
during a run (and from disk when a module is run on its own), so each cross-module number has
exactly one producer.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .io_utils import load_json, save_json

CONTRACT_VERSION = "2.0"
MODULES: dict[str, str] = {
    "planning": "Output 2 - S&OP Planning",
    "process": "Output 3 - Lean Six Sigma",
    "logistics": "Output 6 - Logistics & Network Design",
    "procurement": "Output 4 - Procurement Analytics",
    "inventory": "Output 5 - Inventory Optimization",
    "sourcing": "Output 1 - Strategic Sourcing",
}
# Run order respects every cross-module dependency (see DEPENDENCIES).
RUN_ORDER: list[str] = ["planning", "process", "logistics", "procurement", "inventory", "sourcing"]
DEPENDENCIES: dict[str, list[str]] = {
    "planning": [],
    "process": [],
    "logistics": [],
    "procurement": ["process", "logistics"],
    "inventory": ["planning", "logistics", "procurement"],
    "sourcing": ["procurement", "inventory"],
}


class ContractError(RuntimeError):
    pass


@dataclass
class Contract:
    module: str
    kpis: dict[str, Any]
    interfaces: dict[str, Any]
    status: str = "ok"
    notes: list[str] = field(default_factory=list)
    generated_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))

    def envelope(self) -> dict[str, Any]:
        return {
            "module": self.module,
            "title": MODULES.get(self.module, self.module),
            "version": CONTRACT_VERSION,
            "generated_at": self.generated_at,
            "status": self.status,
            "kpis": self.kpis,
            "interfaces": sorted(self.interfaces),
            "notes": self.notes,
        }


class ContractBus:
    """In-memory registry of published contracts plus their on-disk JSON envelopes."""

    def __init__(self, directory: Path):
        self.directory = directory
        self._contracts: dict[str, Contract] = {}

    def publish(self, contract: Contract) -> Path:
        self._contracts[contract.module] = contract
        return save_json(contract.envelope(), self.directory / f"{contract.module}_contract.json")

    def get(self, module: str) -> Contract:
        if module not in self._contracts:
            raise ContractError(f"upstream module '{module}' has not run in this session")
        return self._contracts[module]

    def interface(self, module: str, name: str) -> Any:
        contract = self.get(module)
        if name not in contract.interfaces:
            raise ContractError(f"module '{module}' does not publish interface '{name}'")
        return contract.interfaces[name]

    def has(self, module: str) -> bool:
        return module in self._contracts

    def modules(self) -> list[str]:
        return list(self._contracts)


def read_envelope(directory: Path, module: str) -> dict[str, Any] | None:
    path = directory / f"{module}_contract.json"
    if not path.exists():
        return None
    data = load_json(path)
    return data if data.get("version") == CONTRACT_VERSION else None


def resolve_order(requested: list[str]) -> list[str]:
    """Requested modules plus every upstream dependency, in run order."""
    needed: set[str] = set()

    def visit(m: str) -> None:
        if m not in DEPENDENCIES:
            raise ContractError(f"unknown module '{m}'")
        for d in DEPENDENCIES[m]:
            visit(d)
        needed.add(m)

    for m in requested:
        visit(m)
    return [m for m in RUN_ORDER if m in needed]
