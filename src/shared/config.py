"""Configuration and path handling for the Command Center.

Every module receives a :class:`Settings` object; nothing reads the YAML directly, so tests can
build a modified copy (for example a reduced budget) without touching disk.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "config" / "command_center.yaml"


@dataclass(frozen=True)
class Paths:
    root: Path = ROOT
    data: Path = ROOT / "data"
    outputs: Path = ROOT / "outputs"
    tables: Path = ROOT / "outputs" / "tables"
    contracts: Path = ROOT / "outputs" / "command_center"
    maps: Path = ROOT / "outputs" / "maps"
    docs: Path = ROOT / "docs"
    bi: Path = ROOT / "bi"

    def ensure(self) -> Paths:
        for p in (self.data, self.outputs, self.tables, self.contracts, self.maps, self.docs, self.bi):
            p.mkdir(parents=True, exist_ok=True)
        return self


@dataclass
class Settings:
    raw: dict[str, Any]
    fast: bool = False
    paths: Paths = field(default_factory=Paths)

    def __getitem__(self, key: str) -> Any:
        return self.raw[key]

    @property
    def seed(self) -> int:
        return int(self.raw["run"]["seed"])

    @property
    def budget(self) -> dict[str, Any]:
        return self.raw["run"]["budgets"]["fast" if self.fast else "full"]

    @property
    def as_of(self) -> pd.Timestamp:
        return pd.Timestamp(self.raw["run"]["as_of"])

    @property
    def history_start(self) -> pd.Timestamp:
        return pd.Timestamp(self.raw["run"]["history_start"])

    def copy(self, **overrides: Any) -> Settings:
        """Deep copy with dotted-key overrides, e.g. ``copy(**{"run.seed": 7})``."""
        raw = copy.deepcopy(self.raw)
        for dotted, value in overrides.items():
            node = raw
            *parents, leaf = dotted.split(".")
            for p in parents:
                node = node[p]
            node[leaf] = value
        return Settings(raw=raw, fast=self.fast, paths=self.paths)


@lru_cache(maxsize=1)
def _load_yaml(path: str) -> dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def load_settings(fast: bool = False, path: Path | None = None, paths: Paths | None = None) -> Settings:
    raw = copy.deepcopy(_load_yaml(str(path or CONFIG_PATH)))
    return Settings(raw=raw, fast=fast, paths=(paths or Paths()))
