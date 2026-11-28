# Publishing guides and tours to Steppy Cloud

Steppy Cloud can host what Steppy builds: the guide site of `steppy build`
(`target: 'static'`) and the in-app tour files of `steppy tours`. Steppy keeps
every version, points named **channels** at them, and serves them from a content
address of their own, never the app's. An app that reads its tours from a
channel gets a fixed tour at its next page load, with no redeploy.

Everything else in Steppy works with no cloud at all. **Nothing is published
unless `steppy publish` runs**: `steppy build` and `steppy tours` never publish,
whatever the environment holds, and an API key in the environment is never
enough on its own.

```bash
export STEPPY_API_KEY=stp_…                      # the project's key, from its page in Steppy Cloud
export STEPPY_URL=https://steppy.example.com     # the instance's address

steppy build                                     # target: 'static'
steppy publish guides --channel prod             # publish the site, point prod at it

steppy tours
steppy publish tours --channel prod              # publish the tour files, point prod at them
```

Neither command builds. Each one sends what is already on disk, and says to run
`steppy build` or `steppy tours` first when there is nothing there.

## `steppy publish guides`

```
steppy publish guides [--config steppy.guide.config.ts] [--channel NAME]
                      [--branch B] [--commit SHA] [--environment E] [--dry-run] [--json]
                      [--url URL] [--api-key KEY]
```

It reads the build config as `steppy build` does and publishes its `outputDir`:
one version of one role's site. The config's `role` is the site, and it is the
first segment of the site's address, so it must be lowercase letters, digits,
`_` and `-` (at most 63 characters).

| What is in `outputDir` | What happens |
|---|---|
| Pages, `assets/`, screenshots, `guide.json`, `manifest.json`, `robots.txt`, `sitemap.xml`, PDFs, the `tours/` tree of the `guide` target | Sent as they are, byte for byte. Steppy rewrites nothing and injects nothing. |
| `_headers`, `.nojekyll` | Left out: they configure other hosts, and Steppy sets the equivalent headers itself. |
| `.DS_Store`, `Thumbs.db`, `desktop.ini` | Left out, with a note. |
| A video (`.mp4`, `.webm`) | Refused: video is not hosted yet. Build without `--video`. |
| Any other type than `.html .css .js .mjs .json .map .png .jpg .jpeg .webp .gif .svg .ico .woff2 .woff .pdf .txt .xml` | Refused, naming the files. |
| No `index.html` or no `manifest.json` at the root | Refused: it is not a static guide site. |
| A symbolic link | Refused: a build writes none. |

**The Angular target cannot be published.** It writes source code that is
compiled into the app and served by it, so there is no site to host;
`steppy publish guides` says so.

**`seo.baseUrl` is checked before anything is sent.** The command asks the
server where it serves the site's production channel (`<base><role>/`) and warns
when the build's `seo.baseUrl` names another address: in `seo.mode: 'public'`
the canonical links, `hreflang` and `sitemap.xml` would point elsewhere. Before
the project's first publish there is no address yet, so the check starts with
the second one. A build in the default `seo.mode: 'private'` says `noindex` on
every page, and stays out of search engines whatever the project's access level.

## `steppy publish tours`

```
steppy publish tours [--build-id ID] [--channel NAME]
                     [--branch B] [--commit SHA] [--environment E] [--dry-run] [--json]
                     [--url URL] [--api-key KEY]
```

It publishes the canonical tree `steppy tours` wrote for one build id,
`<output.tours_dir>/<build-id>/`: `tours.manifest.json` and the tour files it
lists. The build id is resolved as `steppy tours` resolves it (`tours.build_id`
in `config.yaml`); `--build-id` overrides it, with the same grammar.

The tree is checked first, as the overlay checks it: a Steppy tours manifest for
that build id, and every file it lists present, with its SRI hash and its fields
matching the manifest. A tree that was edited, or compiled for another build id,
is refused, and nothing is sent. A file the manifest does not list is left out.

**Point the app at a channel.** Set the overlay's `manifest` to the channel's
manifest for its build:

```html
<steppy-tour-host
  manifest="https://<project>.<content domain>/-/tours/prod/{buildId}/tours.manifest.json"
  build-id="…">
</steppy-tour-host>
```

The overlay fills `{buildId}` with the app's own build id, and that address never
redirects. Two conditions from the overlay apply ([docs/tours.md](tours.md),
"Remote mode and fallback"):

- **Remote only.** An app that also bundles a manifest of the same build keeps
  the bundled tour list and hashes, so a changed file fails its SRI check and the
  bundled copy is used, by design. Set `manifest` and `build-id` and bundle no
  manifest of that build.
- **The same build id.** The tours must be compiled for the build the app runs.
  With `build_id: git-sha`, a fix committed beside the app gets a new id, so
  compile and publish it for the deployed one:
  `steppy tours --build-id <deployed id>`, then
  `steppy publish tours --build-id <deployed id> --channel prod`.

Tour files are readable by anyone by default (they hold text and test-ids, no
screenshot), with CORS for the app origins declared on the project's page.

