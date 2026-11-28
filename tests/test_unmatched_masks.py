"""A mask that matched nothing during a whole run, for a variant, is named (spec I7).

A mask that matches nothing masks nothing, and nothing said so: a typo in a
selector looked exactly like a working redaction. The generated conftest counts
each mask's matches at each masked capture of a test (only inside ``steppy run``
and only when a mask is declared) and records the masks that never matched; the
end of ``steppy run`` (both paths), the manifest and the report read that record
through ``steppy.masks.unmatched_mask_warnings``. Counting never fails a test or a
capture. The pixels and a real page are ``tests/integration/test_full_page_it.py``'s.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from steppy.bundle import create_bundle
from steppy.masks import unmatched_mask_warnings
from tests.test_bundle import RUN_ID, build_project
from tests.test_masks import _CONFIG, _generator, _scenario

NODEID = "tests/e2e/test_pay.py::test_pay[fr-mobile]"


def _event(kind: str, **fields) -> str:
    base = {"v": 1, "ts": 1.0, "nodeid": NODEID, "scenario": "pay", "locale": "fr", "layout": "mobile"}
    return json.dumps({**base, "kind": kind, **fields})


# ── The reading ───────────────────────────────────────────────────────────────


def test_one_warning_per_variant_naming_its_masks():
    text = "\n".join([_event("test-start"), _event("mask-unmatched", selectors=['[data-testid="iban"]'])])
    assert unmatched_mask_warnings([("pay.jsonl", text)]) == [
        "mask '[data-testid=\"iban\"]' matched nothing in any capture of pay (fr, mobile): it masked nothing"
    ]


def test_several_masks_of_one_variant_are_one_warning():
    text = _event("mask-unmatched", selectors=[".a", ".b"], locale=None, layout=None)
    assert unmatched_mask_warnings([("pay.jsonl", text)]) == [
        "masks '.a', '.b' matched nothing in any capture of pay: they masked nothing"
    ]


def test_a_retried_test_counts_its_last_attempt():
    """Attempt 1 died before the masked step; attempt 2 took it, and the mask matched."""
    text = "\n".join([_event("test-start"), _event("mask-unmatched", selectors=[".a"]), _event("test-start")])
    assert unmatched_mask_warnings([("pay.jsonl", text)]) == []


def test_a_torn_or_foreign_line_is_no_warning():
    lines = ["{torn", "[]", json.dumps({"kind": "mask-unmatched", "selectors": [".a"]}), _event("mask-unmatched")]
    assert unmatched_mask_warnings([("pay.jsonl", "\n".join(lines))]) == []


def test_control_characters_in_a_selector_are_quoted():
    (warning,) = unmatched_mask_warnings([("pay.jsonl", _event("mask-unmatched", selectors=[".a\x1b[31m"]))])
    assert "\x1b" not in warning and "\\x1b" in warning


# ── The generated conftest counts ─────────────────────────────────────────────


class _Page:
    """Matches the selectors in ``present``; counts how often it was asked."""

    url = "http://x/"
    viewport_size = {"width": 800, "height": 600}

    def __init__(self, present=(), broken=()):
        self.present, self.broken, self.asked = set(present), set(broken), []

    def locator(self, selector):
        page = self

        class _Locator:
            def count(self):
                page.asked.append(selector)
                if selector in page.broken:
                    raise RuntimeError("Unexpected token")
                return 1 if selector in page.present else 0

        return _Locator()

    def title(self):
        return "T"

    def screenshot(self, path, **kwargs):
        Path(path).write_bytes(b"png")


@pytest.fixture
def conftest(tmp_path, monkeypatch):
    """The real generated conftest, recording into a fake events plugin."""
    records: list[tuple[str, str, dict]] = []
    plugin = types.ModuleType("_steppy_events")
    plugin._record = lambda kind, nodeid=None, **fields: records.append((kind, nodeid, fields))
    monkeypatch.setitem(sys.modules, "_steppy_events", plugin)

    def load(events: bool = True, **screenshot):
        root = tmp_path / "generated"
        (root / "tests" / "e2e").mkdir(parents=True, exist_ok=True)
        (root / "config.yaml").write_text(_CONFIG + f"screenshot: {json.dumps(screenshot)}\n", encoding="utf-8")
        path = root / "tests" / "e2e" / "conftest.py"
        path.write_text(_generator().generate_conftest([_scenario(tmp_path)]), encoding="utf-8")
        for name in ("STEPPY_EMIT_EVENTS", "STEPPY_STEP_EVENTS"):
            monkeypatch.delenv(name, raising=False)
        if events:
            monkeypatch.setenv("STEPPY_EVENTS_DIR", str(tmp_path / "events"))
        else:
            monkeypatch.delenv("STEPPY_EVENTS_DIR", raising=False)
        monkeypatch.setenv("STEPPY_SCREENSHOTS", "1")
        spec = importlib.util.spec_from_file_location("steppy_unmatched_conftest", path)
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, "steppy_unmatched_conftest", module)
        spec.loader.exec_module(module)
        module.records = records
        return module

    return load


def _unmatched(module) -> list:
    return [record for record in module.records if record[0] == "mask-unmatched"]


def _end_of_test(module, nodeid: str = NODEID) -> None:
    item = types.SimpleNamespace(nodeid=nodeid, funcargs={}, module=types.SimpleNamespace())
    hook = module.pytest_runtest_makereport(item, None)
    next(hook)
    with pytest.raises(StopIteration):
        hook.send(types.SimpleNamespace(get_result=lambda: types.SimpleNamespace(when="teardown", failed=False)))


def test_a_mask_that_never_matched_is_recorded_at_the_end_of_its_test(conftest):
    module = conftest(mask=[".pii"])
    page = _Page(present={".a"})
    module._steppy_mark_step(1, "Open", "navigate", mask=[".a", ".typo"])
    module.take_screenshot_with_bbox(page, "demo", 1, "navigate")
    module._steppy_mark_step(2, "Click", "click", mask=[".a"])
    module.take_screenshot(page, "demo", 2)
    _end_of_test(module)
    assert _unmatched(module) == [("mask-unmatched", NODEID, {"selectors": [".pii", ".typo"]})]


def test_a_mask_counts_once_it_matched_in_any_capture(conftest):
    module = conftest(mask=[".pii"])
    module._steppy_mark_step(1, "Open", "navigate")
    module.take_screenshot(_Page(), "demo", 1)
    page = _Page(present={".pii"})
    module.take_screenshot(page, "demo", 2)
    module.take_screenshot(page, "demo", 3)
    assert page.asked == [".pii"]  # not asked again once it matched
    _end_of_test(module)
    assert _unmatched(module) == []


def test_each_test_starts_over(conftest):
    module = conftest(mask=[".pii"])
    module.take_screenshot(_Page(), "demo", 1)
    _end_of_test(module, "t::first")
    module.take_screenshot(_Page(present={".pii"}), "demo", 1)
    _end_of_test(module, "t::second")
    assert _unmatched(module) == [("mask-unmatched", "t::first", {"selectors": [".pii"]})]


def test_the_failure_capture_can_only_say_a_mask_matched(conftest):
    """Its masks are every step's at once, some for pages the test never reached."""
    module = conftest()
    module._screenshot_mask_kwargs(_Page(present={".a"}), [".a", ".later"])
    _end_of_test(module)
    assert _unmatched(module) == []


