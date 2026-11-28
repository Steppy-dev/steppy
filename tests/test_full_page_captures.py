"""``screenshot.full_page`` and ``screenshot.highlight`` in the step captures.

With ``full_page: true`` the generated conftest shifted every box by the page's
scroll (``_offset_for_full_page``), but still saved a viewport image, so the
outline in the report, in Steppy Cloud and the guides' cursor were off by the
scroll. And ``highlight: false`` was read by nothing. Both are pinned here on
the real generated conftest, with a fake page; the pixels are
``tests/integration/test_full_page_it.py``'s.
"""

from __future__ import annotations

import importlib.util
import json
import struct
import sys
import types
import zlib
from pathlib import Path

import pytest

from steppy.generator import SteppyGenerator
from steppy.guide import _capture_space
from steppy.models import AppAuthConfig, AppConfig, ScreenshotConfig, SteppyConfig
from steppy.parser import parse_scenario_file

TEMPLATES = Path(__file__).resolve().parents[1] / "templates"

_CONFIG = """\
apps:
  editor:
    name: "Demo"
    url: "http://127.0.0.1:9"
    auth: {mode: bypass}
"""

#: The page's scroll when a capture is taken.
SCROLL = (0, 1200)


def _png(width: int, height: int) -> bytes:
    """A PNG signature and header, which is all a size reader looks at."""
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    chunk = struct.pack(">I", 13) + b"IHDR" + ihdr + struct.pack(">I", zlib.crc32(b"IHDR" + ihdr))
    return b"\x89PNG\r\n\x1a\n" + chunk


class _Page:
    """Records each screenshot's options and each highlight; draws a page 3000 px tall."""

    url = "http://x/"
    viewport_size = {"width": 800, "height": 600}

    def __init__(self, scale: int = 1):
        self.shots: list[dict] = []
        self.highlights: list[str] = []
        self.scale = scale

    def title(self):
        return "T"

    def evaluate(self, script, *args):
        return SCROLL[1] if "scrollY" in script else SCROLL[0]

    def eval_on_selector(self, selector, script):
        if "outline = ''" not in script:
            self.highlights.append(selector)

    def locator(self, selector):
        return types.SimpleNamespace(selector=selector)

    def screenshot(self, path, **kwargs):
        self.shots.append(kwargs)
        height = 3000 if kwargs.get("full_page") else 600
        Path(path).write_bytes(_png(800 * self.scale, height * self.scale))


@pytest.fixture
def conftest(tmp_path, monkeypatch):
    """The real generated conftest, for ``screenshot:`` settings in the generator's
    config (``full_page`` is baked) and in config.yaml (read at run time)."""

    def load(baked: dict, runtime: dict | None = None):
        root = tmp_path / "generated"
        (root / "tests" / "e2e").mkdir(parents=True, exist_ok=True)
        (root / "config.yaml").write_text(
            _CONFIG + f"screenshot: {json.dumps(runtime if runtime is not None else baked)}\n", encoding="utf-8"
        )
        scenario = tmp_path / "demo.md"
        scenario.write_text(
            "---\ntitle: Demo\nauth: false\n---\n\n### 1. Go\n- role: editor\n- action: click\n- selector: '#go'\n",
            encoding="utf-8",
        )
        config = SteppyConfig(
            apps={"editor": AppConfig(name="N", url="http://x", auth=AppAuthConfig(mode="bypass"))},
            screenshot=ScreenshotConfig(**baked),
        )
        code = SteppyGenerator(config, templates_dir=TEMPLATES).generate_conftest([parse_scenario_file(scenario)])
        path = root / "tests" / "e2e" / "conftest.py"
        path.write_text(code, encoding="utf-8")
        for name in ("STEPPY_EMIT_EVENTS", "STEPPY_EVENTS_DIR", "STEPPY_STEP_EVENTS"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv("STEPPY_SCREENSHOTS", "1")
        spec = importlib.util.spec_from_file_location("steppy_full_page_conftest", path)
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, "steppy_full_page_conftest", module)
        spec.loader.exec_module(module)
        return module

    return load


def _sidecar(module, stem: str = "step-01") -> dict:
    return json.loads((module.SCREENSHOTS_DIR / "demo" / f"{stem}.json").read_text(encoding="utf-8"))


