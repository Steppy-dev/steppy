"""``next:`` in a scenario's frontmatter: what it accepts, and what the CLI says about it."""

import pytest
import yaml
from pydantic import ValidationError
from typer.testing import CliRunner

from steppy.cli import app
from steppy.models import NextEntry
from steppy.next_guides import closest_slug, next_up_label, next_up_line, pick_text
from steppy.parser import ParseError, lint_next_targets, parse_scenario_file

STEPS = """
### 1. Open the list
- role: editor
- action: navigate
- target: /invoices
"""


def write(directory, slug, *, next_yaml="", tags="", extra=""):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{slug}.md"
    path.write_text(f"---\ntitle: {slug}\n{tags}{next_yaml}{extra}---\n{STEPS}", encoding="utf-8")
    return path


# ── The syntax ────────────────────────────────────────────────────────────────


def test_every_form_of_an_entry_parses(tmp_path):
    path = write(
        tmp_path,
        "create-invoice",
        next_yaml="""next:
  - send-invoice
  - scenario: add-product
    title: {en: Add a product, fr: Ajouter un produit}
    description: One   line
  - url: https://example.com/academy?a=1&b=2
    title: Read the course
""",
    )
    first, second, third = parse_scenario_file(path).next
    assert (first.scenario, first.title, first.url) == ("send-invoice", None, None)
    assert second.title == {"en": "Add a product", "fr": "Ajouter un produit"}
    assert second.description == "One line"
    assert (third.scenario, third.url) == (None, "https://example.com/academy?a=1&b=2")


def test_a_scenario_without_next_has_none(tmp_path):
    assert parse_scenario_file(write(tmp_path, "a")).next is None


@pytest.mark.parametrize(
    "value, message",
    [
        ("[]", "1 to 3 entries (got 0)"),
        ("[a, b, c, d]", "1 to 3 entries (got 4)"),
        ("send-invoice", "must be a list"),
        ("[send-invoice, send-invoice]", "points to 'send-invoice' twice"),
        ("[{url: 'https://example.com/'}]", "needs a 'title'"),
        ("[{url: 'javascript:alert(1)', title: x}]", "absolute http(s) address"),
        ("[{url: '//example.com/a', title: x}]", "absolute http(s) address"),
        ("[{url: '/docs', title: x}]", "absolute http(s) address"),
        ("[{url: 'https://exa mple.com/', title: x}]", "whitespace"),
        ("[{title: x}]", "exactly one of 'scenario' and 'url'"),
        ("[{scenario: a, url: 'https://example.com/', title: x}]", "exactly one of 'scenario' and 'url'"),
        ("[{scenario: a, title: ''}]", "must not be empty"),
        ("[{scenario: a, title: {}}]", "must not be empty"),
        ("[{scenario: a, titel: x}]", "Extra inputs are not permitted"),
    ],
)
def test_a_malformed_list_is_refused_naming_the_file(tmp_path, value, message):
    path = write(tmp_path, "create-invoice", next_yaml=f"next: {value}\n")
    with pytest.raises((ParseError, ValidationError)) as error:
        parse_scenario_file(path)
    assert message in str(error.value)
    assert "create-invoice.md" in str(error.value)


def test_a_url_keeps_what_the_author_wrote():
    assert NextEntry(url=" HTTPS://Example.com/A ", title="x").url == "HTTPS://Example.com/A"


# ── Shared vocabulary ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "locale, label",
    [("en", "Up next"), ("fr-BE", "À suivre"), ("nl_BE", "Hierna"), ("de", "Als Nächstes"), ("es", "Up next")],
)
def test_the_label_follows_the_language(locale, label):
    assert next_up_label(locale) == label


def test_the_one_line_form_is_punctuated_per_language():
    assert next_up_line("en", "Send") == "Up next: Send"
    assert next_up_line("fr-BE", "Envoyer") == "À suivre\u00a0: Envoyer"