def test_no_mask_costs_nothing_and_no_run_counts_nothing(conftest):
    page = _Page()
    module = conftest()
    module.take_screenshot(page, "demo", 1)
    assert page.asked == []
    module = conftest(events=False, mask=[".pii"])
    module.take_screenshot(page, "demo", 1)
    _end_of_test(module)
    assert page.asked == [] and _unmatched(module) == []


def test_a_mask_that_cannot_be_counted_fails_nothing_and_is_not_called_unmatched(conftest):
    module = conftest(mask=["[data-testid="])
    module.take_screenshot(_Page(broken={"[data-testid="}), "demo", 1)
    _end_of_test(module)
    assert _unmatched(module) == []


def test_a_broken_sink_fails_nothing(conftest):
    module = conftest(mask=[".pii"])
    sys.modules["_steppy_events"]._record = MagicMock(side_effect=OSError("disk full"))
    module.take_screenshot(_Page(), "demo", 1)
    _end_of_test(module)


# ── The manifest, the report and the end of `steppy run` ───────────────────────


def test_the_manifest_carries_the_warning(tmp_path):
    root = build_project(tmp_path)
    path = root / "output" / "events" / RUN_ID / "order-lifecycle__fr-mobile.jsonl"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(_event("mask-unmatched", selectors=[".typo"], scenario="order-lifecycle") + "\n")
    manifest = create_bundle(project_root=root, fmt="gz").manifest
    assert (
        "mask '.typo' matched nothing in any capture of order-lifecycle (fr, mobile): it masked nothing"
        in manifest.warnings
    )


