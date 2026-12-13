"""Supply Chain Command Center - one-command demo runner.

    python run_demo.py --modules all --export-reports --open-dashboard

Generates the synthetic master data (seed 42), runs the six modules in dependency order with live
cross-module contracts, builds the Command Center layer (health score, alerts, flows, scenarios),
exports the Excel workbook, Tableau and Power BI packages and the static dashboard, then serves the
Dash app on http://localhost:8050.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
import webbrowser

from src.command_center.orchestrator import ENGINES, run
from src.shared.config import load_settings
from src.shared.style import MODULE_LABELS


def parse(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--modules", default="all", help="'all' or a comma list of: " + ", ".join(ENGINES))
    ap.add_argument("--export-reports", action="store_true", help="write Excel, Tableau, Power BI and the static dashboard")
    ap.add_argument("--open-dashboard", action="store_true", help="serve the Dash app on localhost:8050 and open a browser")
    ap.add_argument("--fast", action="store_true", help="reduced solver / simulation budgets (CI)")
    ap.add_argument("--regenerate", action="store_true", help="regenerate the synthetic master data")
    ap.add_argument("--port", type=int, default=8050)
    ap.add_argument("--no-browser", action="store_true", help="with --open-dashboard: serve without opening a browser")
    return ap.parse_args(argv)


def summary(state) -> str:
    cc = state.cc
    lines = ["", "SUPPLY CHAIN COMMAND CENTER  |  " + state.settings["company"]["name"] + f"  |  as of {state.settings.as_of.date()}", "=" * 96]
    if cc:
        h = cc["health"]
        lines.append(
            f"Cross-module Health Score: today {h['score_today']:.1f} ({cc['health_band_today']})  ->  "
            f"plan executed {h['score_plan']:.1f} ({cc['health_band_plan']})"
        )
        lines.append("-" * 96)
        for m, k in cc["headline"].items():
            prior = f"   (prior {k['prior']:.3g} {k['prior_label']})" if k["prior"] is not None else ""
            lines.append(f"{MODULE_LABELS[m]:<22}{k['label']:<44}{k['value']:>12.4g}{prior}")
        lines.append("-" * 96)
        lines.append("Top alerts (expected annual INR impact):")
        for r in cc["alerts"][cc["alerts"].top5].itertuples():
            lines.append(f"  {r.rank}. [{r.module_label}] {r.title}  ->  INR {r.impact_inr / 1e7:.2f} Cr")
    lines.append("-" * 96)
    lines.append("Timings (s): " + ", ".join(f"{k} {v:.1f}" for k, v in state.timings.items()))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    a = parse(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    mods = list(ENGINES) if a.modules == "all" else [m.strip() for m in a.modules.split(",") if m.strip()]
    s = load_settings(fast=a.fast)
    t0 = time.time()
    state = run(s, mods, regenerate=a.regenerate)
    if a.export_reports:
        if not state.cc:
            logging.warning("--export-reports needs all six modules; run with --modules all")
        else:
            from src.reporting import export_all

            t = time.time()
            export_all(state)
            state.timings["exports"] = time.time() - t
    print(summary(state))
    print(f"Finished in {time.time() - t0:.1f}s. Outputs in {s.paths.outputs}")
    if a.open_dashboard:
        from dashboard.app import create_app

        url = f"http://localhost:{a.port}"
        if not a.no_browser:
            webbrowser.open(url)
        print(f"Dash Command Center on {url} (Ctrl+C to stop)")
        create_app().run(host="0.0.0.0", port=a.port, debug=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
