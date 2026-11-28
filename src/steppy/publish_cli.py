"""``steppy publish guides`` / ``steppy publish tours`` — send what is built to Steppy Cloud.

The CLI half of the publishing contract (spec G41). Both commands publish what
is **already built** — the output directory of ``steppy build``, the canonical
tree of ``steppy tours`` — and neither builds. Nothing is published unless one
of them runs: ``steppy build`` and ``steppy tours`` never publish, whatever the
environment holds (D6).

Exit codes:

- **0** published, and the channel moved if one was asked for;
- **1** the publish failed: an unreachable server after retries, a refused key,
  a 402, 409 or 422. The message says why;
- **2** a usage or input error found before any request: no build output, an
  Angular target, a tree for another build id, a video file, a bad flag, no key
  or address.

Leaf CLI module, registered by ``cli.py`` like ``bundle_cli``: ``typer``,
``rich`` and ``_cli_common`` at module scope, and every ``steppy.cloud``,
``steppy.publication`` and ``steppy.build`` import inside a function, so
``import steppy.cli`` reaches none of them. Guard:
``tests/test_no_cloud_import_on_default_path.py``.
"""

from __future__ import annotations

import json as _json
from pathlib import Path
from typing import Callable, Optional

import typer
from rich.console import Console
from rich.markup import escape

from ._cli_common import BRANCH_HELP, COMMIT_HELP, ENVIRONMENT_HELP, _cli_errors, console

publish_app = typer.Typer(
    help="Publish built guides and in-app tour files to Steppy Cloud. Neither command builds.",
    no_args_is_help=True,
)


def register_publish(app: typer.Typer) -> None:
    """Attach the ``publish`` command group to the root Typer app."""
    app.add_typer(publish_app, name="publish")


_CHANNEL_HELP = (
    "The channel to point at this version once it is ready (prod is the production channel). "
    "Any value works, a branch name included: it is lowercased and every other character than a "
    "letter, a digit, '.', '_' or '-' becomes '-'. Without it, the publish makes a version only."
)
_URL_HELP = (
    "The Steppy Cloud instance's address (the client appends /api/v1). "
    "Else $STEPPY_URL, else $STEPPY_CLOUD_URL (an API base: only /v1 is appended), else cloud.url."
)
_KEY_HELP = (
    "The project's API key. Else $STEPPY_API_KEY, else $STEPPY_CLOUD_TOKEN. There is no config key for it on purpose."
)
_DRY_RUN_HELP = "List what would be sent and send nothing (no request at all)."
_JSON_HELP = "Print finalize's answer as JSON (with --dry-run: the create request). Everything else goes to stderr."


class _Out:
    """Where the human-readable lines go: stdout, or stderr under ``--json``."""

    def __init__(self, as_json: bool) -> None:
        self.console = Console(stderr=True) if as_json else console

    def print(self, text: str = "") -> None:
        self.console.print(text)

    def error(self, message: str) -> None:
        self.console.print(f"[red]ERROR[/red] {escape(message)}")

    def warn(self, message: str) -> None:
        self.console.print(f"[yellow]WARNING[/yellow] {escape(message)}")

    def dim(self, message: str) -> None:
        self.console.print(f"[dim]{escape(message)}[/dim]")


def _human(size: int) -> str:
    from .bundle_cli import _human as human

    return human(int(size))


# ── Commands ──────────────────────────────────────────────────────────────────