def test_the_report_shows_the_manifests_warning(tmp_path):
    from steppy.contracts.report import ReportSourceInfo
    from steppy.report.model import build_model

    root = build_project(tmp_path)
    path = root / "output" / "events" / RUN_ID / "order-lifecycle__fr-mobile.jsonl"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(_event("mask-unmatched", selectors=[".typo"], scenario="order-lifecycle") + "\n")
    manifest = create_bundle(project_root=root, fmt="gz").manifest
    model = build_model(manifest=manifest, source=ReportSourceInfo(kind="tree", label="output"))
    assert any("mask '.typo' matched nothing" in w for w in model.warnings)


def test_the_end_of_steppy_run_names_it(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    tests_dir = tmp_path / "tests" / "e2e"
    tests_dir.mkdir(parents=True)
    (tests_dir / "conftest.py").write_text('"""Steppy conftest generation: 99"""\n', encoding="utf-8")
    (tests_dir / "test_pay.py").write_text("# test", encoding="utf-8")

    def fake_run(cmd, env=None, cwd=None, **kwargs):
        events = Path(env["STEPPY_EVENTS_DIR"])
        events.mkdir(parents=True, exist_ok=True)
        (events / "pay__fr-mobile.jsonl").write_text(_event("mask-unmatched", selectors=[".typo"]) + "\n")
        result = MagicMock()
        result.returncode = 1
        return result

    from steppy.cli import app

    with patch("steppy.cli.subprocess.run", side_effect=fake_run):
        result = CliRunner().invoke(app, ["run", "--tests-dir", os.fspath(tests_dir)], env={"COLUMNS": "300"})
    assert result.exit_code == 1  # the tests' own code, untouched
    assert result.output.count("matched nothing in any capture of pay (fr, mobile)") == 1


def test_the_end_of_a_parallel_run_names_it(tmp_path):
    """The coordinator reads the workers' records under output/events/<run-id>/."""
    import io

    from rich.console import Console

    from steppy import coordinator
    from steppy._parallel.event_bus import EventBus
    from steppy._parallel.queue import Queue, ScenarioResult

    project_root = tmp_path / "proj"
    tests_dir = project_root / "tests" / "e2e"
    tests_dir.mkdir(parents=True)
    events = project_root / "output" / "events" / "20261128T100000Z-abcdef"
    events.mkdir(parents=True)
    (events / "pay__fr-mobile.jsonl").write_text(_event("mask-unmatched", selectors=[".typo"]) + "\n")
    queue = Queue(root=tmp_path / "coord")
    queue.seed(["pay"])
    queue.write_result(ScenarioResult("pay", "w1", 0, 1.0, 0.0, 1.0))
    buffer = io.StringIO()
    coordinator._finalize_run(
        queue=queue,
        bus=EventBus(),
        console=Console(file=buffer, force_terminal=False, no_color=True, width=300),
        tmp_dir=tmp_path / "coord",
        project_root=project_root,
        tests_dir=tests_dir,
        run_id="20261128T100000Z-abcdef",
        workers=2,
    )
    assert buffer.getvalue().count("mask '.typo' matched nothing in any capture of pay (fr, mobile)") == 1
