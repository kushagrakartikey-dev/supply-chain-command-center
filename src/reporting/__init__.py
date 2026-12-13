"""Deliverable exporters. Each reads the same RunState, so every output reconciles to the KPI registry."""

from __future__ import annotations

import logging
import time
from typing import Any

log = logging.getLogger("scc")


def export_all(state, excel: bool = True, bi: bool = True, dashboard: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if dashboard:
        t = time.time()
        from .payload import export_dashboard

        out["dashboard"] = export_dashboard(state)
        log.info("dashboard payload + static site in %.1fs", time.time() - t)
    if excel:
        t = time.time()
        from .excel_workbook import export_workbook

        out["excel"] = export_workbook(state)
        log.info("Excel workbook in %.1fs", time.time() - t)
    if bi:
        t = time.time()
        from .bi import export_bi

        out["bi"] = export_bi(state)
        log.info("Tableau + Power BI in %.1fs", time.time() - t)
    return out
