"""The publishing protocol: the ``/v1/publications`` calls of ``steppy publish``.

What ``steppy publish guides`` and ``steppy publish tours`` send and read. The
server lives elsewhere (Steppy Cloud, or a self-hosted instance of it) and
mirrors these models until a core release carries them; this module is the
reference both sides build against (spec "Hosting guides and tour files", G1 to
G41)::

    GET  /v1/key                                   → KeyResponse                 its ``hosting`` addresses
    POST /v1/publications                          CreatePublicationRequest      Idempotency-Key: the digest
                                                   → CreatePublicationResponse   one upload URL per missing digest
    PUT  <upload url>                              the file's bytes, no Authorization header → 200 or 204
    POST /v1/publications/{publication_id}/finalize → FinalizePublicationResponse the version's and channel's addresses

The same three steps as a run (:mod:`steppy.contracts.upload`), with the same
API key, the same :class:`~steppy.contracts.upload.UploadTarget` and the same
:class:`~steppy.contracts.upload.ErrorBody`. Files are the workspace's blobs,
shared with its runs, so a guide built from a run already uploaded sends none of
its screenshots again.

**A publication is identified by its digest** (G3): :func:`publication_digest`,
the SHA-256 of its sorted listing. The client computes it and sends it as the
``Idempotency-Key``; the server recomputes it. Publishing the same tree again
for the same project, kind and site (or build id) returns the same publication
with whatever is still missing, so an interrupted publish resumes by running it
again.

**Two kinds.** ``guides``: one role's static site, the output directory of one
``steppy build`` (``site`` is the build config's ``role``). ``tours``: the
canonical tree ``steppy tours`` writes for one build id.

Same compatibility charter as the other contracts: every model is
``extra="allow"``, absent keys default, fields are only ever added. The rules
below (patterns, extensions, path rules) are constants rather than model
constraints on purpose, so a server mirroring the models answers with its own
error codes (``422 site``, ``422 file_type``…) instead of a validation error.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Any, Iterable, Optional

from pydantic import BaseModel, ConfigDict, Field

from .bundle import BundleCi, BundleGit
from .upload import API_VERSION, IDEMPOTENCY_HEADER, ErrorBody, KeyResponse, UploadTarget

#: ``kind`` of a guide publication and of a tour publication.
KIND_GUIDES = "guides"
KIND_TOURS = "tours"
KINDS = (KIND_GUIDES, KIND_TOURS)

#: The production channel's default name (a project setting, G10).
PRODUCTION_CHANNEL = "prod"

#: A site is a build config's ``role``; it is the first segment of the site's
#: address, ``H<role>/``.
SITE_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,62}$"
#: A channel name (G10): 1 to 63 characters, lowercase letters, digits, ``.``,
#: ``_`` and ``-``, starting and ending with a letter or a digit.
CHANNEL_PATTERN = r"^[a-z0-9](?:[a-z0-9._-]{0,61}[a-z0-9])?$"
CHANNEL_MAX = 63
_CHANNEL_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789._-")

#: G6: a path is at most this many bytes once encoded in UTF-8.
MAX_PATH_BYTES = 512
#: G6/G13: the first segment reserved for Steppy's own addresses (``H-/…``).
RESERVED_SEGMENT = "-"
#: G6: what a guide publication must hold at its root.
GUIDE_REQUIRED_FILES = ("index.html", "manifest.json")

#: G1: files of a static build that configure *other* hosts. Left out by the
#: client; Steppy sets the equivalent headers itself (G18).
GUIDE_LEFT_OUT = ("_headers", ".nojekyll")

#: G7: the only types accepted, by extension (compared in lowercase).
GUIDE_EXTENSIONS = frozenset(
    {
        ".html",
        ".css",
        ".js",
        ".mjs",
        ".json",
        ".map",
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".gif",
        ".svg",
        ".ico",
        ".woff2",
        ".woff",
        ".pdf",
        ".txt",
        ".xml",
    }
)
TOUR_EXTENSIONS = frozenset({".json"})
#: G7/G43: video is not hosted in this version; a build made with ``--video``
#: cannot be published as is.
VIDEO_EXTENSIONS = frozenset({".mp4", ".webm"})

#: The ``code`` of an error answer (G41's errors). Plain strings: an unknown
#: code is data.
ERROR_CODES = {
    402: ("storage_limit", "read_only"),
    409: ("files_missing",),
    422: (
        "path",
        "file_type",
        "too_many_files",
        "file_too_large",
        "publication_too_large",
        "digest",
        "not_a_site",
        "site",
        "build_id",
        "tours",
        "channel",
    ),
}


class _Wire(BaseModel):
    """Base for every wire model: unknown fields are kept, never rejected."""

    model_config = ConfigDict(extra="allow")


class PublicationFile(_Wire):
    """One file of a publication."""

    #: Relative, ``/``-separated, UTF-8 NFC, at most 512 bytes (G6).
    path: str
    #: Lowercase hex SHA-256 of the file's bytes.
    sha256: str
    size: int


class PublicationSource(_Wire):
    """Where the publication came from (G4). Every field may be null."""

    #: The last recorded run's id (``output/.steppy-run.json``), which the server
    #: links when the project holds that run.
    run_id: Optional[str] = None
    #: Shaped like the bundle manifest's ``run.git``.
    git: Optional[BundleGit] = None
    #: Shaped like the bundle manifest's ``run.ci``; null outside a detected CI.
    ci: Optional[BundleCi] = None
    environment: Optional[str] = None
    steppy_version: Optional[str] = None


class PublicationSeo(_Wire):
    """A guide build's SEO settings (``seo`` in ``steppy.guide.config.ts``)."""

    #: ``public`` or ``private``.
    mode: str
    #: ``seo.baseUrl``, ending with ``/``; null when the build sets none.
    base_url: Optional[str] = None


