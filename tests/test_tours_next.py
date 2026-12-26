"""``next:`` in the tours compiler: which tours a finished tour may offer."""

import json
import re

import pytest
from typer.testing import CliRunner

from steppy.cli import app

CONFIG = """
apps:
  editor: {name: E, url: 'http://localhost:3000', auth: {mode: bypass}}
  reviewer: {name: R, url: 'http://localhost:3000', auth: {mode: bypass}}
locales: [en]
default_locale: en
tours:
  enabled: true
  build_id: b-1
  targets: [{type: app-assets, path: ./app/assets/tours}]
"""


class Project:
    def __init__(self, root):
        self.root = root
        (root / "scenarios").mkdir()
        (root / "app" / "assets").mkdir(parents=True)
        (root / "config.yaml").write_text(CONFIG, encoding="utf-8")

    def scenario(self, slug, *, next_yaml="", tour="tour: true", role="editor", route="/invoices"):
        (self.root / "scenarios" / f"{slug}.md").write_text(
            f"---\ntitle: The {slug} tour\n{next_yaml}{tour}\n---\n\n"
            f"### 1. Open\n- role: {role}\n- action: navigate\n- target: {route}\n\n"
            f"### 2. Go\n- role: {role}\n- action: click\n- selector: '[data-testid=\"go\"]'\n"
            '- guide-text:\n    en: "Click."\n',
            encoding="utf-8",
        )

    def run(self, *args):
        result = CliRunner().invoke(app, list(args))
        return result.exit_code, re.sub(r"\s+", " ", result.output)

    def tour(self, tour_id):
        return json.loads((self.root / "app/assets/tours" / f"{tour_id}.en.json").read_text(encoding="utf-8"))


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return Project(tmp_path)


def test_a_tour_file_carries_the_ids_not_the_scenario_names(project):
    project.scenario("editor--create", next_yaml="next: [editor--send, editor--archive]\n")
    project.scenario("editor--send", tour="tour: {id: send-invoice}")
    project.scenario("editor--archive")
    code, output = project.run("tours")
    assert code == 0, output
    assert project.tour("editor--create")["next"] == ["send-invoice", "editor--archive"]
    assert "next" not in project.tour("send-invoice")


def test_what_belongs_to_the_guides_is_left_out(project):
    project.scenario(
        "editor--create",
        next_yaml="next: [editor--no-tour, {url: 'https://example.com/', title: Course}, editor--send]\n",
    )
    project.scenario("editor--no-tour", tour="tour: false")
    project.scenario("editor--send")
    code, output = project.run("tours", "--explain")
    assert code == 0, output
    assert project.tour("editor--create")["next"] == ["editor--send"]
    assert "next-no-tour" in output and "'editor--no-tour' has no in-app tour" in output
    assert "next-no-tour" not in project.run("tours")[1]  # an info, not a warning


def test_another_roles_tour_is_a_warning_and_left_out(project):
    project.scenario("editor--create", next_yaml="next: [reviewer--approve]\n")
    project.scenario("reviewer--approve", role="reviewer")
    code, output = project.run("tours")
    assert code == 0, output
    assert "next-other-role" in output
    assert "next" not in project.tour("editor--create")


def test_a_route_parameter_the_tour_does_not_know_is_a_warning(project):
    project.scenario("editor--create", next_yaml="next: [editor--send]\n")
    project.scenario("editor--send", tour="tour: {entry: '/invoices/:invoiceId'}", route="/invoices/1001")
    code, output = project.run("tours")
    assert code == 0, output
    assert "next-params-missing" in output and "invoiceId" in output
    # Kept: the app may have passed it to start(), and the overlay checks.
    assert project.tour("editor--create")["next"] == ["editor--send"]


def test_a_shared_route_parameter_is_fine(project):
    entry = "tour: {entry: '/invoices/:invoiceId'}"
    project.scenario("editor--edit", next_yaml="next: [editor--send]\n", tour=entry, route="/invoices/1001")
    project.scenario("editor--send", tour=entry, route="/invoices/1001")
    code, output = project.run("tours")
    assert code == 0, output
    assert "next-params-missing" not in output


@pytest.mark.parametrize("command", ["tours", "validate", "generate"])
def test_an_unknown_scenario_is_an_error_everywhere(project, command):
    project.scenario("editor--create", next_yaml="next: [editor--sned]\n")
    project.scenario("editor--send")
    code, output = project.run(command)
    assert code == 1
    assert "unknown scenario 'editor--sned'. Did you mean 'editor--send'?" in output
    assert not (project.root / "app/assets/tours").exists()


def test_without_next_the_tour_file_is_the_same_bytes(project):
    path = project.root / "app/assets/tours/editor--create.en.json"
    project.scenario("editor--send")
    project.scenario("editor--create")
    assert project.run("tours")[0] == 0
    before = path.read_bytes()
    project.scenario("editor--create", next_yaml="next: [{url: 'https://example.com/', title: Course}]\n")
    assert project.run("tours")[0] == 0
    assert path.read_bytes() == before  # nothing for a tour to offer: no empty field