@publish_app.command("guides")
def guides(
    config_file: Path = typer.Option(
        Path("steppy.guide.config.ts"), "--config", "-c", help="The build config whose outputDir to publish."
    ),
    channel: Optional[str] = typer.Option(None, "--channel", help=_CHANNEL_HELP),
    url: Optional[str] = typer.Option(None, "--url", help=_URL_HELP),
    api_key: Optional[str] = typer.Option(None, "--api-key", "--token", help=_KEY_HELP),
    branch: Optional[str] = typer.Option(None, "--branch", help=BRANCH_HELP),
    commit: Optional[str] = typer.Option(None, "--commit", help=COMMIT_HELP),
    environment: Optional[str] = typer.Option(None, "--environment", help=ENVIRONMENT_HELP),
    dry_run: bool = typer.Option(False, "--dry-run", help=_DRY_RUN_HELP),
    as_json: bool = typer.Option(False, "--json", help=_JSON_HELP),
) -> None:
    """Publish the guide site `steppy build` wrote, one version of one role's site.

    Reads the build config as `steppy build` does: the static target only, its
    role is the site, its outputDir must already hold the build. _headers and
    .nojekyll are left out (Steppy sets those headers itself), and a build made
    with --video is refused: video is not hosted yet.

    Before sending, compares the build's seo.baseUrl with the address Steppy
    serves the site at, and warns when they differ. Run it again after an
    interruption: the publication is identified by its files, so it gets the same
    one back and sends only what is still missing.
    """
    with _cli_errors():
        out = _Out(as_json)

        def planner():
            from .build import BuildError, load_build_config
            from .publication import PublicationError, plan_guides

            try:
                build_config = load_build_config(config_file)
            except BuildError as e:
                raise PublicationError(str(e)) from e
            return plan_guides(build_config, project_root=Path.cwd(), config_file=config_file)

        _publish(
            out,
            planner,
            channel=channel,
            url=url,
            api_key=api_key,
            branch=branch,
            commit=commit,
            environment=environment,
            dry_run=dry_run,
            as_json=as_json,
        )


@publish_app.command("tours")
def tours(
    build_id: Optional[str] = typer.Option(
        None,
        "--build-id",
        help="The build id whose tours to publish, overriding tours.build_id (the grammar of `steppy tours --build-id`).",
    ),
    channel: Optional[str] = typer.Option(None, "--channel", help=_CHANNEL_HELP),
    url: Optional[str] = typer.Option(None, "--url", help=_URL_HELP),
    api_key: Optional[str] = typer.Option(None, "--api-key", "--token", help=_KEY_HELP),
    branch: Optional[str] = typer.Option(None, "--branch", help=BRANCH_HELP),
    commit: Optional[str] = typer.Option(None, "--commit", help=COMMIT_HELP),
    environment: Optional[str] = typer.Option(None, "--environment", help=ENVIRONMENT_HELP),
    dry_run: bool = typer.Option(False, "--dry-run", help=_DRY_RUN_HELP),
    as_json: bool = typer.Option(False, "--json", help=_JSON_HELP),
) -> None:
    """Publish the in-app tour files `steppy tours` wrote for one build id.

    Reads <output.tours_dir>/<build-id>/ for the build id `steppy tours`
    resolves (--build-id overrides it) and checks it first as the overlay would:
    every file the manifest lists, with its hash. An app on that build reads the
    channel's manifest at its next page load, with no redeploy.
    """
    with _cli_errors():
        out = _Out(as_json)

        def planner():
            from .config import ConfigError, load_config
            from .publication import PublicationError, plan_tours

            try:
                config = load_config(Path.cwd() / "config.yaml")
            except ConfigError as e:
                raise PublicationError(f"configuration error: {e}") from e
            return plan_tours(config, project_root=Path.cwd(), build_id_override=build_id)

        _publish(
            out,
            planner,
            channel=channel,
            url=url,
            api_key=api_key,
            branch=branch,
            commit=commit,
            environment=environment,
            dry_run=dry_run,
            as_json=as_json,
        )


# ── The shared flow ───────────────────────────────────────────────────────────


