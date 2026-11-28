"""What ``steppy publish`` sends: a built tree, read, checked and listed.

The half of publishing that needs no server. It reads what is already built —
the output directory of one ``steppy build`` with ``target: 'static'``, or the
canonical tree ``steppy tours`` wrote for one build id — applies the rules of
the publishing contract (:mod:`steppy.contracts.publish`: paths, types, what is
left out) and returns a :class:`PublicationPlan`: every file with its digest,
the publication's own digest, and what was left out and why. The protocol that
sends a plan is :mod:`steppy.cloud.publish`.

**Nothing here builds.** A missing output directory is an error telling the
person to run ``steppy build`` (or ``steppy tours``) first, never a reason to run
it. Every problem is a :class:`PublicationError`, which the CLI turns into exit
code 2: an input error, found before any request.

Lazy-imported only, from the ``steppy publish`` command bodies: it reads the TS
build config and the tours tree, neither of which the default path needs.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import BinaryIO, Optional

from .contracts.publish import (
    GUIDE_EXTENSIONS,
    GUIDE_LEFT_OUT,
    GUIDE_REQUIRED_FILES,
    KIND_GUIDES,
    KIND_TOURS,
    RESERVED_SEGMENT,
    SITE_PATTERN,
    TOUR_EXTENSIONS,
    VIDEO_EXTENSIONS,
    CreatePublicationRequest,
    PublicationFile,
    PublicationSeo,
    PublicationSource,
    extension,
    is_site,
    normalize_path,
    path_problem,
    publication_digest,
)

#: Files an operating system drops into a folder someone opened. Never part of
#: a build; left out, with a note, rather than refused.
OS_FILES = frozenset({".DS_Store", "Thumbs.db", "desktop.ini"})

_CHUNK = 1 << 20


class PublicationError(ValueError):
    """A tree that cannot be published as it is. Found before any request: exit 2."""


@dataclass(frozen=True)
class PlannedFile:
    """One file of a publication, and where its bytes are."""

    path: str
    sha256: str
    size: int
    source: Optional[Path] = None
    data: Optional[bytes] = None

    def open(self) -> BinaryIO:
        if self.data is not None:
            return BytesIO(self.data)
        assert self.source is not None
        return self.source.open("rb")


@dataclass(frozen=True)
class LeftOut:
    """A file of the tree that is not sent, and why."""

    path: str
    reason: str


@dataclass
class PublicationPlan:
    """A publication, ready to send: what ``--dry-run`` lists."""

    kind: str
    #: The directory the files were read from.
    root: Path
    #: Sorted by path as UTF-8 bytes, like the digest's listing.
    files: list[PlannedFile]
    site: Optional[str] = None
    build_id: Optional[str] = None
    seo: Optional[PublicationSeo] = None
    left_out: list[LeftOut] = field(default_factory=list)

    @property
    def digest(self) -> str:
        return publication_digest((f.path, f.sha256) for f in self.files)

    @property
    def total_bytes(self) -> int:
        return sum(f.size for f in self.files)

    @property
    def distinct(self) -> int:
        """Distinct digests: what the server counts uploads against."""
        return len({f.sha256 for f in self.files})

    def request(self, *, channel: Optional[str], source: PublicationSource) -> CreatePublicationRequest:
        """The body of ``POST /v1/publications``."""
        return CreatePublicationRequest(
            kind=self.kind,
            site=self.site,
            build_id=self.build_id,
            digest=self.digest,
            channel=channel,
            files=[PublicationFile(path=f.path, sha256=f.sha256, size=f.size) for f in self.files],
            source=source,
            seo=self.seo,
        )


# ── Reading a tree ────────────────────────────────────────────────────────────


def _hash_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _walk(root: Path) -> list[tuple[str, Path]]:
    """Every regular file under *root*: ``(published path, file)``, NFC, ``/``-separated.

    A symbolic link is refused rather than followed: a build writes none, and
    following one could publish a file from anywhere on the machine.
    """
    found: list[tuple[str, Path]] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        here = Path(dirpath)
        for name in sorted(dirnames):
            if (here / name).is_symlink():
                rel = (here / name).relative_to(root).as_posix()
                raise PublicationError(f"{rel}/ is a symbolic link; publish a tree of plain files")
        dirnames.sort()
        for name in sorted(filenames):
            full = here / name
            rel = full.relative_to(root).as_posix()
            if full.is_symlink():
                raise PublicationError(f"{rel} is a symbolic link; publish a tree of plain files")
            if not full.is_file():
                raise PublicationError(f"{rel} is not a regular file")
            found.append((normalize_path(rel), full))
    return found


def _check_paths(paths: list[str], *, root: Path) -> None:
    seen: set[str] = set()
    for path in paths:
        problem = path_problem(path)
        if problem:
            raise PublicationError(f"{path!r} in {root} {problem}, so it cannot be published")
        if path in seen:
            # Two names on disk that are one name in NFC (a decomposed é beside
            # a composed one): the server would hold one of them.
            raise PublicationError(f"{path!r} appears twice in {root} once written in Unicode NFC")
        seen.add(path)


def _plan_files(entries: list[tuple[str, Path]]) -> list[PlannedFile]:
    files = []
    for path, source in entries:
        sha, size = _hash_file(source)
        files.append(PlannedFile(path=path, sha256=sha, size=size, source=source))
    files.sort(key=lambda f: f.path.encode("utf-8"))
    return files


def _listed(paths: list[str], limit: int = 5) -> str:
    shown = ", ".join(paths[:limit])
    return shown + (f" and {len(paths) - limit} more" if len(paths) > limit else "")


# ── Guides ────────────────────────────────────────────────────────────────────


def plan_guides(build_config, *, project_root: Path, config_file: Optional[Path] = None) -> PublicationPlan:
    """The guide site one ``steppy build`` wrote (G1), checked against G6 and G7.

    *build_config* is a :class:`~steppy.build_models.BuildConfig`. Its ``role``
    is the site; its ``outputDir`` must already hold the build.
    """
    where = f" ({config_file})" if config_file else ""
    target = getattr(build_config.target, "value", build_config.target)
    if target != "static":
        raise PublicationError(
            f"the build config{where} has target: '{target}'. The Angular target writes source code that is "
            "compiled into your app and served by it, so there is no site to publish. Publish a build made "
            "with target: 'static'"
        )
    site = build_config.role
    if not is_site(site):
        raise PublicationError(
            f"the build config's role {site!r} cannot name a site: it becomes the first segment of the site's "
            f"address, so it must match {SITE_PATTERN} (lowercase letters, digits, '_' and '-', at most 63)"
        )

    root = (Path(project_root) / build_config.output_dir).resolve()
    if not root.is_dir():
        raise PublicationError(
            f"there is no build at {root} (outputDir). `steppy publish` sends what is already built: "
            "run `steppy build` first"
        )

    left_out: list[LeftOut] = []
    kept: list[tuple[str, Path]] = []
    for path, source in _walk(root):
        name = path.rsplit("/", 1)[-1]
        if path in GUIDE_LEFT_OUT:
            left_out.append(LeftOut(path, "configures another host; Steppy sets the equivalent headers"))
        elif name in OS_FILES:
            left_out.append(LeftOut(path, "an operating system's file, not part of the build"))
        else:
            kept.append((path, source))

    videos = [p for p, _ in kept if extension(p) in VIDEO_EXTENSIONS]
    if videos:
        raise PublicationError(
            f"{root} holds video ({_listed(videos)}), which Steppy does not host yet: build without --video, "
            "then publish"
        )
    refused = [p for p, _ in kept if extension(p) not in GUIDE_EXTENSIONS]
    if refused:
        raise PublicationError(
            f"{root} holds files of a type Steppy does not serve: {_listed(refused)}. A guide publication "
            f"holds only {', '.join(sorted(GUIDE_EXTENSIONS))}"
        )
    paths = [p for p, _ in kept]
    _check_paths(paths, root=root)
    reserved = [p for p in paths if p.split("/", 1)[0] == RESERVED_SEGMENT]
    if reserved:
        raise PublicationError(
            f"{_listed(reserved)}: a first segment of '{RESERVED_SEGMENT}' is reserved for Steppy's own addresses"
        )
    missing = [name for name in GUIDE_REQUIRED_FILES if name not in paths]
    if missing:
        raise PublicationError(
            f"{root} is not a static guide site: it has no {' and no '.join(missing)} at its root. "
            "Run `steppy build` with target: 'static'"
        )

    seo = build_config.seo
    base_url = seo.base_url.rstrip("/") + "/" if seo.base_url else None
    return PublicationPlan(
        kind=KIND_GUIDES,
        root=root,
        files=_plan_files(kept),
        site=site,
        seo=PublicationSeo(mode=getattr(seo.mode, "value", seo.mode), base_url=base_url),
        left_out=left_out,
    )


# ── Tours ─────────────────────────────────────────────────────────────────────


def plan_tours(config, *, project_root: Path, build_id_override: Optional[str] = None) -> PublicationPlan:
    """The canonical tree of one build id (G2), checked as the overlay would.

    *config* is the project's :class:`~steppy.models.SteppyConfig`. The build id
    is resolved as ``steppy tours`` resolves it; *build_id_override* is its
    ``--build-id``.
    """
    from .buildid import BuildIdError, resolve_build_id
    from .naming import TOURS_MANIFEST_FILENAME
    from .tours.publish import TourPublishError, read_canonical_tree
    from .tours.settings import ToursSettings

    if config.tours is None or not config.tours.enabled:
        raise PublicationError(
            "in-app tours are disabled: there is no tours: block with enabled: true in config.yaml, "
            "so there is no tour tree to publish"
        )
    settings = ToursSettings.from_config(config, Path(project_root))
    try:
        build_id = resolve_build_id(settings.build_id_raw, settings.project_root, override=build_id_override)
    except BuildIdError as exc:
        raise PublicationError(str(exc)) from exc
    try:
        tree = read_canonical_tree(settings.tours_root, build_id)
    except TourPublishError as exc:
        raise PublicationError(str(exc)) from exc

    blobs = {**tree.files, TOURS_MANIFEST_FILENAME: tree.manifest_bytes}
    files = []
    for name, data in blobs.items():
        if extension(name) not in TOUR_EXTENSIONS:  # pragma: no cover - the compiler names .json only
            raise PublicationError(f"{name}: a tour publication holds only .json files")
        files.append(PlannedFile(path=name, sha256=hashlib.sha256(data).hexdigest(), size=len(data), data=data))
    files.sort(key=lambda f: f.path.encode("utf-8"))
    _check_paths([f.path for f in files], root=tree.directory)
    return PublicationPlan(
        kind=KIND_TOURS,
        root=tree.directory,
        files=files,
        build_id=build_id,
        left_out=[LeftOut(name, "not listed in the tours manifest") for name in tree.unlisted],
    )
