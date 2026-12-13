"""Shared fixtures: one fast pipeline run per test session, written to a temporary outputs tree.

Master data is shared with the repo's ``data/`` cache (deterministic, seed 42); every other artefact
goes to a tmp directory so tests never overwrite the committed deliverables.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from src.command_center.orchestrator import run
from src.shared.config import ROOT, Paths, load_settings


def tmp_paths(root: Path) -> Paths:
    return Paths(
        root=ROOT,
        data=ROOT / "data",
        outputs=root / "outputs",
        tables=root / "outputs" / "tables",
        contracts=root / "outputs" / "command_center",
        maps=root / "outputs" / "maps",
        docs=root / "docs",
        bi=root / "bi",
    ).ensure()


@pytest.fixture(scope="session")
def settings(tmp_path_factory):
    return load_settings(fast=True, paths=tmp_paths(tmp_path_factory.mktemp("scc")))


@pytest.fixture(scope="session")
def state(settings):
    return run(settings)


@pytest.fixture(scope="session")
def md(state):
    return state.md
