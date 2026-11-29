"""Publish a built guide site or a build's tour files: the protocol of :mod:`steppy.contracts.publish`.

Three calls with the project's API key, the run upload's three steps::

    ① POST /v1/publications                  the files' list and the digest
                                             → one upload URL per digest the workspace lacks
    ② PUT  <upload url>                      the bytes, straight to storage, no Authorization
    ③ POST /v1/publications/{id}/finalize    → the version's and the channel's addresses

The ``Idempotency-Key`` of ① is the publication's digest, so publishing the same
tree again returns the same publication with what is still missing: an
interrupted publish resumes by running it again, an upload URL that expired
mid-batch is replaced by asking once more, and a re-publish of an unchanged site
sends nothing at all.

What to send is :mod:`steppy.publication`'s :class:`~steppy.publication.PublicationPlan`;
this module only speaks the protocol. The PUTs, their retries and their
progress counting are the run upload's own (:mod:`steppy.cloud.upload`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Iterator, Optional

from ..contracts.publish import (
    CreatePublicationRequest,
    CreatePublicationResponse,
    FinalizePublicationResponse,
    PublicationChannel,
)
from ..contracts.upload import IDEMPOTENCY_HEADER
from .client import CloudClient, CloudError
from .upload import _EXPIRED, Blob, Opener, _put_all, _Sent

if TYPE_CHECKING:  # pragma: no cover
    from ..publication import PublicationPlan


class PlanSource:
    """A :class:`~steppy.publication.PublicationPlan`'s bytes, by digest.

    Every file is on disk or already in memory, so openers are independent and
    the PUTs run concurrently. Two paths sharing a digest are one upload.
    """

    max_concurrency = 0

    def __init__(self, plan: "PublicationPlan") -> None:
        self.plan = plan
        self._by_sha: dict[str, tuple[int, Opener]] = {}
        for entry in plan.files:
            self._by_sha.setdefault(entry.sha256, (entry.size, entry.open))

    def blobs(self, wanted: frozenset[str]) -> Iterator[Blob]:
        for sha in sorted(wanted):
            found = self._by_sha.get(sha)
            if found is None:
                raise CloudError(f"the server asked for digest {sha[:12]}…, which is not in this publication")
            size, opener = found
            yield Blob(sha256=sha, size=size, open=opener)


@dataclass
class PublishOutcome:
    """What happened, in the shape the CLI prints."""

    publication_id: str
    #: Finalize's whole answer: what ``--json`` prints.
    finalized: FinalizePublicationResponse
    status: Optional[str] = None
    #: The version's address.
    url: Optional[str] = None
    channel: Optional[PublicationChannel] = None
    warnings: list[str] = field(default_factory=list)
    total_files: int = 0
    total_blobs: int = 0
    #: Digests the server asked for, over every create of this publish.
    requested: int = 0
    uploaded: int = 0
    uploaded_bytes: int = 0
    payload_bytes: int = 0

    def as_dict(self) -> dict[str, Any]:
        return self.finalized.model_dump(mode="json")


def _create(client: CloudClient, request: CreatePublicationRequest) -> CreatePublicationResponse:
    """``POST /v1/publications``, keyed by the digest."""
    body = request.model_dump(mode="json", exclude_none=False)
    try:
        payload = client.post("/publications", json=body, headers={IDEMPOTENCY_HEADER: request.digest})
    except CloudError as e:
        if e.status == 413:
            # The client's own 413 message names `bundle upload`'s trimming
            # flags, which mean nothing here.
            raise CloudError(
                f"POST /publications → HTTP 413: the list of {len(request.files)} file(s) is too large for the "
                f"server ({e.detail})",
                status=e.status,
                detail=e.detail,
                code=e.code,
            ) from e
        raise
    try:
        return CreatePublicationResponse.model_validate(payload)
    except ValueError as e:
        raise CloudError(f"POST /publications: the answer is not a publication ({e})") from e


def _send_missing(
    client: CloudClient,
    source: PlanSource,
    request: CreatePublicationRequest,
    created: CreatePublicationResponse,
    *,
    known: set[str],
    requested: set[str],
    concurrency: int,
    sent: _Sent,
    on_progress: Optional[Callable[[Blob], None]],
) -> CreatePublicationResponse:
    """PUT what *created* asks for, creating once more if an upload URL expired."""
    publication_id = created.publication_id
    for attempt in (0, 1):
        targets = created.uploads
        unknown = {t.sha256 for t in targets} - known
        if unknown:
            raise CloudError(
                f"the server asked for {len(unknown)} digest(s) this publication does not hold "
                f"({sorted(unknown)[0][:12]}…)"
            )
        requested.update(t.sha256 for t in targets)
        if not targets:
            return created
        try:
            _put_all(client, source, targets, concurrency=concurrency, sent=sent, on_progress=on_progress)
            return created
        except CloudError as e:
            # Same rule as the run upload: one re-create, no more. A second
            # expiry means the URL lifetime is shorter than one file takes.
            if e.status not in _EXPIRED or attempt == 1:
                raise
            created = _create(client, request)
            if created.publication_id != publication_id:
                raise CloudError(
                    f"creating the publication again returned another one ({created.publication_id}, not "
                    f"{publication_id}): the server ignored the Idempotency-Key"
                ) from e
    return created  # pragma: no cover - the loop always returns or raises


def publish(
    client: CloudClient,
    plan: "PublicationPlan",
    request: CreatePublicationRequest,
    *,
    concurrency: int = 4,
    on_progress: Optional[Callable[[Blob], None]] = None,
) -> PublishOutcome:
    """Create the publication, send what the workspace lacks, finalize it.

    *request* is ``plan.request(...)``. A finalize answered ``409 files_missing``
    (a file the server lost between create and finalize) gets one more create
    and PUT, then one more finalize, as the contract says to.
    """
    source = PlanSource(plan)
    known = {f.sha256 for f in plan.files}
    requested: set[str] = set()
    sent = _Sent()

    created = _create(client, request)
    publication_id = created.publication_id
    for attempt in (0, 1):
        created = _send_missing(
            client,
            source,
            request,
            created,
            known=known,
            requested=requested,
            concurrency=concurrency,
            sent=sent,
            on_progress=on_progress,
        )
        try:
            payload = client.post(f"/publications/{publication_id}/finalize")
            break
        except CloudError as e:
            if e.status != 409 or attempt == 1:
                raise
            created = _create(client, request)
            if created.publication_id != publication_id:
                raise CloudError(
                    f"creating the publication again returned another one ({created.publication_id}, not "
                    f"{publication_id}): the server ignored the Idempotency-Key"
                ) from e

    try:
        finalized = FinalizePublicationResponse.model_validate(payload or {})
    except ValueError as e:
        raise CloudError(f"POST /publications/{publication_id}/finalize: the answer is not a publication ({e})") from e
    if finalized.publication_id is None:
        finalized = finalized.model_copy(update={"publication_id": publication_id})

    return PublishOutcome(
        publication_id=publication_id,
        finalized=finalized,
        status=finalized.status,
        url=finalized.url or created.url,
        channel=finalized.channel,
        warnings=list(finalized.warnings),
        total_files=len(plan.files),
        total_blobs=len(known),
        requested=len(requested),
        uploaded=sent.count,
        uploaded_bytes=sent.nbytes,
        payload_bytes=plan.total_bytes,
    )
