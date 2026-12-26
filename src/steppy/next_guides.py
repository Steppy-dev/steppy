"""What to read next: the vocabulary shared by every output that renders ``next``.

A scenario declares its follow-ups once, in the frontmatter ``next:`` list
(``models.NextEntry``). Each output then resolves them its own way — ``build``
to pages, ``guide`` to Markdown files, the tours compiler to tour ids — and
this module holds what they must agree on: the block's label in each built-in
language, how a localised text falls back, and what makes an entry invalid.

A leaf module: standard library plus the ``locales`` and ``tour_spec`` leaves.
``models`` and ``parser`` import it, so it must stay as cheap as they are.
"""

from __future__ import annotations

from difflib import get_close_matches
from pathlib import Path
from typing import Iterable, Optional, Union
from urllib.parse import urlsplit

from .locales import base_language

# The most entries a scenario may list, and the most a reader is ever offered.
from .tour_spec import MAX_NEXT as MAX_NEXT

#: The block's heading. The player carries the same table (``nextUp`` in
#: ``packages/player/src/ui/strings.ts``); guard: ``tests/test_next_guides_sync.py``.
NEXT_UP_LABELS: dict[str, str] = {
    "en": "Up next",
    "fr": "À suivre",
    "nl": "Hierna",
    "de": "Als Nächstes",
}


def next_up_label(locale: str) -> str:
    """The heading in ``locale``: exact tag, then its base language, then English."""
    return NEXT_UP_LABELS.get(locale) or NEXT_UP_LABELS.get(base_language(locale)) or NEXT_UP_LABELS["en"]


def next_up_line(locale: str, title: str) -> str:
    """The heading and one title on a single line, for the end card of a video."""
    colon = "\u00a0: " if base_language(locale) == "fr" else ": "
    return f"{next_up_label(locale)}{colon}{title}"


def pick_text(value: Union[str, dict[str, str], None], locale: str, default_locale: str) -> Optional[str]:
    """An authored text in ``locale``, never empty-handed when there is one.

    The rungs of ``build.pick_locale`` (exact tag, base language, default
    locale), then whatever the author wrote first: an entry in the wrong
    language is still a usable link, an entry without a title is not.
    """
    if value is None or isinstance(value, str):
        return value
    for key in (locale, base_language(locale), default_locale, base_language(default_locale)):
        if key in value:
            return value[key]
    return next(iter(value.values()), None)


def http_url_problem(url: str) -> Optional[str]:
    """Why ``url`` cannot be a next guide, or ``None`` when it can."""
    if any(c.isspace() or ord(c) < 0x20 for c in url):
        return f"url {url!r} contains whitespace"
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError as exc:
        return f"url {url!r} is not a valid address ({exc})"
    if parts.scheme.lower() not in ("http", "https") or not host:
        return f"url {url!r} must be an absolute http(s) address"
    return None


def scenario_slugs_in(directory: Path) -> set[str]:
    """Every slug a ``next`` entry written in ``directory`` may point to.

    Read from the file names, not by parsing: whether a link's target exists
    must not depend on whether an unrelated scenario parses.
    """
    return {path.stem for path in directory.rglob("*.md")}


def closest_slug(wanted: str, known: Iterable[str]) -> Optional[str]:
    """The existing slug ``wanted`` was most likely meant to be, if any is close."""
    candidates = sorted(known)
    bare = wanted.removesuffix(".md")
    if bare in candidates:
        return bare
    found = get_close_matches(bare, candidates, n=1, cutoff=0.5)
    return found[0] if found else None
