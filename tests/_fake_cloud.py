"""A fake Steppy Cloud speaking the upload protocol of :mod:`steppy.contracts.upload`,
and the publishing protocol of :mod:`steppy.contracts.publish`.

Wired in through ``httpx.MockTransport``, which is a real transport: the
client's own header merging, ``Content-Length``, retries and the two-client
split (an upload URL's PUT must carry no ``Authorization``) are all exercised.
Stubbing ``CloudClient`` instead would verify only that the stub was called.

It keeps a blob store per instance, so "only the missing files are uploaded" is
a property of the fake's *storage* rather than of a canned answer, and it parses
every request with the published contract models, the way a server mirroring
them would.
"""

from __future__ import annotations

import hashlib
import json
from typing import Callable, Optional

import httpx

from steppy.cloud import CloudClient, Endpoint
from steppy.contracts.publish import (
    GUIDE_EXTENSIONS,
    GUIDE_REQUIRED_FILES,
    KIND_GUIDES,
    KIND_TOURS,
    TOUR_EXTENSIONS,
    CreatePublicationRequest,
    extension,
    is_channel_name,
    is_site,
    path_problem,
    publication_digest,
)
from steppy.contracts.report import parse_report
from steppy.contracts.upload import CreateRunRequest

API = "https://cloud.test/api/v1"
BLOBS = "https://blobs.test"
GOOD_KEY = "stp_good"
#: The project's base address on the content origin, ``H``.
CONTENT = "https://shop.content.test/"


def no_sleep(_seconds: float) -> None:
    """Retries back off with a sleep; the tests do not wait for it."""


