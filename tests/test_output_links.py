"""``steppy guide`` and ``steppy build`` keep links under ``output/`` inside it.

A project's ``output/`` may be an unpacked results bundle from elsewhere, and a
tar keeps symlinks: ``step-01.png`` linking to ``~/.ssh/id_rsa`` would be read,
and copied by ``steppy build`` into a site that gets published. A symlink or a
Windows junction that leads outside ``output/`` is skipped, with one warning per
link; a link that stays inside, and an ``output/`` that is itself a link, keep
working (``safe_paths.LinkGuard``).
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from steppy.build import BuildAssembler
from steppy.guide import GuideAssembler
from steppy.models import SteppyConfig
from steppy.safe_paths import LinkGuard, output_boundary
from tests.test_build import _make_config, _make_scenario, _make_screenshots

SECRET = b"the contents of a private key"


def _symlink(link: Path, target: Path) -> None:
    try:
        os.symlink(target, link, target_is_directory=target.is_dir())
    except (OSError, NotImplementedError) as e:  # Windows without the privilege
        pytest.skip(f"cannot create a symlink here: {e}")


def _junction(link: Path, target: Path) -> None:
    if os.name != "nt":
        _symlink(link, target)
        return
    import _winapi

    _winapi.CreateJunction(str(target.resolve()), str(link))


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    _make_screenshots(root / "output", "demo")  # output/screenshots/demo/step-0{1,2}.{png,json}
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "id_rsa").write_bytes(SECRET)
    (outside / "demo").mkdir()
    for name in ("step-01.png", "step-01.json"):
        (outside / "demo" / name).write_bytes(SECRET)
    return root


def _assembler(root: Path) -> tuple[GuideAssembler, list[str]]:
    said: list[str] = []
    assembler = GuideAssembler(SteppyConfig(apps={}, auth={}), project_root=root)
    assembler.warn = said.append
    return assembler, said


def test_a_file_linked_outside_output_is_skipped_with_one_warning(project):
    shots = project / "output" / "screenshots"
    (shots / "demo" / "step-01.png").unlink()
    _symlink(shots / "demo" / "step-01.png", project.parent / "outside" / "id_rsa")
    assembler, said = _assembler(project)
    assert assembler._get_screenshot_path("demo", 1, shots) is None
    assert assembler._frame_screenshot_path("demo", 1, shots) is None
    assert assembler._get_screenshot_path("demo", 2, shots) is not None
    assert said == ["skipped 'output/screenshots/demo/step-01.png': a link that leads outside output/"]
    assert assembler.link_warnings == said


def test_a_directory_junction_outside_output_is_skipped_as_a_whole(project):
    shots = project / "output" / "screenshots"
    _junction(shots / "elsewhere", project.parent / "outside" / "demo")
    assembler, said = _assembler(project)
    assert assembler._get_screenshot_path("elsewhere", 1, shots) is None
    assert assembler._load_sidecar("elsewhere", 1, shots) is None
    assert assembler.resolve_capture_segments("elsewhere", shots, "fr", None) == (None, None)
    assert said == ["skipped 'output/screenshots/elsewhere': a link that leads outside output/"]


def test_a_layout_directory_linked_outside_is_no_layout(project):
    shots = project / "output" / "screenshots"
    _junction(shots / "demo" / "mobile", project.parent / "outside" / "demo")
    assembler, said = _assembler(project)
    assert assembler._discover_layouts("demo", shots) == []
    assert len(said) == 1


def test_a_link_that_stays_inside_output_keeps_working(project):
    shots = project / "output" / "screenshots"
    (shots / "copy").mkdir()
    _symlink(shots / "copy" / "step-01.png", shots / "demo" / "step-01.png")
    _junction(shots / "alias", shots / "demo")
    assembler, said = _assembler(project)
    assert assembler._get_screenshot_path("copy", 1, shots) is not None
    assert assembler._get_screenshot_path("alias", 2, shots) is not None
    assert assembler._load_sidecar("alias", 1, shots) is not None
    assert said == []


def test_an_output_directory_that_is_a_link_itself_keeps_working(tmp_path):
    real = tmp_path / "big-disk" / "output"
    _make_screenshots(real, "demo")
    root = tmp_path / "project"
    root.mkdir()
    _junction(root / "output", real)
    assembler, said = _assembler(root)
    assert assembler._get_screenshot_path("demo", 1, root / "output" / "screenshots") is not None
    assert said == []


def test_a_screenshots_folder_configured_outside_output_is_its_own_boundary(tmp_path):
    root = tmp_path / "project"
    shots = _make_screenshots(root, "demo")  # project/screenshots, not under output/
    assert output_boundary(shots, root) == (Path(os.path.abspath(shots)), "screenshots/")
    (tmp_path / "id_rsa").write_bytes(SECRET)
    _symlink(shots / "demo" / "step-03.png", tmp_path / "id_rsa")
    assembler, said = _assembler(root)
    assert assembler._get_screenshot_path("demo", 2, shots) is not None
    assert assembler._get_screenshot_path("demo", 3, shots) is None
    assert said == ["skipped 'screenshots/demo/step-03.png': a link that leads outside screenshots/"]


def test_a_guard_says_each_link_once_and_leaves_paths_outside_its_root_alone(tmp_path):
    root = tmp_path / "output"
    (root / "a").mkdir(parents=True)
    (tmp_path / "secret").mkdir()
    _junction(root / "a" / "out", tmp_path / "secret")
    guard = LinkGuard(root, label="output/", project_root=tmp_path)
    assert not guard.allows(root / "a" / "out" / "x.png")
    assert not guard.allows(root / "a" / "out" / "y.png")
    assert guard.allows(tmp_path / "elsewhere.png")
    assert guard.allows(root / "a" / "missing.png")
    assert guard.warnings == ["skipped 'output/a/out': a link that leads outside output/"]


def test_steppy_build_copies_no_file_linked_outside_output(project, capsys):
    _make_scenario(project / "scenarios", "demo.md")
    _symlink(project / "output" / "screenshots" / "demo" / "step-03.png", project.parent / "outside" / "id_rsa")
    config = _make_config(
        project,
        target="static",
        screenshotsDir="./output/screenshots",
        guides=[{"slug": "demo", "title": "Demo", "scenario": "demo.md"}],
        navbar={"order": ["demo"]},
    )
    BuildAssembler(config, project).build_all()
    site = project / "output" / "generated"
    assert (site / "assets" / "demo" / "step-01.png").is_file()
    assert not (site / "assets" / "demo" / "step-03.png").exists()
    for path in site.rglob("*"):
        assert not path.is_file() or SECRET not in path.read_bytes(), path
    err = capsys.readouterr().err
    assert err.count("a link that leads outside output/") == 1
    assert "output/screenshots/demo/step-03.png" in err


def test_steppy_guide_skips_it_and_says_so(project, monkeypatch):
    from typer.testing import CliRunner

    from steppy.cli import app

    (project / "config.yaml").write_text(
        "apps:\n  editor: {name: Demo, url: 'http://127.0.0.1:9', auth: {mode: bypass}}\nlocales: [fr]\ndefault_locale: fr\n",
        encoding="utf-8",
    )
    _make_scenario(project / "scenarios", "demo.md")
    shots = project / "output" / "screenshots" / "demo"
    (shots / "step-01.png").unlink()
    _symlink(shots / "step-01.png", project.parent / "outside" / "id_rsa")
    monkeypatch.chdir(project)
    result = CliRunner().invoke(app, ["guide", "--tag", "user-guide-editor", "--locale", "fr"], env={"COLUMNS": "300"})
    assert "skipped 'output/screenshots/demo/step-01.png': a link that leads outside output/" in result.output
    assert result.output.count("a link that leads outside") == 1
    for path in (project / "output" / "guides").rglob("*"):
        assert not path.is_file() or SECRET not in path.read_bytes(), path