class CreatePublicationRequest(_Wire):
    """``POST /v1/publications``: one version of a site or of a build's tours.

    ``guides`` carries ``site`` and ``seo`` with ``build_id`` null; ``tours``
    carries ``build_id`` with ``site`` and ``seo`` null. ``channel`` null makes a
    version only; a non-null value is already a valid name (:func:`normalize_channel`).
    """

    kind: str
    site: Optional[str] = None
    build_id: Optional[str] = None
    #: :func:`publication_digest` of ``files``.
    digest: str
    channel: Optional[str] = None
    files: list[PublicationFile] = Field(default_factory=list)
    source: PublicationSource = Field(default_factory=PublicationSource)
    seo: Optional[PublicationSeo] = None


class CreatePublicationResponse(_Wire):
    """The publication, created or found again by its digest."""

    #: Opaque and URL-safe.
    publication_id: str
    #: ``uploading``, or ``ready`` when the same request arrives after a finalize.
    status: Optional[str] = None
    #: The version's address.
    url: Optional[str] = None
    #: One entry per **distinct digest** the workspace does not hold yet; an
    #: empty list means there is nothing to send.
    uploads: list[UploadTarget] = Field(default_factory=list)


class PublicationChannel(_Wire):
    """The channel a finalize moved."""

    name: str
    #: For guides, the channel's address of the site (``H<role>/`` for the
    #: production channel); for tours, the channel's manifest for the build id.
    url: Optional[str] = None


class FinalizePublicationResponse(_Wire):
    """``POST /v1/publications/{publication_id}/finalize``: the tree checked, the version ready.

    Idempotent: a second finalize moves nothing back.
    """

    publication_id: Optional[str] = None
    status: Optional[str] = None
    #: The version's address: ``H-/v/<id>/`` for guides, the version's manifest
    #: (``H-/tours/v/<id>/tours.manifest.json``) for tours.
    url: Optional[str] = None
    #: Null when the publish named no channel.
    channel: Optional[PublicationChannel] = None
    #: Sentences for the person publishing (G26).
    warnings: list[str] = Field(default_factory=list)


# ── Rules shared by both sides ────────────────────────────────────────────────


def publication_digest(entries: Iterable[tuple[str, str]]) -> str:
    """G3: the lowercase hex SHA-256 of the ``<path>\\t<sha256>\\n`` lines,
    sorted by path as UTF-8 bytes.

    *entries* are ``(path, sha256)`` pairs; a path given twice raises
    :class:`ValueError`, since a listing with a duplicate has no digest.
    """
    pairs = sorted(((path, sha) for path, sha in entries), key=lambda item: item[0].encode("utf-8"))
    digest = hashlib.sha256()
    previous: Optional[str] = None
    for path, sha in pairs:
        if path == previous:
            raise ValueError(f"the path {path!r} is listed twice")
        previous = path
        digest.update(f"{path}\t{sha}\n".encode("utf-8"))
    return digest.hexdigest()


