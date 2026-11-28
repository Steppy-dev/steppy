"""I5, "one version back": the accepted-versions logic, with a v2 simulated as current.

Both contracts are at v1 today, so the N and N−1 rule has only ever been run with
N = 1, where "one back" is nothing. These tests make v2 the current version (the
module constants a real v2 would change) and check that the readers then accept
a v1 document, refuse an unknown future one with the upgrade message, and
advertise what they accept in the published schema. The constants are read at
call time, which is what makes the simulation the real code path.
"""

from __future__ import annotations

import json

import pytest

from steppy.contracts import bundle, report
from steppy.contracts.bundle import BundleManifest, BundleRun, BundleTest
from steppy.contracts.report import ReportSourceInfo
from steppy.report.model import build_model


def _manifest() -> BundleManifest:
    return BundleManifest(
        steppy_bundle=1,
        run=BundleRun(run_id="20261128T100000Z-abcdef", created_at="2026-11-28T10:00:00Z", steppy_version="0.10.1"),
        tests=[BundleTest(scenario="a", nodeid="t::a", outcome="passed")],
    )


@pytest.fixture
def report_v2(monkeypatch):
    monkeypatch.setattr(report, "REPORT_SCHEMA_VERSION", 2)
    monkeypatch.setattr(report, "ACCEPTED_REPORT_VERSIONS", (2, 1))


@pytest.fixture
def bundle_v2(monkeypatch):
    monkeypatch.setattr(bundle, "BUNDLE_SCHEMA_VERSION", 2)
    monkeypatch.setattr(bundle, "ACCEPTED_BUNDLE_VERSIONS", (2, 1))


def _v1_report() -> dict:
    model = build_model(manifest=_manifest(), source=ReportSourceInfo(kind="tree", label="output"))
    payload = json.loads(report.report_bytes(model))
    assert payload["steppy_report"] == 1
    return payload


# ── report.json ─────────────────────────────────────────────────────────────


def test_a_v1_report_is_read_when_v2_is_current(report_v2):
    payload = _v1_report()
    assert report.accepts(1) and report.accepts(2)
    model = report.parse_report(payload)
    assert model.steppy_report == 1
    assert model.scenarios[0].slug == "a"


def test_an_unknown_future_report_is_refused_with_the_upgrade_message(report_v2):
    payload = {**_v1_report(), "steppy_report": 3}
    assert not report.accepts(3)
    with pytest.raises(ValueError) as refused:
        report.parse_report(payload)
    assert str(refused.value) == (
        "report contract v3 is not accepted by this version of steppy (supports v2, v1). "
        "Upgrade the steppy that is reading this report, or re-render it with the steppy that wrote it."
    )


def test_two_versions_back_is_refused_too(monkeypatch):
    monkeypatch.setattr(report, "REPORT_SCHEMA_VERSION", 3)
    monkeypatch.setattr(report, "ACCEPTED_REPORT_VERSIONS", (3, 2))
    with pytest.raises(ValueError, match=r"report contract v1 is not accepted .* \(supports v3, v2\)"):
        report.parse_report(_v1_report())


def test_the_report_schema_advertises_what_is_accepted(report_v2):
    schema = report.generate_report_schema()
    assert (schema["x-steppy-report-version"], schema["x-steppy-report-accepted"]) == (2, [2, 1])


def test_a_report_without_a_version_is_refused(report_v2):
    payload = _v1_report()
    del payload["steppy_report"]
    with pytest.raises(ValueError, match="missing the integer 'steppy_report'"):
        report.parse_report(payload)


# ── manifest.json, and a reader of it ───────────────────────────────────────


def test_a_v1_manifest_is_read_when_v2_is_current(bundle_v2):
    payload = _manifest().model_dump(mode="json")
    assert bundle.parse_manifest(payload).steppy_bundle == 1


def test_an_unknown_future_manifest_is_refused_with_the_upgrade_message(bundle_v2):
    payload = {**_manifest().model_dump(mode="json"), "steppy_bundle": 3}
    with pytest.raises(ValueError) as refused:
        bundle.parse_manifest(payload)
    assert str(refused.value) == (
        "bundle contract v3 is not accepted by this version of steppy (supports v2, v1). "
        "Upgrade the steppy that is reading this bundle, or re-create it with the steppy that wrote it."
    )
    schema = bundle.generate_bundle_schema()
    assert (schema["x-steppy-bundle-version"], schema["x-steppy-bundle-accepted"]) == (2, [2, 1])


@pytest.mark.parametrize("version,renders", [(1, True), (3, False)])
def test_steppy_report_on_an_unpacked_bundle_follows_the_rule(bundle_v2, tmp_path, version, renders):
    from steppy.report.source import ReportSourceError, open_source

    unpacked = tmp_path / "bundle"
    unpacked.mkdir()
    payload = {**_manifest().model_dump(mode="json"), "steppy_bundle": version}
    (unpacked / "manifest.json").write_text(json.dumps(payload), encoding="utf-8")
    if renders:
        assert open_source(unpacked, project_root=tmp_path).manifest.steppy_bundle == 1
    else:
        with pytest.raises(ReportSourceError, match="bundle contract v3 is not accepted .* Upgrade the steppy"):
            open_source(unpacked, project_root=tmp_path)
