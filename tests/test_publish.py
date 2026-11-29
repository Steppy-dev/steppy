"""``steppy publish guides`` / ``steppy publish tours`` against :class:`tests._fake_cloud.FakeCloud`.

Driven through ``httpx.MockTransport`` as the upload's tests are: create with the
list of files and the digest, PUT what the workspace lacks (on the client with
no ``Authorization``), finalize. The exit codes are G41's: 0 published, 1 the
publish failed, 2 an input or usage error found before any request.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from tests._fake_cloud import CONTENT, GOOD_KEY, FakeCloud
from typer.testing import CliRunner

from steppy.build_models import BuildConfig
from steppy.cli import app
from steppy.contracts.publish import publication_digest

ROOT = Path(__file__).resolve().parents[1]
TOUR_FIXTURE = ROOT / "contracts" / "fixtures" / "tours" / "valid"
TOUR_BUILD = "demo-0001"

_ENV = (
    "STEPPY_API_KEY",
    "STEPPY_URL",
    "STEPPY_CLOUD_TOKEN",
    "STEPPY_CLOUD_URL",
    "STEPPY_ENVIRONMENT",
    "GITHUB_ACTIONS",
    "GITLAB_CI",
    "CI",
)

SITE_FILES = {
    "index.html": b"<html>index</html>",
    "manifest.json": b'{"guides": []}',
    "robots.txt": b"User-agent: *\nDisallow: /\n",
    "assets/guides.css": b"body{}",
    "assets/steppy-player.js": b"export{}",
    "create-invoice/fr.html": b"<html>fr</html>",
    "create-invoice/guide.json": b"{}",
    "assets/create-invoice/fr/step-01.png": b"\x89PNG one",
    "assets/create-invoice/nl/step-01.png": b"\x89PNG one",  # same bytes: one upload
    "_headers": b"/*\n  X-Robots-Tag: noindex\n",
    ".nojekyll": b"",
}


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path: Path) -> None:
    for name in _ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)


def build_config(**overrides) -> BuildConfig:
    raw = {
        "scenariosRoot": "./scenarios",
        "outputDir": "./site",
        "assetsDir": "./site/assets",
        "role": "editor",
        "target": "static",
        "site": {"title": "Guides"},
        "guides": [{"slug": "create-invoice", "title": "Create an invoice", "scenario": "editor--create-invoice"}],
        "navbar": {"order": ["create-invoice"]},
        **overrides,
    }
    return BuildConfig(**raw)


def write_site(root: Path, files: dict[str, bytes] = SITE_FILES) -> Path:
    for rel, data in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return root


@pytest.fixture
def site(tmp_path: Path, monkeypatch) -> Path:
    """A static build in ./site, and a build config that names it."""
    root = write_site(tmp_path / "site")
    use_config(monkeypatch, build_config())
    return root


def use_config(monkeypatch, config: BuildConfig) -> None:
    monkeypatch.setattr("steppy.build.load_build_config", lambda _path: config)


def invoke(cloud: FakeCloud, monkeypatch, *args: str, key: bool = True):
    monkeypatch.setattr("steppy.cloud.connect", cloud.connect)
    if key:
        monkeypatch.setenv("STEPPY_URL", "https://cloud.test")
        monkeypatch.setenv("STEPPY_API_KEY", GOOD_KEY)
    return CliRunner().invoke(app, ["publish", *args])


def flat(result) -> str:
    """The output with Rich's wrapping undone: the runner's console is 80 columns wide."""
    return " ".join(result.output.split())


def created_body(cloud: FakeCloud, index: int = 0) -> dict:
    return json.loads(cloud.publication_creates[index].content)


# ── Guides: the protocol ──────────────────────────────────────────────────────


def test_guides_are_created_put_and_finalized(site: Path, monkeypatch) -> None:
    cloud = FakeCloud()
    result = invoke(cloud, monkeypatch, "guides", "--channel", "prod")
    assert result.exit_code == 0, result.output

    assert cloud.calls == ["GET /api/v1/key", "POST /api/v1/publications", "POST /api/v1/publications/pub1/finalize"]
    request = cloud.publication_creates[0]
    body = created_body(cloud)
    assert request.headers["Idempotency-Key"] == body["digest"]
    assert request.headers["Authorization"] == f"Bearer {GOOD_KEY}"
    assert set(body) == {"kind", "site", "build_id", "digest", "channel", "files", "source", "seo"}
    assert (body["kind"], body["site"], body["build_id"], body["channel"]) == ("guides", "editor", None, "prod")
    assert body["seo"] == {"mode": "private", "base_url": None}

    paths = [f["path"] for f in body["files"]]
    assert "_headers" not in paths and ".nojekyll" not in paths
    assert sorted(paths) == sorted(p for p in SITE_FILES if p not in ("_headers", ".nojekyll"))
    assert paths == sorted(paths, key=lambda p: p.encode("utf-8"))
    assert body["digest"] == publication_digest((f["path"], f["sha256"]) for f in body["files"])

    distinct = {f["sha256"] for f in body["files"]}
    assert sorted(cloud.puts) == sorted(distinct), "a digest shared by two paths is one upload"
    assert cloud.publications_finalized == {"pub1": 1}
    assert cloud.channels == {("guides", "prod", "editor"): "pub1"}
    assert f"{CONTENT}-/v/pub1/" in flat(result)
    assert f"{CONTENT}editor/" in flat(result)


def test_republishing_the_same_site_sends_nothing(site: Path, monkeypatch) -> None:
    cloud = FakeCloud()
    assert invoke(cloud, monkeypatch, "guides").exit_code == 0
    puts = list(cloud.puts)

    again = invoke(cloud, monkeypatch, "guides", "--channel", "staging")
    assert again.exit_code == 0, again.output
    assert cloud.puts == puts, "nothing is sent twice"
    assert list(cloud.publications) == ["pub1"]
    assert "Uploaded nothing" in flat(again)
    # A channel asked for in a second publish of the same tree still moves.
    assert cloud.channels == {("guides", "staging", "editor"): "pub1"}
    assert cloud.publications_finalized == {"pub1": 2}


def test_a_changed_file_is_a_new_version_sending_only_that_file(site: Path, monkeypatch) -> None:
    cloud = FakeCloud()
    assert invoke(cloud, monkeypatch, "guides").exit_code == 0
    sent = len(cloud.puts)
    (site / "create-invoice" / "fr.html").write_bytes(b"<html>fr, reworded</html>")

    result = invoke(cloud, monkeypatch, "guides")
    assert result.exit_code == 0, result.output
    assert list(cloud.publications) == ["pub1", "pub2"]
    assert len(cloud.puts) == sent + 1


def test_an_expired_upload_url_is_replaced_by_creating_again(site: Path, monkeypatch) -> None:
    cloud = FakeCloud(expire_puts=1)
    result = invoke(cloud, monkeypatch, "guides")
    assert result.exit_code == 0, result.output
    assert cloud.calls.count("POST /api/v1/publications") == 2
    assert len(cloud.puts) == len(set(cloud.puts)), "nothing sent twice"
    assert cloud.publications_finalized == {"pub1": 1}


def test_a_second_expiry_fails_the_publish(site: Path, monkeypatch) -> None:
    cloud = FakeCloud(expire_puts=99)
    result = invoke(cloud, monkeypatch, "guides")
    assert result.exit_code == 1
    assert cloud.calls.count("POST /api/v1/publications") == 2
    assert not cloud.publications_finalized


def test_files_missing_at_finalize_are_sent_again_once(site: Path, monkeypatch) -> None:
    """409 files_missing: create again and PUT what it asks for (the contract's rule)."""
    cloud = FakeCloud(lose_blobs_once=True)
    result = invoke(cloud, monkeypatch, "guides")
    assert result.exit_code == 0, result.output
    assert cloud.calls.count("POST /api/v1/publications") == 2
    assert cloud.calls.count("POST /api/v1/publications/pub1/finalize") == 2
    assert cloud.publications_finalized == {"pub1": 1}


def test_the_put_carries_no_api_key_and_the_headers_it_was_signed_with(site: Path, monkeypatch) -> None:
    cloud = FakeCloud(put_headers={"Content-Type": "application/octet-stream"})
    assert invoke(cloud, monkeypatch, "guides").exit_code == 0  # the fake asserts both on every PUT


# ── Failures: exit 1, with the server's reason ────────────────────────────────


@pytest.mark.parametrize(
    "error, expected",
    [
        ((402, "storage_limit", "The workspace is over its storage."), "HTTP 402 storage_limit"),
        ((402, "read_only", "The project is read-only."), "HTTP 402 read_only"),
        ((422, "file_type", "x.exe: this type is not served"), "HTTP 422 file_type"),
        ((422, "site", "the site must be lowercase"), "HTTP 422 site"),
    ],
)
def test_a_refused_publish_exits_1_with_the_code_and_the_detail(site: Path, monkeypatch, error, expected) -> None:
    cloud = FakeCloud(publish_error=error)
    result = invoke(cloud, monkeypatch, "guides")
    assert result.exit_code == 1
    assert expected in flat(result)
    assert error[2] in flat(result)
    assert not cloud.puts and not cloud.publications_finalized


def test_402_says_nothing_was_stored(site: Path, monkeypatch) -> None:
    result = invoke(FakeCloud(publish_error=(402, "storage_limit", "Over the cap.")), monkeypatch, "guides")
    assert "Nothing was stored" in flat(result)


def test_a_refused_key_exits_1(site: Path, monkeypatch) -> None:
    cloud = FakeCloud()
    monkeypatch.setattr("steppy.cloud.connect", cloud.connect)
    result = CliRunner().invoke(app, ["publish", "guides", "--url", "https://cloud.test", "--api-key", "stp_revoked"])
    assert result.exit_code == 1
    assert "refused the API key from --api-key" in flat(result)
    assert cloud.calls == ["GET /api/v1/key"]


def test_an_unreachable_server_exits_1(site: Path, monkeypatch) -> None:
    result = invoke(FakeCloud(unreachable=True), monkeypatch, "guides")
    assert result.exit_code == 1
    assert "could not reach" in flat(result)


def test_no_key_is_a_usage_error_before_any_request(site: Path, monkeypatch) -> None:
    cloud = FakeCloud()
    monkeypatch.setenv("STEPPY_URL", "https://cloud.test")
    result = invoke(cloud, monkeypatch, "guides", key=False)
    assert result.exit_code == 2
    assert "no API key" in flat(result)
    assert cloud.calls == []


# ── Guides: what cannot be published (exit 2, nothing sent) ──────────────────


def test_the_angular_target_cannot_be_published(tmp_path: Path, monkeypatch) -> None:
    write_site(tmp_path / "site")
    use_config(monkeypatch, build_config(target="angular"))
    cloud = FakeCloud()
    result = invoke(cloud, monkeypatch, "guides")
    assert result.exit_code == 2
    assert "Angular target" in flat(result) and "target: 'static'" in flat(result)
    assert cloud.calls == []


def test_a_build_with_video_is_refused(site: Path, monkeypatch) -> None:
    (site / "create-invoice" / "fr.mp4").write_bytes(b"\x00\x00\x00 ftypmp42")
    (site / "create-invoice" / "fr.vtt").write_text("WEBVTT\n", encoding="utf-8")
    cloud = FakeCloud()
    result = invoke(cloud, monkeypatch, "guides")
    assert result.exit_code == 2
    assert "build without --video" in flat(result)
    assert cloud.calls == []


def test_a_type_steppy_does_not_serve_is_refused(site: Path, monkeypatch) -> None:
    (site / "assets" / "tool.exe").write_bytes(b"MZ")
    result = invoke(FakeCloud(), monkeypatch, "guides")
    assert result.exit_code == 2
    assert "assets/tool.exe" in flat(result) and "a type Steppy does not serve" in flat(result)


def test_operating_system_files_are_left_out(site: Path, monkeypatch) -> None:
    (site / "assets" / ".DS_Store").write_bytes(b"\x00")
    cloud = FakeCloud()
    result = invoke(cloud, monkeypatch, "guides")
    assert result.exit_code == 0, result.output
    assert "assets/.DS_Store" not in [f["path"] for f in created_body(cloud)["files"]]
    assert "Left out" in flat(result)


def test_no_build_output_says_to_build_first(tmp_path: Path, monkeypatch) -> None:
    use_config(monkeypatch, build_config())
    result = invoke(FakeCloud(), monkeypatch, "guides")
    assert result.exit_code == 2
    assert "run `steppy build` first" in flat(result)


def test_a_tree_without_index_and_manifest_is_not_a_site(tmp_path: Path, monkeypatch) -> None:
    write_site(tmp_path / "site", {"page.html": b"<html/>"})
    use_config(monkeypatch, build_config())
    result = invoke(FakeCloud(), monkeypatch, "guides")
    assert result.exit_code == 2
    assert "no index.html and no manifest.json" in flat(result)


def test_a_role_that_cannot_name_a_site_is_refused(tmp_path: Path, monkeypatch) -> None:
    write_site(tmp_path / "site")
    use_config(monkeypatch, build_config(role="Field Agent"))
    result = invoke(FakeCloud(), monkeypatch, "guides")
    assert result.exit_code == 2
    assert "cannot name a site" in flat(result)


def test_a_reserved_first_segment_is_refused(site: Path, monkeypatch) -> None:
    write_site(site, {"-/x.html": b"<html/>"})
    result = invoke(FakeCloud(), monkeypatch, "guides")
    assert result.exit_code == 2
    assert "reserved" in flat(result)


def test_a_missing_build_config_is_an_input_error(tmp_path: Path, monkeypatch) -> None:
    result = invoke(FakeCloud(), monkeypatch, "guides", "--config", "nowhere.ts")
    assert result.exit_code == 2
    assert "Config file not found" in flat(result)


# ── Channels ──────────────────────────────────────────────────────────────────


def test_a_branch_name_becomes_a_channel_and_the_result_is_printed(site: Path, monkeypatch) -> None:
    cloud = FakeCloud()
    result = invoke(cloud, monkeypatch, "guides", "--channel", "Feature/Login")
    assert result.exit_code == 0, result.output
    assert created_body(cloud)["channel"] == "feature-login"
    assert "feature-login" in flat(result) and "from --channel 'Feature/Login'" in flat(result)
    assert f"{CONTENT}-/c/feature-login/editor/" in flat(result)


def test_without_a_channel_the_publish_is_a_version_only(site: Path, monkeypatch) -> None:
    cloud = FakeCloud()
    result = invoke(cloud, monkeypatch, "guides")
    assert result.exit_code == 0, result.output
    assert created_body(cloud)["channel"] is None
    assert cloud.channels == {}
    assert "version only" in flat(result)


def test_a_channel_with_no_letter_or_digit_is_a_usage_error(site: Path, monkeypatch) -> None:
    cloud = FakeCloud()
    result = invoke(cloud, monkeypatch, "guides", "--channel", "///")
    assert result.exit_code == 2
    assert cloud.calls == []


# ── seo.baseUrl against the production address ───────────────────────────────


def _public(monkeypatch, tmp_path: Path, base_url: str) -> None:
    write_site(tmp_path / "site")
    use_config(monkeypatch, build_config(seo={"mode": "public", "baseUrl": base_url}))


def test_a_base_url_naming_another_address_warns(tmp_path: Path, monkeypatch) -> None:
    _public(monkeypatch, tmp_path, "https://docs.example.com/guides")
    cloud = FakeCloud(hosting={"base": CONTENT, "production_channel": "prod", "level": "public"})
    result = invoke(cloud, monkeypatch, "guides")
    assert result.exit_code == 0, result.output
    assert created_body(cloud)["seo"] == {"mode": "public", "base_url": "https://docs.example.com/guides/"}
    assert "WARNING" in flat(result) and f"{CONTENT}editor/" in flat(result)
    assert "canonical links" in flat(result)


def test_the_production_address_as_base_url_does_not_warn(tmp_path: Path, monkeypatch) -> None:
    _public(monkeypatch, tmp_path, f"{CONTENT}editor")
    cloud = FakeCloud(hosting={"base": CONTENT, "production_channel": "prod", "level": "public"})
    result = invoke(cloud, monkeypatch, "guides")
    assert result.exit_code == 0, result.output
    assert "WARNING" not in flat(result)


def test_no_hosting_yet_skips_the_check(tmp_path: Path, monkeypatch) -> None:
    _public(monkeypatch, tmp_path, "https://docs.example.com/guides")
    result = invoke(FakeCloud(hosting=None), monkeypatch, "guides")
    assert result.exit_code == 0, result.output
    assert "WARNING" not in flat(result)
    assert "no hosting yet" in flat(result)


def test_finalize_warnings_are_printed(site: Path, monkeypatch) -> None:
    warning = "This build is in seo private mode in a public project: search engines will not index it."
    result = invoke(FakeCloud(publish_warnings=[warning]), monkeypatch, "guides")
    assert result.exit_code == 0
    assert "search engines will not index it" in flat(result)


# ── --dry-run, --json, metadata ───────────────────────────────────────────────


def test_dry_run_lists_what_would_be_sent_and_sends_nothing(site: Path, monkeypatch) -> None:
    cloud = FakeCloud()
    result = invoke(cloud, monkeypatch, "guides", "--dry-run", key=False)
    assert result.exit_code == 0, result.output
    assert cloud.calls == [] and cloud.puts == []
    assert "assets/create-invoice/fr/step-01.png" in flat(result)
    assert "Dry run" in flat(result)


def test_dry_run_json_prints_the_create_request(site: Path, monkeypatch) -> None:
    cloud = FakeCloud()
    result = invoke(cloud, monkeypatch, "guides", "--dry-run", "--json", "--channel", "prod", key=False)
    assert result.exit_code == 0, result.output
    body = json.loads(result.stdout)
    assert body["kind"] == "guides" and body["channel"] == "prod"
    assert body["digest"] == publication_digest((f["path"], f["sha256"]) for f in body["files"])
    assert cloud.calls == []


def test_json_prints_finalizes_answer_alone_on_stdout(tmp_path: Path, monkeypatch) -> None:
    _public(monkeypatch, tmp_path, "https://docs.example.com/guides")
    cloud = FakeCloud(hosting={"base": CONTENT})
    result = invoke(cloud, monkeypatch, "guides", "--json", "--channel", "prod")
    assert result.exit_code == 0, result.output
    answer = json.loads(result.stdout)  # the seo warning went to stderr
    assert answer["publication_id"] == "pub1" and answer["status"] == "ready"
    assert answer["channel"] == {"name": "prod", "url": f"{CONTENT}editor/"}
    assert "WARNING" in result.stderr and "WARNING" not in result.stdout


def test_the_metadata_flags_and_the_last_run_reach_the_source(site: Path, tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "output").mkdir()
    (tmp_path / "output" / ".steppy-run.json").write_text(
        json.dumps({"steppy_run": 1, "run_id": "20261128T100000Z-abc123"}), encoding="utf-8"
    )
    cloud = FakeCloud()
    result = invoke(
        cloud, monkeypatch, "guides", "--branch", "main", "--commit", "1a2b3c4d", "--environment", "staging"
    )
    assert result.exit_code == 0, result.output
    source = created_body(cloud)["source"]
    assert source["run_id"] == "20261128T100000Z-abc123"
    assert source["git"]["branch"] == "main" and source["git"]["sha"] == "1a2b3c4d"
    assert source["environment"] == "staging"
    assert source["ci"] is None
    from steppy import __version__

    assert source["steppy_version"] == __version__


def test_ci_metadata_is_detected_as_for_a_run(site: Path, monkeypatch) -> None:
    monkeypatch.setenv("GITLAB_CI", "true")
    monkeypatch.setenv("CI_COMMIT_SHA", "abcdef1234567890")
    monkeypatch.setenv("CI_COMMIT_BRANCH", "main")
    monkeypatch.setenv("CI_JOB_URL", "https://gitlab.example.com/acme/app/-/jobs/7")
    monkeypatch.setenv("CI_PROJECT_PATH", "acme/app")
    cloud = FakeCloud()
    assert invoke(cloud, monkeypatch, "guides").exit_code == 0
    source = created_body(cloud)["source"]
    assert source["git"]["sha"] == "abcdef1234567890" and source["git"]["branch"] == "main"
    assert source["ci"] == {
        "provider": "gitlab-ci",
        "url": "https://gitlab.example.com/acme/app/-/jobs/7",
        "repo": "acme/app",
    }


def test_a_bad_commit_is_a_usage_error(site: Path, monkeypatch) -> None:
    cloud = FakeCloud()
    result = invoke(cloud, monkeypatch, "guides", "--commit", "not-a-sha")
    assert result.exit_code == 2
    assert "is not a commit sha" in flat(result)
    assert cloud.calls == []


# ── Tours ─────────────────────────────────────────────────────────────────────


def tours_project(tmp_path: Path, *, build_id: str = TOUR_BUILD, tree_id: str = TOUR_BUILD) -> Path:
    (tmp_path / "config.yaml").write_text(
        "apps:\n  editor: {name: E, url: 'http://localhost:3000', auth: {mode: bypass}}\n"
        "locales: [en, fr]\ndefault_locale: en\n"
        f"tours:\n  enabled: true\n  build_id: {build_id}\n  targets: [{{type: guide}}]\n",
        encoding="utf-8",
    )
    tree = tmp_path / "output" / "tours" / tree_id
    shutil.copytree(TOUR_FIXTURE, tree)
    return tree


def test_tours_are_published_for_the_build_id(tmp_path: Path, monkeypatch) -> None:
    tree = tours_project(tmp_path)
    cloud = FakeCloud()
    result = invoke(cloud, monkeypatch, "tours", "--channel", "prod")
    assert result.exit_code == 0, result.output

    assert cloud.calls == ["POST /api/v1/publications", "POST /api/v1/publications/pub1/finalize"]
    body = created_body(cloud)
    assert (body["kind"], body["site"], body["build_id"], body["seo"]) == ("tours", None, TOUR_BUILD, None)
    assert sorted(f["path"] for f in body["files"]) == sorted(p.name for p in tree.iterdir())
    assert f"{CONTENT}-/tours/v/pub1/tours.manifest.json" in flat(result)
    assert f"{CONTENT}-/tours/prod/{TOUR_BUILD}/tours.manifest.json" in flat(result)


def test_build_id_overrides_the_configured_one(tmp_path: Path, monkeypatch) -> None:
    tours_project(tmp_path, build_id="other-1")
    cloud = FakeCloud()
    assert invoke(cloud, monkeypatch, "tours").exit_code == 2, "no tree for other-1"

    result = invoke(cloud, monkeypatch, "tours", "--build-id", TOUR_BUILD)
    assert result.exit_code == 0, result.output
    assert created_body(cloud)["build_id"] == TOUR_BUILD


def test_an_edited_tour_file_fails_the_consistency_check(tmp_path: Path, monkeypatch) -> None:
    tree = tours_project(tmp_path)
    path = tree / "send-invoice.fr.json"
    path.write_bytes(path.read_bytes().replace(b'"title"', b'"title" ', 1))
    cloud = FakeCloud()
    result = invoke(cloud, monkeypatch, "tours")
    assert result.exit_code == 2
    assert "stale or was edited" in flat(result)
    assert cloud.calls == []


def test_a_tree_for_another_build_id_is_refused(tmp_path: Path, monkeypatch) -> None:
    tours_project(tmp_path, build_id="b-2", tree_id="b-2")
    result = invoke(FakeCloud(), monkeypatch, "tours")
    assert result.exit_code == 2
    assert f"is for build '{TOUR_BUILD}', expected 'b-2'" in flat(result)


def test_a_file_the_manifest_does_not_list_is_left_out(tmp_path: Path, monkeypatch) -> None:
    tree = tours_project(tmp_path)
    (tree / "notes.txt").write_text("scratch", encoding="utf-8")
    cloud = FakeCloud()
    result = invoke(cloud, monkeypatch, "tours")
    assert result.exit_code == 0, result.output
    assert "notes.txt" not in [f["path"] for f in created_body(cloud)["files"]]
    assert "not listed in the tours manifest" in flat(result)


def test_tours_need_a_tours_block(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "config.yaml").write_text(
        "apps:\n  editor: {name: E, url: 'http://localhost:3000', auth: {mode: bypass}}\n", encoding="utf-8"
    )
    result = invoke(FakeCloud(), monkeypatch, "tours")
    assert result.exit_code == 2
    assert "in-app tours are disabled" in flat(result)


def test_republishing_the_same_tours_sends_nothing(tmp_path: Path, monkeypatch) -> None:
    tours_project(tmp_path)
    cloud = FakeCloud()
    assert invoke(cloud, monkeypatch, "tours").exit_code == 0
    puts = list(cloud.puts)
    again = invoke(cloud, monkeypatch, "tours")
    assert again.exit_code == 0 and cloud.puts == puts
    assert list(cloud.publications) == ["pub1"]


def test_tours_and_guides_share_the_workspaces_blobs(tmp_path: Path, monkeypatch) -> None:
    """A guide site that republishes the tours tree (the `guide` target) sends
    none of those files again: blobs are the workspace's, by digest."""
    tree = tours_project(tmp_path)
    write_site(tmp_path / "site")
    shutil.copytree(tree, tmp_path / "site" / "tours" / TOUR_BUILD)
    use_config(monkeypatch, build_config())
    cloud = FakeCloud()
    assert invoke(cloud, monkeypatch, "tours").exit_code == 0
    tour_digests = set(cloud.puts)
    assert invoke(cloud, monkeypatch, "guides").exit_code == 0
    assert not tour_digests & set(cloud.puts[len(tour_digests) :])
