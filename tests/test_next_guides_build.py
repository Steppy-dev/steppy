"""What ``steppy build`` and ``steppy guide`` make of a scenario's ``next:`` list."""

import json
import re
import struct
import zlib
from pathlib import Path

import pytest

from steppy.build import BuildAssembler, BuildError
from steppy.build_models import BuildConfig
from steppy.guide import GuideAssembler
from steppy.models import SteppyConfig, VideoConfig

LOCALES = ("en", "fr", "nl")
TITLES = {
    "create-invoice": {"en": "Create an invoice", "fr": "Créer une facture", "nl": "Een factuur maken"},
    "send-invoice": {"en": "Send an invoice", "fr": "Envoyer une facture", "nl": "Een factuur versturen"},
    "add-product": {"en": "Add a product", "fr": "Ajouter un produit"},
}
ALL_MODES = ["stepbystep", "interactive", "video"]


def _png() -> bytes:
    def chunk(tag, data):
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0)
    pixels = zlib.compress(b"".join(b"\0" + b"\xff" * 24 for _ in range(8)))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels) + chunk(b"IEND", b"")


SIDECAR = {
    "viewport": {"width": 1280, "height": 720},
    "target": {"kind": "single", "bbox": {"x": 10, "y": 10, "width": 80, "height": 40}},
}


class Site:
    """A three-guide project. Scenario files are ``editor--<guide slug>.md``."""

    def __init__(self, root: Path):
        self.root = root
        for slug in TITLES:
            self.scenario(slug)

    def scenario(self, slug: str, next_yaml: str = "", tags: str = "user-guide-editor") -> None:
        text = "\n".join(f'  {loc}: "Click"' for loc in LOCALES)
        path = self.root / "scenarios" / f"editor--{slug}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            f"---\ntitle: The {slug} scenario\ntags: [{tags}]\n{next_yaml}guide:\n  enabled: true\n---\n\n"
            "### 1. Click\n- role: editor\n- action: click\n- selector: '#a'\n- screenshot: editor\n"
            f"- guide-text:\n{text}\n",
            encoding="utf-8",
        )
        shots = self.root / "output" / "screenshots" / f"editor--{slug}"
        shots.mkdir(parents=True, exist_ok=True)
        (shots / "step-01.png").write_bytes(_png())
        (shots / "step-01.json").write_text(json.dumps(SIDECAR), encoding="utf-8")

    def config(self, *, target="static", modes=None, slugs=tuple(TITLES), **extra) -> BuildConfig:
        modes = modes or {}
        guides = [
            {
                "slug": slug,
                "title": TITLES[slug],
                "scenario": f"editor--{slug}.md",
                "modes": modes.get(slug, ALL_MODES),
            }
            for slug in slugs
        ]
        return BuildConfig(
            **{
                "scenariosRoot": "scenarios",
                "outputDir": "site",
                "assetsDir": "assets",
                "role": "editor",
                "locales": list(LOCALES),
                "defaultLocale": "en",
                "target": target,
                "site": {"title": "Guides"},
                "guides": guides,
                "navbar": {"order": list(slugs)},
                **extra,
            }
        )

    def build(self, *, steppy_config=None, video=True, **config) -> None:
        self.assembler = BuildAssembler(
            self.config(**config),
            project_root=self.root,
            steppy_config=steppy_config or SteppyConfig(apps={}, auth={}),
        )
        self.assembler.build_all(video=video)

    def read(self, path: str) -> str:
        return (self.root / "site" / path).read_text(encoding="utf-8")

    def manifest(self, slug: str) -> dict:
        return json.loads(self.read(f"{slug}/guide.json"))

    def tree(self) -> dict[str, bytes]:
        return {
            p.relative_to(self.root).as_posix(): p.read_bytes()
            for folder in ("site", "assets")
            for p in sorted((self.root / folder).rglob("*"))
            if p.is_file()
        }


