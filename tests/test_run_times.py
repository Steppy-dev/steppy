"""A run records when its tests started and when they were done (spec I3).

``output/.steppy-run.json`` gains ``started_at`` (written as the tests are about to
start) and ``finished_at`` (added once they are done), on both paths; the manifest
carries them as ``run.started_at`` / ``run.finished_at`` (additive, ``steppy_bundle:
1``), and the report's header shows the run's wall clock beside its test time. A run
recorded before 0.10.1 has neither, and nothing breaks.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from steppy.bundle import create_bundle
from steppy.contracts.bundle import BundleManifest, BundleRun
from steppy.contracts.report import ReportSourceInfo
from steppy.report.model import build_model
from steppy.report.render import render_site
from steppy.report.view import build_view, run_duration_ms
from steppy.runmeta import read_run_sidecar, record_run_finished, utc_stamp, write_run_sidecar
from tests.test_bundle import build_project

STAMP = "2026-11-28T10:00:00.250Z"


def _parse(value: str) -> dt.datetime:
    return dt.datetime.fromisoformat(value)


# ── The run's record ──────────────────────────────────────────────────────────


def test_a_stamp_is_utc_to_the_millisecond():
    assert utc_stamp(1764324000.25) == "2025-11-28T10:00:00.250Z"
    assert _parse(utc_stamp()).tzinfo is not None


def test_the_record_says_when_the_tests_started_then_when_they_finished(tmp_path):
    write_run_sidecar(tmp_path, run_id="20261128T100000Z-abcdef", spec={})
    record = read_run_sidecar(tmp_path)
    assert "finished_at" not in record
    started = _parse(record["started_at"])
    assert record["created_at"] == started.strftime("%Y-%m-%dT%H:%M:%SZ")
    assert record_run_finished(tmp_path, "20261128T100000Z-abcdef") is not None
    finished = _parse(read_run_sidecar(tmp_path)["finished_at"])
    assert finished >= started


def test_only_the_runs_own_record_is_finished(tmp_path):
    write_run_sidecar(tmp_path, run_id="20261128T100000Z-aaaaaa", spec={})
    assert record_run_finished(tmp_path, "20261128T100000Z-bbbbbb") is None
    assert "finished_at" not in read_run_sidecar(tmp_path)
    assert record_run_finished(tmp_path / "nowhere", "x") is None


def test_steppy_run_records_both(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    tests_dir = tmp_path / "tests" / "e2e"
    tests_dir.mkdir(parents=True)
    (tests_dir / "conftest.py").write_text('"""Steppy conftest generation: 99"""\n', encoding="utf-8")
    (tests_dir / "test_a.py").write_text("# test", encoding="utf-8")
    seen = {}

    def fake_run(cmd, env=None, cwd=None, **kwargs):
        seen["during"] = read_run_sidecar(tmp_path)
        result = MagicMock()
        result.returncode = 0
        return result

    from steppy.cli import app

    with patch("steppy.cli.subprocess.run", side_effect=fake_run):
        result = CliRunner().invoke(app, ["run", "--tests-dir", os.fspath(tests_dir)])
    assert result.exit_code == 0, result.output
    assert "started_at" in seen["during"] and "finished_at" not in seen["during"]
    record = read_run_sidecar(tmp_path)
    assert _parse(record["finished_at"]) >= _parse(record["started_at"])


def test_the_parallel_coordinator_records_the_end(tmp_path):
    from rich.console import Console

    from steppy import coordinator
    from steppy._parallel.event_bus import EventBus
    from steppy._parallel.queue import Queue, ScenarioResult

    project_root = tmp_path / "proj"
    tests_dir = project_root / "tests" / "e2e"
    tests_dir.mkdir(parents=True)
    run_id = "20261128T100000Z-abcdef"
    write_run_sidecar(project_root, run_id=run_id, spec={"workers": 2})
    queue = Queue(root=tmp_path / "coord")
    queue.seed(["a"])
    queue.write_result(ScenarioResult("a", "w1", 0, 1.0, 0.0, 1.0))
    coordinator._finalize_run(
        queue=queue,
        bus=EventBus(),
        console=Console(force_terminal=False, no_color=True),
        tmp_dir=tmp_path / "coord",
        project_root=project_root,
        tests_dir=tests_dir,
        run_id=run_id,
        workers=2,
    )
    record = read_run_sidecar(project_root)
    assert _parse(record["finished_at"]) >= _parse(record["started_at"])


# ── The manifest and the report ───────────────────────────────────────────────


def _with_times(root: Path, **times) -> None:
    path = root / "output" / ".steppy-run.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    for key in ("started_at", "finished_at"):
        record.pop(key, None)
    record.update(times)
    path.write_text(json.dumps(record), encoding="utf-8")


def test_the_manifest_carries_the_recorded_times(tmp_path):
    root = build_project(tmp_path)
    _with_times(root, started_at=STAMP, finished_at="2026-11-28T10:04:03.750Z")
    run = create_bundle(project_root=root, fmt="gz").manifest.run
    assert (run.started_at, run.finished_at) == (STAMP, "2026-11-28T10:04:03.750Z")


@pytest.mark.parametrize("times", [{}, {"started_at": 12, "finished_at": ""}])
def test_a_run_recorded_before_has_none_and_nothing_breaks(tmp_path, times):
    root = build_project(tmp_path)
    _with_times(root, **times)
    manifest = create_bundle(project_root=root, fmt="gz").manifest
    assert (manifest.run.started_at, manifest.run.finished_at) == (None, None)
    model = build_model(manifest=manifest, source=ReportSourceInfo(kind="tree", label="output"))
    assert build_view(model).header.run_duration_ms is None


@pytest.mark.parametrize(
    "started,finished,expected",
    [
        (STAMP, "2026-11-28T10:04:03.750Z", 243_500),
        (STAMP, STAMP, 0),
        (STAMP, None, None),
        (None, STAMP, None),
        ("not a time", STAMP, None),
        ("2026-11-28T10:00:00", STAMP, None),  # one with a zone, one without
        ("2026-11-28T10:05:00Z", STAMP, None),  # ended before it started
    ],
)
def test_the_runs_duration(started, finished, expected):
    assert run_duration_ms(started, finished) == expected


def _run(**times) -> BundleRun:
    return BundleRun(run_id="20261128T100000Z-abcdef", created_at="2026-11-28T10:00:00Z", steppy_version="x", **times)


def test_the_header_shows_the_run_beside_its_test_time(tmp_path):
    from steppy.contracts.bundle import BundleTest

    test = BundleTest(scenario="a", nodeid="t::a", outcome="passed", duration_ms=500)
    manifest = BundleManifest(
        steppy_bundle=1, run=_run(started_at=STAMP, finished_at="2026-11-28T10:04:03.750Z"), tests=[test]
    )
    model = build_model(manifest=manifest, source=ReportSourceInfo(kind="tree", label="output"))
    render_site(model, site_dir=tmp_path / "site", title="t")
    html = (tmp_path / "site" / "index.html").read_text(encoding="utf-8")
    assert "<span>4m 03s from start to end</span>" in html
    assert "<span>500 ms of test time</span>" in html
    assert json.loads((tmp_path / "site" / "report.json").read_text(encoding="utf-8"))["run"]["finished_at"]


def test_a_header_without_times_says_only_the_test_time(tmp_path):
    from steppy.contracts.bundle import BundleTest

    test = BundleTest(scenario="a", nodeid="t::a", outcome="passed", duration_ms=500)
    model = build_model(
        manifest=BundleManifest(steppy_bundle=1, run=_run(), tests=[test]),
        source=ReportSourceInfo(kind="tree", label="output"),
    )
    render_site(model, site_dir=tmp_path / "site", title="t")
    html = (tmp_path / "site" / "index.html").read_text(encoding="utf-8")
    assert "from start to end" not in html
    assert "of test time" in html
