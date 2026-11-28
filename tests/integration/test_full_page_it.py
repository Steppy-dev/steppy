"""Opt-in browser integration test: full-page step captures, highlight off, and a mask
that matched nothing.

Skipped unless STEPPY_IT=1 (needs Playwright Chromium installed). Runs the real loop
against a page 3000 px tall served by http.server:

    steppy generate -> steppy run --screenshots -> steppy report

and reads the **pixels** of what landed on disk. With ``screenshot.full_page: true`` a
step capture is the whole page, the box its sidecar records lies on the target in that
image (the report's outline and the guides' cursor are drawn from it), and
``screenshot.highlight: false`` leaves the target's own colour. A mask that matched
nothing in the variant is named at the end of the run and in the report's warnings;
one that matched is not.

Run it:  STEPPY_IT=1 python -m pytest tests/integration/test_full_page_it.py -q
(PowerShell:  $env:STEPPY_IT='1'; python -m pytest tests/integration/test_full_page_it.py -q)
"""

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from textwrap import dedent

import pytest

from tests.integration.png_pixels import Png

pytestmark = pytest.mark.skipif(
    os.environ.get("STEPPY_IT") != "1",
    reason="browser integration test — set STEPPY_IT=1 to run",
)

FAR = (100, 2400, 160, 60)  # x, y, width, height of the target, in page pixels
FAR_COLOUR = (0, 0, 255)
PII_COLOUR = (255, 128, 0)
MASK_COLOR = (18, 52, 86)  # #123456

_INDEX_HTML = (
    "<!DOCTYPE html><html><body style='margin:0;background:#fff'>"
    "<div data-testid='pii' style='position:absolute;left:20px;top:20px;width:120px;height:40px;"
    f"background:rgb{PII_COLOUR}'></div>"
    f"<button data-testid='far' style='position:absolute;left:{FAR[0]}px;top:{FAR[1]}px;width:{FAR[2]}px;"
    f"height:{FAR[3]}px;border:0;padding:0;background:rgb{FAR_COLOUR}'></button>"
    "<div style='position:absolute;top:2999px;width:1px;height:1px'></div>"
    "</body></html>"
)


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 (http.server API)
        body = _INDEX_HTML.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def app_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    thread.join(timeout=5)


def _config(app_url: str, highlight: bool) -> str:
    return dedent(f"""\
        apps:
          editor: {{name: "Demo", url: "{app_url}", auth: {{mode: bypass}}}}
        screenshot:
          viewport: {{width: 800, height: 600}}
          full_page: true
          highlight: {"true" if highlight else "false"}
          mask:
            - '[data-testid="nothing-here"]'
          mask_color: "#123456"
        timing: {{step_timeout: 5000}}
        locales: [en]
        default_locale: en
        """)


_SCENARIO = """---
title: Far away
auth: false
mask: '[data-testid="pii"]'
---

### 1. Open
- role: editor
- action: navigate
- target: /
- screenshot: editor

### 2. Click far below the fold
- role: editor
- action: click
- selector: '[data-testid="far"]'
- screenshot: editor
"""


@pytest.fixture
def project(tmp_path: Path, app_url: str):
    (tmp_path / "scenarios").mkdir()
    (tmp_path / "scenarios" / "far.md").write_text(_SCENARIO, encoding="utf-8")

    def run(highlight: bool) -> dict[str, str]:
        """Each command's output, by its name."""
        (tmp_path / "config.yaml").write_text(_config(app_url, highlight), encoding="utf-8")
        outputs = {}
        for args in (["generate"], ["run", "--screenshots"], ["report", "--screenshots", "all"]):
            result = subprocess.run(
                [sys.executable, "-m", "steppy", *args],
                cwd=tmp_path,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env={**os.environ, "PYTHONIOENCODING": "utf-8", "COLUMNS": "300"},
                timeout=180,
            )
            outputs[args[0]] = result.stdout + result.stderr
            assert result.returncode == 0, outputs
        return outputs

    run.root = tmp_path
    return run


def _shot(root: Path, stem: str) -> tuple[Png, dict]:
    folder = root / "output" / "screenshots" / "far"
    return Png(folder / f"{stem}.png"), json.loads((folder / f"{stem}.json").read_text(encoding="utf-8"))


def test_a_full_page_capture_holds_its_box_on_its_target(project):
    project(highlight=False)
    png, sidecar = _shot(project.root, "step-02")
    # The whole page, not the viewport the click scrolled to.
    assert (png.width, png.height) == (800, 3000)
    assert sidecar["viewport"] == {"width": 800, "height": 600}
    assert sidecar["capture_size"] == {"width": 800, "height": 3000}
    box = sidecar["target"]["bbox"]
    assert (round(box["x"]), round(box["y"]), round(box["width"]), round(box["height"])) == FAR
    # The box lies on the target in the image, and highlight: false left its colour.
    assert png.colours(box["x"] + 4, box["y"] + 4, box["width"] - 8, box["height"] - 8) == {FAR_COLOUR}
    # The scenario's mask matched and covered the element, far from the viewport now.
    assert png.colours(24, 24, 112, 32) == {MASK_COLOR}


def test_the_report_places_the_outline_on_the_target(project):
    project(highlight=False)
    report = json.loads((project.root / "output" / "report" / "report.json").read_text(encoding="utf-8"))
    (variant,) = report["scenarios"][0]["variants"]
    step = next(s for s in variant["steps"] if s["step"] == 2)
    (capture,) = step["captures"]
    (box,) = capture["boxes"]
    assert (round(box["x"]), round(box["y"])) == FAR[:2]


def test_highlight_on_tints_the_target_and_off_does_not(project):
    project(highlight=True)
    png, sidecar = _shot(project.root, "step-02")
    box = sidecar["target"]["bbox"]
    assert FAR_COLOUR not in png.colours(box["x"] + 4, box["y"] + 4, box["width"] - 8, box["height"] - 8)
    project(highlight=False)
    png, _ = _shot(project.root, "step-02")
    assert png.colours(box["x"] + 4, box["y"] + 4, box["width"] - 8, box["height"] - 8) == {FAR_COLOUR}


def test_a_mask_that_matched_nothing_is_named_and_one_that_matched_is_not(project):
    output = project(highlight=False)["run"]
    expected = "mask '[data-testid=\"nothing-here\"]' matched nothing in any capture of far"
    assert output.count(expected) == 1, output
    assert output.count("matched nothing") == 1  # the scenario's own mask matched
    report = json.loads((project.root / "output" / "report" / "report.json").read_text(encoding="utf-8"))
    named = [w for w in report["warnings"] if "matched nothing" in w]
    assert len(named) == 1 and expected in named[0], report["warnings"]