@pytest.fixture
def jobs(monkeypatch):
    import steppy.video as video

    seen = []

    def fake(batch, options=None, **kwargs):
        seen.extend(batch)
        for job in batch:
            job.out.parent.mkdir(parents=True, exist_ok=True)
            job.out.write_bytes(b"MP4")
            job.vtt.write_text("WEBVTT\n", encoding="utf-8")
            job.poster.write_bytes(b"JPG")
        return [video.VideoResult(job=job, ok=True) for job in batch]

    monkeypatch.setattr(video, "render_videos", fake)
    monkeypatch.setattr(video, "find_ffmpeg", lambda options: "ffmpeg")
    return seen


@pytest.fixture
def site(tmp_path, monkeypatch, jobs):
    monkeypatch.chdir(tmp_path)
    return Site(tmp_path)


def links(html: str) -> list[tuple[str, str]]:
    """``(href, title)`` of every suggestion in a page's first visible block."""
    block = re.search(r'<nav class="steppy-next-guides"(?![^>]* hidden).*?</nav>', html, re.DOTALL)
    if block is None:
        return []
    found = re.findall(r'<a [^>]*href="([^"]+)"[^>]*>(.*?)</a>', block.group(0), re.DOTALL)
    return [(href, " ".join(re.sub(r"<[^>]+>|→", " ", body).split())) for href, body in found]


# ── Static site ───────────────────────────────────────────────────────────────


def test_a_page_links_the_next_page_in_its_language(site):
    site.scenario("create-invoice", "next: [editor--send-invoice]\n")
    site.build()
    assert links(site.read("create-invoice/en.html")) == [("../send-invoice/en.html", "Send an invoice")]
    assert links(site.read("create-invoice/nl.html")) == [("../send-invoice/nl.html", "Een factuur versturen")]
    assert ">Hierna</h2>" in site.read("create-invoice/nl.html")
    assert links(site.read("send-invoice/en.html")) == []


def test_an_entry_can_have_its_own_words_and_leave_the_site(site):
    site.scenario(
        "create-invoice",
        """next:
  - scenario: editor--add-product
    title: {en: 'Products & <prices>'}
    description: {en: So you never type it again}
  - url: https://example.com/a?b=1&c=2
    title: Read the course
""",
    )
    site.build()
    html = site.read("create-invoice/fr.html")
    assert links(html) == [
        ("../add-product/fr.html", "Products &amp; &lt;prices&gt; So you never type it again"),
        ("https://example.com/a?b=1&amp;c=2", "Read the course"),
    ]


def test_a_title_missing_in_a_language_falls_back_to_the_default_one(site):
    site.scenario("create-invoice", "next: [editor--add-product]\n")
    site.build()
    assert links(site.read("create-invoice/nl.html")) == [("../add-product/nl.html", "Add a product")]


def test_a_link_keeps_the_mode_when_the_target_has_it(site):
    site.scenario("create-invoice", "next: [editor--send-invoice, editor--add-product]\n")
    site.build(modes={"add-product": ["stepbystep"]})
    first, second = site.manifest("create-invoice")["next"]
    assert first["href"] == {loc: f"../send-invoice/interactive.html?lang={loc}" for loc in LOCALES}
    assert second["href"] == {loc: f"../add-product/{loc}.html" for loc in LOCALES}
    assert first["title"] == TITLES["send-invoice"]
    assert second["title"]["nl"] == "Add a product"
    video = links(site.read("create-invoice/video.html"))
    assert [href for href, _ in video] == ["../send-invoice/video.html?lang=en", "../add-product/en.html"]


def test_a_video_nobody_rendered_is_not_linked(site):
    site.scenario("create-invoice", "next: [editor--send-invoice]\n")
    site.build(video=False)
    assert not (site.root / "site" / "create-invoice" / "video.html").exists()
    assert site.assembler._next_href(site.assembler._next_guides["create-invoice"][0], "video", "en").endswith(
        "/en.html"
    )


def test_language_detection_does_not_override_the_readers_language(site):
    site.scenario("create-invoice", "next: [editor--send-invoice]\n")
    site.build(autoDetect={"locale": True})
    assert links(site.read("create-invoice/nl.html"))[0][0] == "../send-invoice/nl.html?lang=nl"


def test_the_links_are_relative_so_a_version_prefix_works(site):
    site.scenario("create-invoice", "next: [editor--send-invoice]\n")
    site.build()
    for name in ("en.html", "video.html"):
        for href, _ in links(site.read(f"create-invoice/{name}")):
            assert (site.root / "site" / "create-invoice" / href.split("?")[0]).resolve().is_file()