class FakeCloud:
    def __init__(
        self,
        *,
        wants: Optional[Callable[[dict], bool]] = None,
        expire_puts: int = 0,
        key_status: int = 200,
        unreachable: bool = False,
        fail_with: Optional[int] = None,
        put_headers: Optional[dict[str, str]] = None,
        hosting: Optional[dict] = None,
        publish_error: Optional[tuple[int, str, str]] = None,
        publish_warnings: Optional[list[str]] = None,
        lose_blobs_once: bool = False,
    ) -> None:
        #: Which manifest files the server keeps; every file by default.
        self.wants = wants or (lambda _file: True)
        self.blobs: dict[str, bytes] = {}
        self.runs: dict[str, dict] = {}
        self.by_key: dict[str, str] = {}
        self.calls: list[str] = []
        self.puts: list[str] = []
        self.creates: list[httpx.Request] = []
        self.finalized: dict[str, int] = {}
        self._expire_puts = expire_puts
        self._key_status = key_status
        self._unreachable = unreachable
        self._fail_with = fail_with
        self._put_headers = put_headers or {}
        # Publications.
        #: What ``GET /v1/key`` says under ``hosting``; None before a first publish.
        self.hosting = hosting
        self.publications: dict[str, dict] = {}
        #: (kind, site or build id, digest) → publication id: the identity of G3.
        self.publication_ids: dict[tuple[str, str, str], str] = {}
        #: (kind, channel, site or build id) → publication id.
        self.channels: dict[tuple[str, str, str], str] = {}
        self.publication_creates: list[httpx.Request] = []
        self.publications_finalized: dict[str, int] = {}
        self._publish_error = publish_error
        self._publish_warnings = publish_warnings or []
        self._lose_blobs_once = lose_blobs_once

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def client(self, key: str = GOOD_KEY, *, retries: int = 2) -> CloudClient:
        return CloudClient(Endpoint(api=API, key=key), transport=self.transport, retries=retries, sleep=no_sleep)

    def connect(self, endpoint: Endpoint, *, timeout: float = 60.0) -> CloudClient:
        """A drop-in for ``steppy.cloud.connect``, for the CLI tests."""
        return CloudClient(endpoint, timeout=timeout, transport=self.transport, sleep=no_sleep)

    # --- routes -------------------------------------------------------------

    def _handle(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if self._unreachable:
            raise httpx.ConnectError("connection refused", request=request)
        if url.startswith(BLOBS):
            return self._put(request)

        path = request.url.path
        self.calls.append(f"{request.method} {path}")
        if self._fail_with is not None:
            return httpx.Response(self._fail_with, json={"detail": f"the fake answers {self._fail_with}"})
        if request.headers.get("Authorization") != f"Bearer {GOOD_KEY}":
            return httpx.Response(401, json={"detail": "invalid API key"})

        if request.method == "GET" and path == "/api/v1/key":
            if self._key_status != 200:
                return httpx.Response(self._key_status, json={"detail": "key revoked"})
            return httpx.Response(
                200,
                json={
                    "project": {"id": "P1", "name": "Shop", "url": "https://cloud.test/p/shop"},
                    "hosting": self.hosting,
                },
            )
        if request.method == "POST" and path == "/api/v1/runs":
            return self._create(request)
        if request.method == "POST" and path.startswith("/api/v1/runs/") and path.endswith("/finalize"):
            return self._finalize(path.split("/")[4])
        if request.method == "POST" and path == "/api/v1/publications":
            return self._create_publication(request)
        if request.method == "POST" and path.startswith("/api/v1/publications/") and path.endswith("/finalize"):
            return self._finalize_publication(path.split("/")[4])
        return httpx.Response(404, json={"detail": f"no route {request.method} {path}"})

    def _missing(self, manifest: dict) -> list[str]:
        wanted = {f["sha256"] for f in manifest["files"] if self.wants(f)}
        return sorted(wanted - set(self.blobs))

    def _create(self, request: httpx.Request) -> httpx.Response:
        self.creates.append(request)
        body = CreateRunRequest.model_validate(json.loads(request.content))
        manifest = body.manifest.model_dump(mode="json")
        key = request.headers.get("Idempotency-Key")
        status = 200
        if key and key in self.by_key:
            run_id = self.by_key[key]
        else:
            run_id = f"R{len(self.runs) + 1}"
            self.runs[run_id] = {"number": len(self.runs) + 1, "manifest": manifest}
            if key:
                self.by_key[key] = run_id
            status = 201
        run = self.runs[run_id]
        uploads = [{"sha256": s, "url": f"{BLOBS}/{s}", "headers": self._put_headers} for s in self._missing(manifest)]
        return httpx.Response(
            status,
            json={
                "run_id": run_id,
                "number": run["number"],
                "url": f"https://cloud.test/r/{run_id}",
                "uploads": uploads,
            },
        )

    def _finalize(self, run_id: str) -> httpx.Response:
        run = self.runs.get(run_id)
        if run is None:
            return httpx.Response(404, json={"detail": "no such run"})
        absent = self._missing(run["manifest"])
        if absent:
            return httpx.Response(409, json={"detail": f"{len(absent)} file(s) were never uploaded"})
        report = next(f for f in run["manifest"]["files"] if f["path"] == "report.json")
        model = parse_report(json.loads(self.blobs[report["sha256"]]))
        self.finalized[run_id] = self.finalized.get(run_id, 0) + 1
        return httpx.Response(
            200,
            json={
                "run_id": run_id,
                "number": run["number"],
                "url": f"https://cloud.test/r/{run_id}",
                "status": model.totals.verdict,
            },
        )

    # --- publications --------------------------------------------------------

    @staticmethod
    def _refuse(status: int, code: str, detail: str) -> httpx.Response:
        return httpx.Response(status, json={"detail": detail, "code": code})

    def _publication_urls(self, body: CreatePublicationRequest, publication_id: str) -> tuple[str, Optional[str]]:
        """The version's address, and the channel's (G13, G16)."""
        if body.kind == KIND_TOURS:
            version = f"{CONTENT}-/tours/v/{publication_id}/tours.manifest.json"
            channel = f"{CONTENT}-/tours/{body.channel}/{body.build_id}/tours.manifest.json" if body.channel else None
            return version, channel
        version = f"{CONTENT}-/v/{publication_id}/"
        if body.channel is None:
            return version, None
        if body.channel == "prod":
            return version, f"{CONTENT}{body.site}/"
        return version, f"{CONTENT}-/c/{body.channel}/{body.site}/"

    def _create_publication(self, request: httpx.Request) -> httpx.Response:
        self.publication_creates.append(request)
        body = CreatePublicationRequest.model_validate(json.loads(request.content))
        if self._publish_error is not None:
            return self._refuse(*self._publish_error)
        if request.headers.get("Idempotency-Key") != body.digest:
            return self._refuse(422, "digest", "the Idempotency-Key must be the publication's digest")
        if publication_digest((f.path, f.sha256) for f in body.files) != body.digest:
            return self._refuse(422, "digest", "the digest does not match the list of files")
        if body.kind == KIND_GUIDES:
            if not is_site(body.site) or body.build_id is not None or body.seo is None:
                return self._refuse(422, "site", "a guide publication needs a site and seo, and no build_id")
            allowed = GUIDE_EXTENSIONS
        elif body.kind == KIND_TOURS:
            if body.build_id is None or body.site is not None or body.seo is not None:
                return self._refuse(422, "build_id", "a tour publication needs a build_id, and no site or seo")
            allowed = TOUR_EXTENSIONS
        else:
            return self._refuse(422, "kind", f"unknown kind {body.kind!r}")
        if body.channel is not None and not is_channel_name(body.channel):
            return self._refuse(422, "channel", f"{body.channel!r} is not a channel name")
        for entry in body.files:
            if path_problem(entry.path):
                return self._refuse(422, "path", f"{entry.path!r} {path_problem(entry.path)}")
            if extension(entry.path) not in allowed:
                return self._refuse(422, "file_type", f"{entry.path}: this type is not served")

        identity = (body.kind, body.site or body.build_id or "", body.digest)
        status = 200
        publication_id = self.publication_ids.get(identity)
        if publication_id is None:
            publication_id = f"pub{len(self.publications) + 1}"
            self.publication_ids[identity] = publication_id
            self.publications[publication_id] = {"status": "uploading"}
            status = 201
        publication = self.publications[publication_id]
        # The latest request wins for what finalize does: a channel asked for in
        # a second publish of the same tree still moves (G3).
        publication["request"] = body
        missing = sorted({f.sha256 for f in body.files} - set(self.blobs))
        version, _channel = self._publication_urls(body, publication_id)
        return httpx.Response(
            status,
            json={
                "publication_id": publication_id,
                "status": publication["status"],
                "url": version,
                "uploads": [{"sha256": s, "url": f"{BLOBS}/{s}", "headers": self._put_headers} for s in missing],
            },
        )

    def _finalize_publication(self, publication_id: str) -> httpx.Response:
        publication = self.publications.get(publication_id)
        if publication is None:
            return httpx.Response(404, json={"detail": "no such publication"})
        body: CreatePublicationRequest = publication["request"]
        if self._lose_blobs_once:
            # A store that lost what was sent (a sweep between create and
            # finalize): the contract's 409, which the client answers by
            # creating again.
            self._lose_blobs_once = False
            self.blobs.clear()
        absent = {f.sha256 for f in body.files} - set(self.blobs)
        if absent:
            return self._refuse(409, "files_missing", f"{len(absent)} file(s) were never uploaded")
        if body.kind == KIND_GUIDES and not set(GUIDE_REQUIRED_FILES) <= {f.path for f in body.files}:
            return self._refuse(422, "not_a_site", "a guide publication needs index.html and manifest.json")
        publication["status"] = "ready"
        version, channel_url = self._publication_urls(body, publication_id)
        if body.channel is not None:
            self.channels[(body.kind, body.channel, body.site or body.build_id or "")] = publication_id
        self.publications_finalized[publication_id] = self.publications_finalized.get(publication_id, 0) + 1
        return httpx.Response(
            200,
            json={
                "publication_id": publication_id,
                "status": "ready",
                "url": version,
                "channel": {"name": body.channel, "url": channel_url} if body.channel else None,
                "warnings": list(self._publish_warnings),
            },
        )

    def _put(self, request: httpx.Request) -> httpx.Response:
        sha = request.url.path.lstrip("/")
        # An upload URL carries its authorisation in the query string. A store
        # that also receives an Authorization header rejects the pair, so this
        # is the assertion that keeps the two-client split honest.
        assert "Authorization" not in request.headers, "an upload URL's PUT must not carry the API key"
        for name, value in self._put_headers.items():
            assert request.headers.get(name) == value, f"the PUT lost the {name} header it was signed with"
        if self._expire_puts:
            self._expire_puts -= 1
            return httpx.Response(403, text="<Error><Code>AccessDenied</Code>Request has expired</Error>")
        data = request.read()
        assert request.headers["Content-Length"] == str(len(data))
        assert hashlib.sha256(data).hexdigest() == sha, "uploaded bytes do not match the digest asked for"
        self.puts.append(sha)
        self.blobs[sha] = data
        return httpx.Response(200)
