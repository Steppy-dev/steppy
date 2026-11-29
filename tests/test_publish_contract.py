"""The publishing contract (:mod:`steppy.contracts.publish`): the digest, channel
names, path rules, and the committed schema.

``contracts/publish.schema.json`` is what Steppy Cloud mirrors until a core
release carries the models, so it cannot drift from the models the client sends
and reads. The digest has a fixed vector computed outside Python
(``printf … | sha256sum``): a server in another language must reach the same
hex from the same listing.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from steppy.contracts.publish import (
    API_VERSION,
    CHANNEL_MAX,
    PRODUCTION_CHANNEL,
    CreatePublicationRequest,
    CreatePublicationResponse,
    FinalizePublicationResponse,
    extension,
    generate_publish_schema,
    is_channel_name,
    is_site,
    normalize_channel,
    path_problem,
    publication_digest,
    schema_json,
)
from steppy.contracts.upload import KeyResponse

_SCHEMA_PATH = Path(__file__).resolve().parents[1] / "contracts" / "publish.schema.json"

_REGEN_HINT = (
    "contracts/publish.schema.json is out of sync with steppy.contracts.publish. Regenerate it:\n"
    '  python -c "from steppy.contracts.publish import schema_json; '
    "open('contracts/publish.schema.json','w',encoding='utf-8',newline='\\n').write(schema_json())\""
)

# ── The digest (G3) ───────────────────────────────────────────────────────────

#: Computed with: printf 'Zeta.html\t<d…>\nassets/guides.css\t<a…>\nindex.html\t<b…>\n
#: manifest.json\t<c…>\n\xc3\xa9/page.html\t<e…>\n' | sha256sum — each <x…> 64 times x.
_VECTOR = [
    ("index.html", "b" * 64),
    ("manifest.json", "c" * 64),
    ("assets/guides.css", "a" * 64),
    ("Zeta.html", "d" * 64),
    ("é/page.html", "e" * 64),
]
_VECTOR_DIGEST = "9a765d02825de66218e0fa318999feb64cdd3c5b05daa10c8654467c8d23667d"


def test_the_digest_matches_the_fixed_vector():
    assert publication_digest(_VECTOR) == _VECTOR_DIGEST


def test_the_digest_sorts_by_utf8_bytes_whatever_the_order_given():
    """Uppercase before lowercase, and a non-ASCII first byte after both."""
    assert publication_digest(reversed(_VECTOR)) == _VECTOR_DIGEST
    lines = "".join(f"{p}\t{s}\n" for p, s in sorted(_VECTOR, key=lambda item: item[0].encode("utf-8")))
    assert lines.startswith("Zeta.html\t") and lines.splitlines()[-1].startswith("é/page.html\t")
    assert hashlib.sha256(lines.encode("utf-8")).hexdigest() == _VECTOR_DIGEST


def test_the_digest_of_nothing_is_the_hash_of_nothing():
    assert publication_digest([]) == hashlib.sha256(b"").hexdigest()


def test_a_path_listed_twice_has_no_digest():
    with pytest.raises(ValueError, match="twice"):
        publication_digest([("index.html", "a" * 64), ("index.html", "b" * 64)])


def test_one_byte_more_is_another_publication():
    changed = [("index.html", "b" * 63 + "f"), *_VECTOR[1:]]
    assert publication_digest(changed) != _VECTOR_DIGEST


# ── Channel names (G10) ───────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "given, expected",
    [
        ("prod", "prod"),
        ("staging", "staging"),
        ("Feature/Login", "feature-login"),
        ("release/1.2", "release-1.2"),
        ("123/merge", "123-merge"),
        ("renovate/@types/node", "renovate--types-node"),
        ("--edge--", "edge"),
        ("_x.", "x"),
        ("v1_beta", "v1_beta"),
        ("A" * 80, "a" * CHANNEL_MAX),
        ("a" * 62 + "-b", "a" * 62),
    ],
)
def test_a_channel_value_is_normalized_to_a_valid_name(given: str, expected: str):
    assert normalize_channel(given) == expected
    assert is_channel_name(expected)


@pytest.mark.parametrize("given", ["", "---", "///", "é"])
def test_a_value_with_no_letter_or_digit_makes_no_channel(given: str):
    with pytest.raises(ValueError, match="no letter or digit"):
        normalize_channel(given)


def test_channel_and_site_patterns():
    assert is_channel_name(PRODUCTION_CHANNEL) and is_channel_name("a") and is_channel_name("a.b_c-d")
    assert not is_channel_name("-a") and not is_channel_name("a-") and not is_channel_name("A")
    assert not is_channel_name("a" * 64)
    assert is_site("editor") and is_site("field-agent") and is_site("r_2")
    assert not is_site("Editor") and not is_site("-x") and not is_site("a" * 64) and not is_site("")


# ── Paths (G6) and types (G7) ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    "path, problem",
    [
        ("index.html", None),
        ("assets/editor/step-01.png", None),
        ("é/page.html", None),
        ("", "empty"),
        ("/index.html", "absolute"),
        ("a//b.html", "empty"),
        ("a/./b.html", "'.'"),
        ("a/../b.html", "'..'"),
        ("a\\b.html", "backslash"),
        ("a\tb.html", "control character"),
        ("e\u0301.html", "NFC"),
        ("a" * 509 + ".png", "512 bytes"),
    ],
)
def test_path_rules(path: str, problem):
    found = path_problem(path)
    if problem is None:
        assert found is None
    else:
        assert found and problem in found


@pytest.mark.parametrize(
    "path, ext",
    [("a.html", ".html"), ("x/y.PNG", ".png"), ("a.tar.gz", ".gz"), (".nojekyll", ""), ("_headers", ""), ("x/y", "")],
)
def test_extension(path: str, ext: str):
    assert extension(path) == ext


# ── The committed schema ──────────────────────────────────────────────────────


def test_committed_schema_matches_the_models():
    assert _SCHEMA_PATH.is_file(), f"missing {_SCHEMA_PATH}"
    assert _SCHEMA_PATH.read_text(encoding="utf-8") == schema_json(), _REGEN_HINT


def test_schema_names_every_call_and_its_models():
    schema = generate_publish_schema()
    assert schema["x-steppy-api-version"] == API_VERSION == "v1"
    endpoints = schema["x-steppy-endpoints"]
    assert endpoints["GET /v1/key"]["response"] == "#/$defs/KeyResponse"
    assert endpoints["POST /v1/publications"]["request"] == "#/$defs/CreatePublicationRequest"
    assert endpoints["POST /v1/publications"]["response"] == "#/$defs/CreatePublicationResponse"
    assert endpoints["POST /v1/publications"]["headers"] == ["Idempotency-Key"]
    finalize = endpoints["POST /v1/publications/{publication_id}/finalize"]
    assert finalize["response"] == "#/$defs/FinalizePublicationResponse"
    assert schema["x-steppy-error"] == "#/$defs/ErrorBody"
    for ref in [v for shape in endpoints.values() for v in shape.values() if str(v).startswith("#/$defs/")]:
        assert ref.split("/")[-1] in schema["$defs"]
    rules = schema["x-steppy-publication"]
    assert rules["kinds"] == ["guides", "tours"] and rules["production_channel"] == "prod"
    assert ".mp4" in rules["video_extensions"] and ".mp4" not in rules["guide_extensions"]
    assert "file_type" in schema["x-steppy-error-codes"]["422"]


def test_the_source_reuses_the_bundle_manifests_git_and_ci():
    """`source.git` and `source.ci` have the shapes of `manifest.run.git` and `.ci`:
    one description of a commit, not two that can drift."""
    source = generate_publish_schema()["$defs"]["PublicationSource"]["properties"]
    assert {"$ref": "#/$defs/BundleGit"} in source["git"]["anyOf"]
    assert {"$ref": "#/$defs/BundleCi"} in source["ci"]["anyOf"]


def test_the_create_answer_reuses_the_runs_upload_target():
    uploads = generate_publish_schema()["$defs"]["CreatePublicationResponse"]["properties"]["uploads"]
    assert uploads["items"] == {"$ref": "#/$defs/UploadTarget"}


def test_the_spec_example_round_trips():
    """The spec's wire example, field for field."""
    example = {
        "kind": "guides",
        "site": "editor",
        "build_id": None,
        "digest": "0" * 64,
        "channel": "prod",
        "files": [{"path": "index.html", "sha256": "1" * 64, "size": 5120}],
        "source": {
            "run_id": None,
            "git": {
                "sha": "abc1",
                "tested_sha": None,
                "branch": "main",
                "pr": None,
                "base_branch": None,
                "dirty": False,
            },
            "ci": {
                "provider": "github-actions",
                "url": "https://github.com/acme/app/actions/runs/1",
                "repo": "acme/app",
            },
            "environment": "staging",
            "steppy_version": "0.11.0",
        },
        "seo": {"mode": "public", "base_url": "https://acme.content.test/editor/"},
    }
    assert CreatePublicationRequest.model_validate(example).model_dump(mode="json") == example


def test_unknown_fields_survive_and_absent_ones_default():
    created = CreatePublicationResponse.model_validate({"publication_id": "p1", "future": 1})
    assert created.model_dump()["future"] == 1 and created.uploads == [] and created.status is None
    finalized = FinalizePublicationResponse.model_validate({})
    assert finalized.channel is None and finalized.warnings == []

    key = KeyResponse.model_validate({"project": {"id": "P1"}})
    assert key.hosting is None
    hosted = KeyResponse.model_validate({"project": {"id": "P1"}, "hosting": {"base": "https://x.test/", "new": 1}})
    assert hosted.hosting.production_channel == "prod" and hosted.hosting.level is None
    assert hosted.hosting.model_dump()["new"] == 1