BOX = {"x": 40, "y": 100, "width": 120, "height": 30}


def test_a_full_page_capture_is_full_page_and_its_box_is_in_the_page(conftest):
    module = conftest({"full_page": True})
    page = _Page()
    module.take_screenshot_with_bbox(page, "demo", 1, "click", selector="#go", precaptured_bbox=BOX)
    assert page.shots[0]["full_page"] is True
    sidecar = _sidecar(module)
    assert sidecar["target"]["bbox"] == {"x": 40, "y": 1300, "width": 120, "height": 30}
    # The image's own CSS size, which is what a guide scales the box against.
    assert sidecar["capture_size"] == {"width": 800, "height": 3000}
    assert sidecar["viewport"] == {"width": 800, "height": 600}


def test_the_capture_size_is_in_css_pixels_at_any_scale_factor(conftest):
    module = conftest({"full_page": True, "device_scale_factor": 3})
    module.take_screenshot_with_bbox(_Page(scale=3), "demo", 1, "click", precaptured_bbox=BOX)
    sidecar = _sidecar(module)
    assert sidecar["device_scale_factor"] == 3
    assert sidecar["capture_size"] == {"width": 800, "height": 3000}


def test_a_plain_screenshot_is_full_page_too(conftest):
    module = conftest({"full_page": True})
    page = _Page()
    module.take_screenshot(page, "demo", 2, "after")
    assert page.shots == [{"full_page": True}]


def test_a_viewport_capture_is_what_it_was(conftest):
    """No ``full_page``: no option, no shift, no new key in the sidecar."""
    module = conftest({})
    page = _Page()
    module.take_screenshot_with_bbox(page, "demo", 1, "click", selector="#go", precaptured_bbox=BOX)
    module.take_screenshot(page, "demo", 2)
    assert page.shots == [{}, {}]
    sidecar = _sidecar(module)
    assert sidecar["target"]["bbox"] == BOX
    assert "capture_size" not in sidecar


def test_highlight_outlines_the_target_by_default(conftest):
    module = conftest({})
    page = _Page()
    module.take_screenshot_with_bbox(page, "demo", 1, "click", selector="#go", precaptured_bbox=BOX, highlight=True)
    assert page.highlights == ["#go"]


@pytest.mark.parametrize("helper", ["bbox", "plain"])
def test_highlight_false_is_honoured(conftest, helper):
    module = conftest({}, runtime={"highlight": False})
    page = _Page()
    if helper == "bbox":
        module.take_screenshot_with_bbox(page, "demo", 1, "click", selector="#go", precaptured_bbox=BOX, highlight=True)
    else:
        module.highlight_and_screenshot(page, "#go", "demo", 1)
    assert page.highlights == []
    assert len(page.shots) == 1


def test_highlight_is_read_at_run_time(conftest):
    """Like its colour: turning it off needs no `steppy generate`."""
    module = conftest({"highlight": True}, runtime={"highlight": False})
    page = _Page()
    module.take_screenshot_with_bbox(page, "demo", 1, "click", selector="#go", precaptured_bbox=BOX, highlight=True)
    assert page.highlights == []


def test_a_png_the_size_reader_cannot_read_gives_no_capture_size(conftest, tmp_path):
    module = conftest({"full_page": True})
    broken = tmp_path / "x.png"
    broken.write_bytes(b"not a png")
    assert module._png_css_size(broken, 1) is None
    assert module._png_css_size(tmp_path / "missing.png", 1) is None


# ── The guides read the space the box was drawn in ────────────────────────────


def test_the_guides_scale_a_full_page_box_against_the_whole_page():
    sidecar = {"viewport": {"width": 800, "height": 600}, "capture_size": {"width": 800, "height": 3000}}
    assert _capture_space(sidecar) == {"width": 800, "height": 3000}


@pytest.mark.parametrize("size", [None, {}, {"width": 0, "height": 10}, "800x3000"])
def test_a_viewport_sidecar_is_scaled_against_its_viewport(size):
    sidecar = {"viewport": {"width": 800, "height": 600}}
    if size is not None:
        sidecar["capture_size"] = size
    assert _capture_space(sidecar) == {"width": 800, "height": 600}
    assert _capture_space(None) is None
