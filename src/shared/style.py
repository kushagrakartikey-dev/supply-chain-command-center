"""Portfolio design tokens shared by Excel, Power BI, Tableau, Dash and the static dashboard.

The palette continues the portfolio identity (harbour ink, sea-link teal, marigold, signal red)
used in logistics-and-network-design, re-tuned for a dark command-center canvas.
"""

from __future__ import annotations

# Light / print palette (Excel, Power BI light theme) - identical to the logistics repo tokens.
PALETTE: dict[str, str] = {
    "ink": "1F2A44",
    "teal": "0E7C86",
    "slate": "6B7A90",
    "marigold": "E3A21A",
    "signal": "C2413B",
    "leaf": "3C8D5A",
    "mist": "EEF2F6",
    "paper": "FFFFFF",
    "rule": "CFD6DF",
    "violet": "6E59A5",
    "sky": "2F6DB5",
}

# Dark command-center palette (dashboard, Power BI dark theme, Tableau).
DARK: dict[str, str] = {
    "canvas": "070B14",
    "surface": "0E1524",
    "surface2": "141D30",
    "grid": "1E2A40",
    "text": "E6ECF5",
    "muted": "8A97AD",
    "teal": "2DD4BF",
    "teal_deep": "0E7C86",
    "marigold": "F5B83D",
    "signal": "F0605D",
    "leaf": "4ADE80",
    "sky": "60A5FA",
    "violet": "A78BFA",
    "slate": "94A3B8",
}

# Module identity colours (one per domain, reused in every output). Validated with the dataviz palette
# checker on the dark surface (#0E1524): lightness band, chroma, adjacent CVD and normal-vision separation all
# pass in this order. Six hues cannot pass all-pairs, so module colour is always paired with a direct label.
MODULE_COLORS: dict[str, str] = {
    "sourcing": "00A888",
    "planning": "D28E05",
    "process": "338CED",
    "procurement": "E24D8B",
    "inventory": "9887EF",
    "logistics": "0AAC23",
    "command_center": "E6ECF5",
}
STATUS: dict[str, str] = {"good": "0AAC23", "warning": "FBB315", "serious": "F18A59", "critical": "DC3C3D"}
MODULE_LABELS: dict[str, str] = {
    "sourcing": "Strategic Sourcing",
    "planning": "S&OP Planning",
    "process": "Lean Six Sigma",
    "procurement": "Procurement",
    "inventory": "Inventory",
    "logistics": "Logistics & Network",
}
SERIES_DARK: list[str] = ["00A888", "D28E05", "338CED", "E24D8B", "9887EF", "0AAC23"]  # validated categorical order (dark)
SERIES_LIGHT: list[str] = ["0E7C86", "E3A21A", "2F6DB5", "6E59A5", "C2417E", "3C8D5A", "C2413B", "6B7A90"]
RAG: dict[str, str] = {"green": "3C8D5A", "amber": "E3A21A", "red": "C2413B"}
FONT_EXCEL = "Arial"
FONT_WEB = "'IBM Plex Sans', 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"
FONT_MONO = "'IBM Plex Mono', 'SFMono-Regular', Menlo, Consolas, monospace"


def hexc(name: str, palette: dict[str, str] | None = None) -> str:
    """``#RRGGBB`` for a palette key or a raw hex string."""
    pal = palette or PALETTE
    value = pal.get(name, name)
    return f"#{value.lstrip('#')}"


def rgba(hex_value: str, alpha: float) -> str:
    h = hex_value.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r},{g},{b},{alpha})"