# ── What fails, what warns ────────────────────────────────────────────────────


def said(capsys) -> str:
    streams = capsys.readouterr()
    return " ".join((streams.out + streams.err).split())


def test_an_unknown_scenario_fails_before_the_old_site_is_wiped(site):
    site.build()
    before = site.tree()
    site.scenario("create-invoice", "next: [editor--send-invoise]\n")
    with pytest.raises(BuildError) as error:
        site.build()
    message = str(error.value)
    assert "editor--create-invoice.md" in message
    assert "unknown scenario 'editor--send-invoise'. Did you mean 'editor--send-invoice'?" in message
    assert site.tree() == before


def test_a_scenario_without_a_guide_in_this_build_is_left_out(site, capsys):
    site.scenario("create-invoice", "next: [editor--add-product, editor--send-invoice]\n")
    site.build(slugs=("create-invoice", "send-invoice"))
    assert "'editor--add-product' has neither a guide in this build nor an in-app tour" in said(capsys)
    assert [title for _, title in links(site.read("create-invoice/en.html"))] == ["Send an invoice"]


def test_a_scenario_behind_two_guides_links_the_first(site, capsys):
    site.scenario("create-invoice", "next: [editor--send-invoice]\n")
    config = site.config()
    twin = config.guides[1].model_copy(update={"slug": "send-invoice-short"})
    config = config.model_copy(update={"guides": [*config.guides, twin]})
    BuildAssembler(config, project_root=site.root, steppy_config=SteppyConfig(apps={}, auth={})).build_all()
    assert "is the scenario of 2 guides" in said(capsys)
    assert links(site.read("create-invoice/en.html"))[0][0] == "../send-invoice/en.html"


# ── nextGuides.fromOnboarding ─────────────────────────────────────────────────

PATH = {"onboarding": {"enabled": True, "guides": ["create-invoice", "send-invoice", "add-product"]}}


def titles_after(site, slug) -> list[str]:
    return [title for _, title in links(site.read(f"{slug}/en.html"))]


def test_the_onboarding_path_is_opt_in(site):
    site.build(**PATH)
    assert titles_after(site, "create-invoice") == []


def test_the_onboarding_path_comes_first(site):
    site.scenario("create-invoice", "next: [editor--add-product]\n")
    site.build(**PATH, nextGuides={"fromOnboarding": True})
    assert titles_after(site, "create-invoice") == ["Send an invoice", "Add a product"]
    assert titles_after(site, "send-invoice") == ["Add a product"]
    assert titles_after(site, "add-product") == []


def test_a_guide_listed_twice_is_offered_once_in_the_authors_words(site):
    site.scenario(
        "create-invoice",
        "next:\n  - editor--add-product\n  - {scenario: editor--send-invoice, title: Now send it}\n",
    )
    site.build(**PATH, nextGuides={"fromOnboarding": True})
    assert titles_after(site, "create-invoice") == ["Now send it", "Add a product"]


def test_never_more_than_three(site):
    urls = "".join(f"  - {{url: 'https://example.com/{n}', title: Page {n}}}\n" for n in (1, 2, 3))
    site.scenario("create-invoice", f"next:\n{urls}")
    site.build(**PATH, nextGuides={"fromOnboarding": True})
    assert titles_after(site, "create-invoice") == ["Send an invoice", "Page 1", "Page 2"]


# ── Without `next` ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("target", ["static", "angular"])
def test_a_project_without_next_gets_no_trace_of_it(site, target):
    site.build(target=target)
    for path, content in site.tree().items():
        if path.endswith((".js", ".css", ".map", ".png", ".mp4", ".jpg")):
            continue
        text = content.decode("utf-8")
        for needle in ("next-guides", "NextGuides", "nextGuides", "steppy-video-next", "nextUp", '"next"'):
            assert needle not in text, f"{path}: {needle}"


# ── Angular ───────────────────────────────────────────────────────────────────


