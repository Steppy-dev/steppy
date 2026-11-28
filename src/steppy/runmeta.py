"""Run identity and the per-run artifact layout.

A **leaf**: stdlib plus ``steppy.__version__`` only. Three modules need to agree
on what is written here and where — ``cli`` (single-worker runs),
``coordinator`` (parallel runs) and ``bundle`` (the reader) — and two of those
are lazy-imported from the third, so a shared home avoids an import cycle as
well as three copies of the same path strings.

Two things live here:

**Run identity.** :func:`new_run_id` is the project's single id generator.
Sortability is load-bearing rather than cosmetic: both
``coverage.merge.latest_run_id`` and ``steppy bundle create`` resolve "the
newest recorded run" by taking the lexicographically last directory name, so a
random id would make them pick arbitrarily. Historically the parallel
coordinator minted a bare ``uuid4().hex[:8]`` for exactly this variable, which
is why that resolution was only ever correct on the single-worker path.

**The sidecar.** ``steppy bundle create`` runs as a separate process, minutes
or a CI step after the run itself, and cannot otherwise know what the run was
asked to do. Re-deriving the spec from flags the user retypes is guaranteed to
drift, and drift here means a results bundle that misreports its own
dimensions. So every run records them (``--bundle`` only did before 0.9.1).
"""

from __future__ import annotations

import calendar
import json
import re
import shutil
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from . import __version__

#: Per-run directories under ``output/``, mirroring
#: ``output/coverage/raw/<run_id>/``. Keying on the run means a previous run's
#: files can never be mistaken for this one's, so nothing has to be reset
#: between runs — the failure mode that would otherwise ship yesterday's
#: results inside today's bundle.
EVENTS_SUBDIR = "events"
JUNIT_SUBDIR = "junit"

#: Where ``steppy report`` writes its static site by default. Lives here rather
#: than in ``report/`` because the *bundler* needs it too: without skipping this
#: directory, ``steppy bundle create`` would archive the whole rendered site —
#: every screenshot it copied included — and roughly double the bundle's payload.
#: (``classify`` maps ``output/reports``, plural, to a pytest-report kind; this
#: singular directory would otherwise fall through to ``other`` and ship.)
REPORT_SUBDIR = "report"

#: Leading dot so it can never collide with a scenario slug. Under ``output/``
#: because that is the only writable mount inside a worker container.
RUN_SIDECAR_NAME = ".steppy-run.json"

#: Schema version of the sidecar. Additive fields are always allowed and
#: readers default what is absent — the same forward-compat rule the screenshot
#: sidecars follow.
RUN_SIDECAR_VERSION = 1


def utc_stamp(at: Optional[float] = None) -> str:
    """``2026-11-28T10:00:00.123Z``: ISO 8601, UTC, to the millisecond.

    The run's start and end (``started_at``, ``finished_at``), whose difference is
    shown as the run's duration: a second's precision would read a quick run as
    taking no time. ``created_at`` keeps its own, older form.
    """
    at = time.time() if at is None else at
    whole = int(at)
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(whole)) + f".{int((at - whole) * 1000):03d}Z"


def new_run_id() -> str:
    """Sortable unique id for one run: ``20260806T101500Z-a1b2c3``."""
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-" + uuid.uuid4().hex[:6]


def run_started_at(run_id: str) -> Optional[float]:
    """When the run started, read off its id (epoch seconds); ``None`` for a foreign id."""
    if not _RUN_ID.match(run_id):
        return None
    try:
        return float(calendar.timegm(time.strptime(run_id[:16], "%Y%m%dT%H%M%SZ")))
    except ValueError:
        return None


def bundle_dirs(project_root: Path, run_id: str) -> tuple[Path, Path]:
    """``(events_dir, junit_dir)`` for one run."""
    output = Path(project_root) / "output"
    return output / EVENTS_SUBDIR / run_id, output / JUNIT_SUBDIR / run_id


#: How many runs' event and JUnit directories a run leaves behind. Every run
#: records now, so without a cap ``output/events/`` grows by one directory per
#: run forever; ten is enough to report or bundle a recent run after the fact.
KEEP_RECORDED_RUNS = 10

_RUN_ID = re.compile(r"^\d{8}T\d{6}Z-[0-9a-f]+$")


def prune_recorded_runs(project_root: Path, keep: int = KEEP_RECORDED_RUNS) -> list[Path]:
    """Delete all but the ``keep`` newest ``output/events/<id>`` and
    ``output/junit/<id>`` directories. Only directories named like a run id
    are touched; best-effort, never raises. Returns what was removed."""
    removed = []
    output = Path(project_root) / "output"
    for sub in (EVENTS_SUBDIR, JUNIT_SUBDIR):
        try:
            runs = sorted(d for d in (output / sub).iterdir() if d.is_dir() and _RUN_ID.match(d.name))
        except OSError:
            continue
        for old in runs[: max(len(runs) - keep, 0)]:
            shutil.rmtree(old, ignore_errors=True)
            removed.append(old)
    return removed


def sidecar_path(project_root: Path) -> Path:
    return Path(project_root) / "output" / RUN_SIDECAR_NAME


def write_run_sidecar(
    project_root: Path,
    *,
    run_id: str,
    spec: dict,
    executor: str = "local",
    slugs: Optional[list[str]] = None,
    metadata: Optional[dict] = None,
) -> Optional[Path]:
    """Write ``output/.steppy-run.json``. Best-effort — returns ``None`` and
    never raises, because failing a whole test run over a metadata file would
    be a poor trade. ``steppy bundle create`` says so loudly when it is absent.

    ``metadata`` is where the run came from — ``git``, ``ci``, ``environment``
    (:meth:`steppy.provenance.RunMetadata.sidecar_fields`) — resolved when the
    run started. Recorded for the same reason as ``spec``: it describes the
    run, and a bundle made later, or on another machine, would detect another
    checkout. Keys mirror ``manifest.run``, like the rest of this file.
    """
    now = time.time()
    payload: dict[str, Any] = {
        "steppy_run": RUN_SIDECAR_VERSION,
        "run_id": run_id,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
        # Written as the tests are about to start; ``finished_at`` is added when
        # they are done (:func:`record_run_finished`).
        "started_at": utc_stamp(now),
        "steppy_version": __version__,
        "executor": executor,
        "spec": spec,
    }
    if metadata:
        payload.update({k: v for k, v in metadata.items() if k not in payload})
    if slugs is not None:
        payload["slugs"] = list(slugs)
    try:
        path = sidecar_path(project_root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        return path
    except OSError:
        return None


def record_run_finished(project_root: Path, run_id: str, at: Optional[float] = None) -> Optional[Path]:
    """Add ``finished_at`` to this run's sidecar, once its tests are done.

    Only the run's own record: a sidecar another run wrote meanwhile is left
    alone. Best-effort and never raises, like :func:`write_run_sidecar`; a run
    without it (one killed, or recorded before 0.10.1) simply has no end time.
    """
    payload = read_run_sidecar(project_root)
    if payload is None or payload.get("run_id") != run_id:
        return None
    payload["finished_at"] = utc_stamp(at)
    try:
        path = sidecar_path(project_root)
        path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        return path
    except OSError:
        return None


def read_run_sidecar(project_root: Path) -> Optional[dict]:
    """Load ``output/.steppy-run.json``. ``None`` when absent or unreadable."""
    try:
        raw = json.loads(sidecar_path(project_root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return raw if isinstance(raw, dict) else None