def is_site(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(SITE_PATTERN, value) is not None


def is_channel_name(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(CHANNEL_PATTERN, value) is not None


def normalize_channel(value: str) -> str:
    """G10: any ``--channel`` value as a valid name, so a branch name works.

    Lowercase, every other character than a letter, a digit, ``.``, ``_`` or
    ``-`` becomes ``-``, then whatever is not a letter or a digit is trimmed from
    both ends and the name is cut at 63 characters. ``feature/Login`` becomes
    ``feature-login``. Raises :class:`ValueError` when nothing is left.
    """
    text = "".join(char if char in _CHANNEL_CHARS else "-" for char in value.lower())
    text = text.strip("-._")[:CHANNEL_MAX].rstrip("-._")
    if not text:
        raise ValueError(f"{value!r} has no letter or digit, so it makes no channel name")
    return text


def normalize_path(path: str) -> str:
    """A published path in UTF-8 NFC (G6), which is what the digest is computed over."""
    return unicodedata.normalize("NFC", path)


def path_problem(path: str) -> Optional[str]:
    """Why *path* cannot be published (G6), or None.

    Uniqueness and the guide-only rules (``index.html``, ``manifest.json``, the
    reserved first segment) are checked by the caller, which sees every path.
    """
    if not path:
        return "is empty"
    if path != normalize_path(path):
        return "is not in Unicode NFC"
    if len(path.encode("utf-8")) > MAX_PATH_BYTES:
        return f"is longer than {MAX_PATH_BYTES} bytes"
    if "\\" in path:
        return "contains a backslash"
    for char in path:
        if unicodedata.category(char) == "Cc":
            return f"contains a control character (U+{ord(char):04X})"
    if path.startswith("/"):
        return "is absolute"
    if any(segment in ("", ".", "..") for segment in path.split("/")):
        return "has an empty, '.' or '..' segment"
    return None


def extension(path: str) -> str:
    """The extension the type allowlist reads: ``.png``, in lowercase; ``''`` for none."""
    name = path.rsplit("/", 1)[-1]
    stem, dot, ext = name.rpartition(".")
    return f".{ext.lower()}" if dot and stem else ""


# ── Published JSON Schema ─────────────────────────────────────────────────────

SCHEMA_TITLE = "Steppy publishing protocol"

_ENDPOINTS: dict[str, dict[str, Any]] = {
    "GET /v1/key": {"response": "KeyResponse"},
    "POST /v1/publications": {
        "request": "CreatePublicationRequest",
        "response": "CreatePublicationResponse",
        "headers": [IDEMPOTENCY_HEADER],
    },
    "PUT <upload url>": {"request": "the file's bytes", "response": "200 or 204"},
    "POST /v1/publications/{publication_id}/finalize": {"response": "FinalizePublicationResponse"},
}

_MODELS = (
    KeyResponse,
    CreatePublicationRequest,
    CreatePublicationResponse,
    FinalizePublicationResponse,
    ErrorBody,
)


def generate_publish_schema() -> dict:
    """JSON Schema for every model of the protocol, plus the rules as ``x-steppy-*`` keys.

    Same arrangement as the upload schema: generated from the models,
    committed, and byte-compared by a drift guard.
    """
    from pydantic.json_schema import models_json_schema

    _, schema = models_json_schema([(model, "validation") for model in _MODELS], title=SCHEMA_TITLE)
    schema["x-steppy-api-version"] = API_VERSION
    schema["x-steppy-endpoints"] = {
        call: {
            key: (f"#/$defs/{value}" if key in ("request", "response") and value in schema["$defs"] else value)
            for key, value in shape.items()
        }
        for call, shape in _ENDPOINTS.items()
    }
    schema["x-steppy-error"] = "#/$defs/ErrorBody"
    schema["x-steppy-error-codes"] = {str(status): list(codes) for status, codes in ERROR_CODES.items()}
    schema["x-steppy-publication"] = {
        "kinds": list(KINDS),
        "digest": "lowercase hex SHA-256 of the '<path>\\t<sha256>\\n' lines, sorted by path as UTF-8 bytes",
        "site_pattern": SITE_PATTERN,
        "channel_pattern": CHANNEL_PATTERN,
        "production_channel": PRODUCTION_CHANNEL,
        "max_path_bytes": MAX_PATH_BYTES,
        "reserved_segment": RESERVED_SEGMENT,
        "guide_required_files": list(GUIDE_REQUIRED_FILES),
        "guide_left_out": list(GUIDE_LEFT_OUT),
        "guide_extensions": sorted(GUIDE_EXTENSIONS),
        "tour_extensions": sorted(TOUR_EXTENSIONS),
        "video_extensions": sorted(VIDEO_EXTENSIONS),
    }
    return schema


def schema_json() -> str:
    """The canonical serialized form written to disk and compared in tests."""
    import json

    return json.dumps(generate_publish_schema(), indent=2, sort_keys=True) + "\n"