def _publish(
    out: _Out,
    planner: Callable,
    *,
    channel: Optional[str],
    url: Optional[str],
    api_key: Optional[str],
    branch: Optional[str],
    commit: Optional[str],
    environment: Optional[str],
    dry_run: bool,
    as_json: bool,
) -> None:
    """Check the flags, plan, then (unless ``--dry-run``) create, PUT and finalize."""
    from . import provenance
    from .config import ConfigError, read_environment
    from .contracts.publish import normalize_channel
    from .publication import PublicationError

    project_root = Path.cwd()

    # Everything that can be refused without reading a tree, first.
    try:
        provenance.check_flags(branch=branch, commit=commit, environment=environment)
        provenance.check_environment_variable()
        config_environment = read_environment(project_root / "config.yaml")
    except (provenance.MetadataError, ConfigError) as e:
        out.error(str(e))
        raise typer.Exit(2)
    channel_name = None
    if channel is not None:
        try:
            channel_name = normalize_channel(channel)
        except ValueError as e:
            out.error(f"--channel: {e}")
            raise typer.Exit(2)

    try:
        plan = planner()
    except PublicationError as e:
        out.error(str(e))
        raise typer.Exit(2)

    metadata = provenance.resolve(
        project_root, branch=branch, commit=commit, environment=environment, config_environment=config_environment
    )
    run_id = _last_run_id(project_root)
    request = plan.request(channel=channel_name, source=_source(metadata, run_id))
    _print_plan(out, plan, channel=channel, channel_name=channel_name, metadata=metadata, run_id=run_id)

    if dry_run:
        if as_json:
            typer.echo(_json.dumps(request.model_dump(mode="json"), indent=2))
        else:
            _print_listing(out, plan)
            out.dim(f"Dry run — nothing sent. Digest {plan.digest}")
        raise typer.Exit(0)

    from .cloud import CloudAuthError, CloudConfigError, CloudError, connect, resolve_endpoint
    from .upload_cli import config_cloud_url

    try:
        endpoint = resolve_endpoint(url, api_key, config_url=lambda: config_cloud_url(project_root))
    except CloudConfigError as e:
        out.error(str(e))
        raise typer.Exit(2)

    try:
        with connect(endpoint) as client:
            if plan.kind == "guides":
                _check_hosting(out, client, plan)
            outcome = _with_progress(out, client, plan, request)
    except CloudAuthError as e:
        out.error(
            f"{endpoint.display} refused the API key from {endpoint.key_source} (HTTP {e.status}: {e.detail}). "
            "Nothing was published. Check the key, or create a new one on the project's page"
        )
        raise typer.Exit(1)
    except CloudError as e:
        out.error(_failure(e))
        raise typer.Exit(1)

    if as_json:
        typer.echo(_json.dumps(outcome.as_dict(), indent=2))
        raise typer.Exit(0)
    _print_outcome(out, outcome)


def _last_run_id(project_root: Path) -> Optional[str]:
    """The last recorded run's id (``output/.steppy-run.json``), which the server links when it holds that run."""
    from .runmeta import read_run_sidecar

    sidecar = read_run_sidecar(project_root) or {}
    run_id = sidecar.get("run_id")
    return run_id if isinstance(run_id, str) and run_id.strip() else None


def _source(metadata, run_id: Optional[str]):
    """``source``: the metadata ``steppy run`` would record, shaped like ``manifest.run``'s."""
    from dataclasses import asdict

    from . import __version__
    from .contracts.bundle import BundleCi, BundleGit
    from .contracts.publish import PublicationSource

    return PublicationSource(
        run_id=run_id,
        git=BundleGit(**asdict(metadata.git)),
        ci=BundleCi(**asdict(metadata.ci)) if metadata.ci is not None else None,
        environment=metadata.environment,
        steppy_version=__version__,
    )


def _check_hosting(out: _Out, client, plan) -> None:
    """``GET /v1/key``: whose key it is, and whether ``seo.baseUrl`` names the site's production address.

    A refused key and an unreachable server stop the publish here; any other
    failure only skips the check, and the create that follows says what is wrong.
    """
    from .cloud import CloudAuthError, CloudError, CloudUnreachable, check_key

    try:
        key = check_key(client)
    except (CloudAuthError, CloudUnreachable):
        raise
    except CloudError as e:
        out.warn(f"could not read the project's hosting addresses ({e}); seo.baseUrl is not checked")
        return

    project = key.project
    out.print(f"[bold]Publishing[/bold] to {escape(project.name or project.id)}")
    hosting = key.hosting
    if hosting is None or not hosting.base:
        out.dim("The project has no hosting yet: this publish creates it, private. seo.baseUrl is checked from then on")
        return
    expected = f"{hosting.base.rstrip('/')}/{plan.site}/"
    seo = plan.seo
    if seo is not None and seo.base_url and seo.base_url != expected:
        consequence = (
            "so its canonical links, hreflang and sitemap.xml point elsewhere"
            if seo.mode == "public"
            else "which a public build would point its canonical links at"
        )
        out.warn(
            f"seo.baseUrl is {seo.base_url}, but Steppy serves this site's production channel at {expected}, "
            f"{consequence}. Set seo.baseUrl to {expected} and build again"
        )


