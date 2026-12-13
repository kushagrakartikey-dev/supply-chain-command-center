"""Headless-browser smoke test of the built GitHub Pages site (pytest -m smoke).

Serves docs/ over HTTP, opens every view in Chromium and fails on any JavaScript error. Base-map tiles are served
as a blank PNG so the test is deterministic offline (the live site loads them from CARTO).
"""

from __future__ import annotations

import functools
import http.server
import os
import shutil
import struct
import threading
import zlib

import pytest

from src.shared.config import ROOT

pytestmark = pytest.mark.smoke
VIEWS = ["war-room", "sourcing", "planning", "process", "procurement", "inventory", "logistics", "scenario", "about"]
DOCS = ROOT / "docs"


def _blank_png(size: int = 256) -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + b"\x00" * 4 * size for _ in range(size))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


@pytest.fixture(scope="module")
def server():
    if not (DOCS / "data" / "payload.json").exists():
        pytest.skip("docs/ not built: run python run_demo.py --modules all --export-reports")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(DOCS))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_every_view_renders_without_errors(server):
    sync = pytest.importorskip("playwright.sync_api")
    chrome = os.environ.get("CHROME_PATH") or shutil.which("google-chrome")
    errors: list[str] = []
    with sync.sync_playwright() as p:
        browser = p.chromium.launch(executable_path=chrome, args=["--no-sandbox"]) if chrome else p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        tile = _blank_png()
        page.route("**/*basemaps.cartocdn.com/**", lambda r: r.fulfill(status=200, content_type="image/png", body=tile))
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        page.on(
            "console",
            lambda m: errors.append(m.text) if m.type == "error" and "basemaps" not in m.text and "Failed to load resource" not in m.text else None,
        )
        for v in VIEWS:
            page.goto(f"{server}/index.html#{v}")
            page.wait_for_function("window.SCC_READY === true", timeout=30_000)
            page.wait_for_timeout(800)
            assert page.locator(f'[data-view="{v}"][aria-selected="true"]').count() == 1, v
            if v not in ("about", "scenario"):
                assert page.locator(".js-plotly-plot").count() >= 2, v
        page.goto(f"{server}/index.html#scenario")
        page.wait_for_function("window.SCC_READY === true", timeout=30_000)
        before = page.locator("#o-h").inner_text()
        page.locator(".lab .presets button", has_text="Diwali").first.click()
        page.wait_for_timeout(600)
        after = page.locator("#o-h").inner_text()
        browser.close()
    assert not errors, errors
    assert before != after  # a preset changes the live health score