## Channels

A channel is a named pointer to one version: per site for guides, per build id
for tours.

- **`--channel NAME`** points the channel at the new version once it is ready,
  creating the channel if needed. **Without it, the publish only makes a
  version**, at its own address, and no channel moves.
- **Any value works, a branch name included.** It is lowercased, every character
  other than a letter, a digit, `.`, `_` or `-` becomes `-`, the ends are trimmed
  to a letter or a digit, and it is cut at 63 characters. The command prints the
  result: `--channel feature/Login` publishes to `feature-login`.
- **`prod` is the production channel** (a project setting). The project's access
  level applies to it alone; every other channel and every version stays private.
- **Promoting and rolling back** happen on the project's Guides page. An API key
  publishes and moves the channel it names, nothing else.

The command prints the version's address and, with `--channel`, the channel's:

| | Guides | Tours |
|---|---|---|
| Version | `<base>-/v/<id>/` | `<base>-/tours/v/<id>/tours.manifest.json` |
| Production channel | `<base><role>/` | `<base>-/tours/prod/<build id>/tours.manifest.json` |
| Another channel | `<base>-/c/<channel>/<role>/` | `<base>-/tours/<channel>/<build id>/tours.manifest.json` |

## Access levels

A project's hosting is created at its first publish, **private**, named from the
project. Its level is a setting on the project's Guides page:

- **Private** (the default): readers need a session, opened by the app's sign-in
  handoff or by a Steppy user who can view the project.
- **Unlisted**: anyone with the secret link; never indexed.
- **Public**: anyone, and indexable as far as the build allows.

## Re-publishing and resuming

A publication is identified by its files: the digest of its sorted list of paths
and hashes. Publishing the same tree again returns the same version and sends
nothing, which makes a CI job that publishes on every push cheap. An interrupted
publish resumes by running it again: it gets the same version back, with what is
still missing. Files are stored once per workspace and shared with uploaded
runs, so a site built from a run that was uploaded sends none of its screenshots
again.

An upload address that expired mid-publish is replaced by creating once more;
429, 5xx and network errors are retried twice, with a 10-second connect timeout.

## Where a publication came from

Each version records the commit, branch, CI job and environment, detected as for
`steppy run` (GitHub Actions, GitLab CI, else the local repository), and the last
recorded run (`output/.steppy-run.json`), which Steppy links when the project
holds it. `--branch`, `--commit` and `--environment` override what is detected,
as on `steppy run`.

## Address and key

As for `steppy bundle upload`:

| Setting | Resolution order |
|---|---|
| Address | `--url` → `$STEPPY_URL` → `$STEPPY_CLOUD_URL` (an API base: only `/v1` is appended) → `cloud.url` in `config.yaml` |
| API key | `--api-key` → `$STEPPY_API_KEY` → `$STEPPY_CLOUD_TOKEN` — never `config.yaml`, which is committed |

## Output and exit codes

- `--dry-run` lists every file that would be sent, with its size and hash, and
  sends nothing (no request at all, so it needs no key).
- `--json` prints finalize's answer on stdout (with `--dry-run`, the create
  request); every other line goes to stderr.

| Exit code | Meaning |
|---|---|
| 0 | Published, and the channel moved if one was asked for. |
| 1 | The publish failed: an unreachable server after retries, a refused key, or a refusal from the server (402: a plan's storage limit or a read-only project; 409; 422: what to change). The message gives the server's reason. Nothing is stored on a 402, and what is already published keeps being served. |
| 2 | A usage or input error, found before any request: no build output, an Angular target, a video, a tree for another build id, a bad flag, no key or address. |

## In CI

The scaffolded workflows (`steppy init --ci`, `--ci-gitlab`) carry these steps,
commented out:

```yaml
# GitHub Actions (env on the job: STEPPY_API_KEY from secrets, STEPPY_URL from vars)
- run: steppy run --guide ${STEPPY_API_KEY:+--upload}
- run: steppy build && steppy tours
- if: env.STEPPY_API_KEY != ''
  run: |
    channel=${{ github.ref_name == github.event.repository.default_branch && 'prod' || 'staging' }}
    steppy publish guides --channel "$channel"
    steppy publish tours --channel "$channel"
```

```yaml
# GitLab CI
publish:
  script:
    - steppy run --guide ${STEPPY_API_KEY:+--upload}
    - steppy build && steppy tours
    - CHANNEL=$([ "$CI_COMMIT_BRANCH" = "$CI_DEFAULT_BRANCH" ] && echo prod || echo staging)
    - steppy publish guides --channel "$CHANNEL"
    - steppy publish tours --channel "$CHANNEL"
  rules:
    - if: $STEPPY_API_KEY
```

The default branch publishes to `prod`, any other branch to `staging`. A fork's
pull request gets no secrets, so it neither uploads nor publishes.

## Not in this version

Videos, custom domains, guide analytics, private guides inside the app (a
private guide opens in a tab), and private tour files.