def _with_progress(out: _Out, client, plan, request):
    """Drive :func:`~steppy.cloud.publish` behind a byte-oriented progress bar."""
    from rich.progress import BarColumn, Progress, TextColumn, TimeElapsedColumn

    from .cloud import publish

    with Progress(
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TextColumn("{task.fields[sent]}"),
        TimeElapsedColumn(),
        console=out.console,
        transient=True,
    ) as progress:
        bar = progress.add_task("publishing", total=plan.total_bytes or 1, sent="")
        sent = 0

        def advance(blob) -> None:
            nonlocal sent
            sent += blob.size
            progress.update(bar, completed=sent, sent=_human(sent))

        return publish(client, plan, request, on_progress=advance)


def _failure(e) -> str:
    """The failure, said for a person: what the server answered and what to do about it."""
    status = getattr(e, "status", None)
    code = f" {e.code}" if getattr(e, "code", None) else ""
    detail = getattr(e, "detail", None) or str(e)
    sentence = detail.rstrip().rstrip(".")
    if status == 402:
        return (
            f"the server refused the publish (HTTP 402{code}): {sentence}. Nothing was stored, and what is "
            "already published keeps being served"
        )
    if status == 409:
        return (
            f"the server could not finalize the publication (HTTP 409{code}): {sentence}. Run the command "
            "again: it sends only what the server still lacks"
        )
    if status == 422:
        return f"the server refused the publication (HTTP 422{code}): {detail}"
    return f"publish failed: {e}"


# ── Output ────────────────────────────────────────────────────────────────────


def _print_plan(out: _Out, plan, *, channel: Optional[str], channel_name: Optional[str], metadata, run_id) -> None:
    from ._cli_common import print_run_metadata

    what = f"site {plan.site}" if plan.kind == "guides" else f"tours of build {plan.build_id}"
    out.print(
        f"[bold]Publish {plan.kind}[/bold] · {escape(what)} · {len(plan.files)} file(s), "
        f"{_human(plan.total_bytes)} [dim]· digest {plan.digest[:12]}[/dim]"
    )
    out.dim(f"from {plan.root}")
    if plan.left_out:
        reasons: dict[str, list[str]] = {}
        for item in plan.left_out:
            reasons.setdefault(item.reason, []).append(item.path)
        for reason, paths in reasons.items():
            shown = ", ".join(paths[:5]) + (f" and {len(paths) - 5} more" if len(paths) > 5 else "")
            out.dim(f"Left out: {shown} ({reason})")
    if plan.seo is not None:
        if plan.seo.mode == "public":
            out.dim(f"SEO public, baseUrl {plan.seo.base_url}")
        else:
            out.dim(f"SEO {plan.seo.mode}: every page says noindex, whatever the project's access level")
    if channel_name is None:
        out.dim("No --channel: this publish makes a version only, and no channel moves")
    elif channel_name != channel:
        out.print(f"[bold]Channel[/bold] {escape(channel_name)} [dim](from --channel {escape(repr(channel))})[/dim]")
    else:
        out.print(f"[bold]Channel[/bold] {escape(channel_name)}")
    print_run_metadata(metadata, out=out.console)
    if run_id:
        out.dim(f"run {run_id} (the last recorded run)")


def _print_listing(out: _Out, plan) -> None:
    width = max((len(f.path) for f in plan.files), default=0)
    for entry in plan.files:
        out.dim(f"  {entry.path:<{width}}  {_human(entry.size):>9}  {entry.sha256[:12]}")


def _print_outcome(out: _Out, outcome) -> None:
    if outcome.uploaded:
        out.print(
            f"[bold]Uploaded[/bold] {outcome.uploaded} file(s), {_human(outcome.uploaded_bytes)} "
            f"[dim](the server needed {outcome.requested} of {outcome.total_blobs} distinct file(s), "
            f"{outcome.total_files} in the publication)[/dim]"
        )
    else:
        out.print(f"[bold]Uploaded[/bold] nothing: the server already held all {outcome.total_blobs} distinct file(s)")
    for warning in outcome.warnings:
        out.warn(warning)
    if outcome.url:
        out.print(f"[bold]Version[/bold] {escape(outcome.url)}")
    if outcome.channel is not None:
        where = f" {escape(outcome.channel.url)}" if outcome.channel.url else ""
        out.print(f"[bold]Channel[/bold] {escape(outcome.channel.name)}{where}")