def test_angular_goes_through_the_router_and_the_translations(site):
    site.scenario("create-invoice", "next: [{scenario: editor--send-invoice, description: {en: Two minutes}}]\n")
    site.build(target="angular")
    assert (site.root / "site" / "_next" / "next-guides.component.ts").is_file()
    page = site.read("create-invoice/create-invoice.component.ts")
    assert "slug: 'send-invoice'" in page or '"slug": "send-invoice"' in page
    assert "app-guide-next-guides" in page
    assert "app-guide-next-guides" not in site.read("send-invoice/send-invoice.component.ts")
    strings = json.loads(site.read("i18n/editor/nl.json"))["EDITOR"]
    assert strings["ui"]["nextUp"] == "Hierna"
    manifest = json.loads((site.root / "assets" / "create-invoice" / "guide.json").read_text(encoding="utf-8"))
    assert manifest["next"][0]["slug"] == "send-invoice"
    assert manifest["next"][0]["href"] is None  # only the app knows where its routes are mounted


# ── Video ─────────────────────────────────────────────────────────────────────


def _outros(jobs, slug="create-invoice") -> dict[str, str]:
    return {job.locale: job.outro for job in jobs if slug in job.out.as_posix()}


def test_the_end_card_names_nothing_by_default(site, jobs):
    site.scenario("create-invoice", "next: [editor--send-invoice]\n")
    site.build()
    assert set(_outros(jobs).values()) == {"Guides"}
    assert all("next" not in job.manifest for job in jobs)


def test_outro_next_names_the_first_suggestion(site, jobs):
    site.scenario("create-invoice", "next: [editor--send-invoice, editor--add-product]\n")
    config = SteppyConfig(apps={}, auth={}, video={"outro_next": True})
    site.build(steppy_config=config)
    assert _outros(jobs) == {
        "en": "Guides · Up next: Send an invoice",
        "fr": "Guides · À suivre\u00a0: Envoyer une facture",
        "nl": "Guides · Hierna: Een factuur versturen",
    }
    assert set(_outros(jobs, "add-product").values()) == {"Guides"}
    assert all("next" not in job.manifest for job in jobs)


def test_turning_outro_next_on_keeps_the_videos_that_announce_nothing(site, jobs):
    from steppy.video import job_fingerprint

    site.scenario("create-invoice", "next: [editor--send-invoice]\n")
    prints = []
    for outro_next in (False, True):
        jobs.clear()
        site.build(steppy_config=SteppyConfig(apps={}, auth={}, video={"outro_next": outro_next}))
        options = VideoConfig(outro_next=outro_next)
        prints.append({job.out.parent.name + job.locale: job_fingerprint(job, options, "bundle") for job in jobs})
    changed = {key for key in prints[0] if prints[0][key] != prints[1][key]}
    assert changed == {f"create-invoice{loc}" for loc in LOCALES}


# ── Markdown guides ───────────────────────────────────────────────────────────


def _markdown(site, locale="en") -> str:
    auth = {"mode": "bypass", "bypass": {"local_storage": {"a": "b"}}}
    config = SteppyConfig(apps={"editor": {"name": "Editor", "url": "http://localhost:4200", "auth": auth}}, auth={})
    out = site.root / "guides"
    GuideAssembler(config, project_root=site.root).generate_guides_for_tag(
        "user-guide-editor", [locale], site.root / "scenarios", out, site.root / "output" / "screenshots"
    )
    return next(out.rglob("editor--create-invoice.md")).read_text(encoding="utf-8")


def test_a_markdown_guide_ends_on_a_list_of_links(site):
    site.scenario(
        "create-invoice",
        """next:
  - editor--send-invoice
  - {url: 'https://example.com/a_(b)', title: 'The [course]', description: Ten minutes}
  - editor--add-product
""",
    )
    site.scenario("add-product", tags="user-guide-reviewer")  # another folder: nothing to link
    text = _markdown(site, "fr")
    assert "## À suivre" in text
    listed = [line for line in text.splitlines() if line.startswith("- [")]
    assert listed[0] == "- [The send-invoice scenario](./editor--send-invoice.md)"
    assert listed[1].endswith(" — Ten minutes") and "example.com" in listed[1]
    assert len(listed) == 2


def test_a_markdown_guide_without_next_has_no_heading(site):
    assert "Up next" not in _markdown(site)
