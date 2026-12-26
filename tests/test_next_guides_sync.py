"""Drift guards for "Up next": the label's two copies, and the build option's three.

The static pages, the Markdown guides and the video end card read
``next_guides.NEXT_UP_LABELS``; the player and the tour overlay read ``nextUp`` in
``packages/player/src/ui/strings.ts``. One site shows both, so they must agree.
"""

import re
from pathlib import Path

import pytest

from steppy.build_models import NextGuidesConfig
from steppy.next_guides import MAX_NEXT, NEXT_UP_LABELS

PACKAGES = Path(__file__).resolve().parents[1] / "packages"
TS_FILES = (PACKAGES / "steppy" / "index.ts", PACKAGES / "steppy" / "index.d.ts")


def test_the_labels_are_the_players():
    text = (PACKAGES / "player" / "src" / "ui" / "strings.ts").read_text(encoding="utf-8")
    table = dict(
        re.findall(r"^\s*(\w+): \{[^}\n]*nextUp: '([^']+)'", text.replace("{current}", "").replace("{total}", ""), re.M)
    )
    assert table == NEXT_UP_LABELS


def test_the_player_accepts_what_the_build_writes():
    text = (PACKAGES / "player" / "src" / "tour" / "contract.ts").read_text(encoding="utf-8")
    assert f"MAX_NEXT = {MAX_NEXT};" in text


@pytest.mark.parametrize("path", TS_FILES, ids=lambda p: p.name)
def test_the_ts_types_match_the_model(path):
    text = path.read_text(encoding="utf-8")
    body = re.search(r"export interface NextGuidesConfig \{(.*?)\n\}", text, re.DOTALL).group(1)
    body = re.sub(r"/\*.*?\*/", "", body, flags=re.DOTALL)
    keys = set(re.findall(r"^\s*(\w+)\??:", body, re.MULTILINE))
    assert keys == {f.alias or name for name, f in NextGuidesConfig.model_fields.items()}
    assert re.search(r"^\s*nextGuides\?: NextGuidesConfig;", text, re.MULTILINE)