def test_a_text_missing_in_a_language_falls_back():
    text = {"fr": "un", "nl": "een"}
    assert pick_text(text, "fr-BE", "nl") == "un"
    assert pick_text(text, "de", "nl") == "een"
    assert pick_text(text, "de", "en") == "un"  # not even in the default locale: still a usable link
    assert pick_text(None, "de", "en") is None


@pytest.mark.parametrize(
    "wanted, found",
    [("send-invoise", "send-invoice"), ("send-invoice.md", "send-invoice"), ("zzz", None)],
)
def test_the_closest_slug(wanted, found):
    assert closest_slug(wanted, {"send-invoice", "add-product"}) == found


# ── validate and generate ─────────────────────────────────────────────────────


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    auth = {"mode": "bypass", "bypass": {"local_storage": {"a": "b"}}}
    config = {"apps": {"editor": {"name": "Editor", "url": "http://localhost:4200", "auth": auth}}}
    (tmp_path / "config.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")
    return tmp_path


def run(*args):
    result = CliRunner().invoke(app, list(args))
    return result.exit_code, " ".join(result.output.split())


@pytest.mark.parametrize("command", [("validate",), ("generate",), ("validate", "scenarios/create-invoice.md")])
def test_an_unknown_target_fails_with_a_suggestion(project, command):
    write(project / "scenarios", "create-invoice", next_yaml="next: [send-invoise]\n")
    write(project / "scenarios", "send-invoice")
    code, output = run(*command)
    assert code == 1
    assert "create-invoice" in output
    assert "unknown scenario 'send-invoise'. Did you mean 'send-invoice'?" in output


def test_generate_writes_nothing_when_a_link_is_broken(project):
    write(project / "scenarios", "create-invoice", next_yaml="next: [nowhere]\n")
    code, _ = run("generate")
    assert code == 1
    assert not list(project.rglob("test_*.py"))


def test_a_scenario_cannot_follow_itself(project):
    write(project / "scenarios", "create-invoice", next_yaml="next: [create-invoice]\n")
    code, output = run("validate")
    assert code == 1
    assert "points to this scenario itself" in output


def test_a_loop_between_two_scenarios_is_fine(project):
    tags = "tags: [user-guide-editor]\n"
    write(project / "scenarios", "a", next_yaml="next: [b]\n", tags=tags)
    write(project / "scenarios", "b", next_yaml="next: [a]\n", tags=tags)
    code, output = run("validate")
    assert code == 0, output
    assert "nothing will propose it" not in output


def test_selecting_one_scenario_does_not_break_its_links(project):
    write(project / "scenarios", "a", next_yaml="next: [b]\n", tags="tags: [smoke]\n")
    write(project / "scenarios", "b")
    code, output = run("generate", "--tag", "smoke")
    assert code == 0, output


def test_a_target_nobody_will_show_is_a_warning(project):
    write(project / "scenarios", "a", next_yaml="next: [b]\n")
    write(project / "scenarios", "b")
    code, output = run("validate")
    assert code == 0, output
    assert "a: next: 'b' has neither a guide nor an in-app tour" in output


def test_the_generated_tests_do_not_depend_on_next(project):
    write(project / "scenarios", "b")
    path = write(project / "scenarios", "a")
    outputs = []
    for next_yaml in ("", "next: [b]\n"):
        write(project / "scenarios", "a", next_yaml=next_yaml)
        code, output = run("generate")
        assert code == 0, output
        outputs.append({p.name: p.read_bytes() for p in sorted((project / "tests").rglob("*.py"))})
    assert path.exists() and outputs[0]
    assert outputs[0] == outputs[1]


def test_the_lint_accepts_a_tour_as_a_destination(tmp_path):
    a = parse_scenario_file(write(tmp_path, "a", next_yaml="next: [b]\n"))
    b = parse_scenario_file(write(tmp_path, "b", extra="tour: true\n"))
    assert lint_next_targets([a, b], tours_default=False) == []
    assert len(lint_next_targets([a, b], tours_default=None)) == 1  # tours are off
