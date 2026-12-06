# Security

This document describes Steppy's security-relevant behavior and how to harden a
deployment. Steppy is a **code generator** for Playwright/pytest tests and guide
artifacts; the generated tests run with the full privileges of whoever runs them.

## Credentials

App login credentials are configured under `apps.<role>.auth.credentials`.
**Do not commit plaintext secrets.** Steppy gives you two safe options:

1. **Environment-variable references** — any string in `config.yaml` (and in the
   `credentials.yaml` overlay) may use `${VAR}` or `${VAR:-default}`. References
   are resolved at load time (`steppy` commands) and again at test runtime (the
   generated `conftest.py`), so the same config works locally and in CI:

   ```yaml
   credentials:
     username: "${STEPPY_EDITOR_USERNAME}"
     password: "${STEPPY_EDITOR_PASSWORD}"
   ```

   An unset variable with no default is left as the literal `${...}` and, for the
   CLI, prints a `WARNING` to stderr.

2. **`credentials.yaml` overlay** — a gitignored file next to `config.yaml` that
   is deep-merged on top of it. Copy `credentials.yaml.example` to
   `credentials.yaml` and fill in real values. It is listed in `.gitignore`.

Steppy prints a `WARNING` when it finds a **plaintext** username/password
literal directly in `config.yaml` (i.e. not a `${VAR}` reference), nudging you
toward the options above.

> Note: credentials are read as plain strings by the generated `conftest.py`
> (no Pydantic layer), so they are not wrapped in a secret type in memory.

## Session tokens on disk

Successful auth caches Playwright storage state — **cleartext cookies and
JWTs** — under `.auth/<role>.json`, with a time-based TTL (`auth.storage_state_ttl`).
Hardening:

- `.auth/` is gitignored — never commit it.
- Steppy sets `0o600` (owner read/write only) on each saved file on POSIX
  platforms. Windows uses ACLs, where this is a no-op.
- Prefer **ephemeral CI runners** so cached state doesn't outlive the job.
- In parallel mode with per-worker databases, set `auth.storage_state_ttl: 0` to
  force per-worker re-auth rather than sharing a cached token.

## Authentication modes

`apps.<role>.auth.mode` selects how Steppy authenticates:

- **`form`** — the generic hosted-login form-fill. Waits for the username field,
  fills the role's credentials, submits, handles an optional consent screen, and
  waits for the redirect. Works against **any IdP with a fillable login form**
  (Auth0, Keycloak, …). The three selectors live under global `auth.form:` and
  can be filled at once with an IdP `preset:` (`auth0` | `keycloak`). Three
  optional keys shape the flow around them: `login_path` (where automatic login
  starts, default `/`) and `start_selector` (a "Log in" button on the app's own
  page, clicked when it shows up before the provider), and
  `post_login_url_pattern` (the URL glob that means "logged in"; without it the
  login waits for any page under the app's `url`, which a provider served on the
  same origin already matches). After submitting, it waits for
  `timing.navigate_wait`, so an app that holds an EventSource or WebSocket open
  can use `domcontentloaded` or `none`. *(The old
  name `auth0` — both the mode and the `auth0-login` step action — is a
  kept-forever deprecated alias.)*
- **`storage-state`** — reuse a Playwright storage-state file you captured out of
  band.
- **`bypass`** — inject a cookie / localStorage value directly (no login round-trip).
- **`token`** — fetch a JWT from an endpoint and inject it via
  `inject_as: localStorage | cookie | header`. For `header`, `key` is the header
  name (e.g. `Authorization`) and the endpoint should return the full header value
  when a scheme is required (e.g. `Bearer <jwt>`).

**Flows without a scriptable form** — SAML / corporate SSO with conditional
access, magic-link email, or CAPTCHA — are not automatable headlessly by design.
The supported answer is a **one-time headed login**: run `steppy auth login`,
complete the challenge in the visible browser, press Enter, and Steppy caches the
storage state (subject to `auth.storage_state_ttl`) once the browser has left the
login page. This is the same posture Playwright itself recommends. A `form` role
needs no person at all: `steppy auth login <role> --auto` logs in headless with
its configured credentials, which also works where there is no terminal. TOTP-based MFA automation (via a shared secret) is a possible
future opt-in, not shipped today.

## `capture from.type=shell` — command execution

The `capture` action can run a shell command:

```yaml
- capture:
    store: order_id
    from:
      type: shell
      command: "echo {{some_value}}"
```

This executes `subprocess.run(..., shell=True)`. Because interpolated `{{var}}`
values can come from **page content** (`capture from.type=dom`) or **HTTP
responses**, it is a command-injection vector. Steppy mitigates this two ways:

1. **Opt-in only.** Shell capture is disabled by default and raises unless you set:

   ```yaml
   security:
     allow_shell_capture: true
   ```

2. **Quoted substitution.** Interpolated values are `shlex.quote`d before being
   spliced into the command, so page/HTTP content cannot inject shell
   metacharacters. (The static command template itself is author-controlled, so
   intended shell syntax like pipes still works.)

Only enable shell capture for scenarios you trust, and keep the command
templates under review.

## Screenshot redaction

Screenshots can show sensitive data (passwords, personal data). A **mask** covers
every element its selector matches with a solid box (Playwright's native `mask=`).
It is applied as the screenshot is taken, so the PNG never contains the masked
pixels: what is not in the file cannot leak from a guide, a report, a bundle or an
upload.

A mask can be declared in three places, and a capture always takes the **union** of
those that apply to it. A scenario or a step adds masks; nothing it writes can
remove the project's.

| Where | Applies to |
|---|---|
| `screenshot.mask` in `config.yaml` | every screenshot of the project |
| `mask:` in a scenario's front matter | every screenshot of that scenario |
| `mask:` on a step | that step's screenshots, before or after the action, every fill-form frame included |

```yaml
# config.yaml
screenshot:
  mask:
    - "input[name='password']"
    - ".customer-name"
  mask_color: "#000000"     # the box's colour, for every mask of the project
```

```markdown
---
title: Pay an invoice
mask: [data-testid="iban"]
---

### 3. Fill in the contact
- role: editor
- action: fill
- selector: [data-testid="phone"]
- value: "+32 470 00 00 00"
- screenshot: editor
- mask: [data-testid="phone"]
```

No mask anywhere disables redaction (the default). `steppy validate` and `steppy
generate` refuse an empty mask or one that is not text, and a malformed selector
fails at run time.

### Failure screenshots

A failing test saves a full-page screenshot of every role's page under
`output/screenshots/_failures/`. It is masked with **everything**: the project's
masks, the scenario's, and those of all its steps, because what an earlier step
showed may still be on screen.

**It fails closed.** When the masked capture cannot be taken (a malformed selector,
a crashed page), no image is saved, never an unmasked one, and the test's output
says why.

**An image does not outlive its run.** Before its setup, each test removes the
failure screenshots its earlier runs left, so a test that now passes, is skipped or
dies in setup has none, and one that fails again has the new one. A retry in the
same process (`--retries`) keeps the image of the attempt that failed. Its traces
and videos go the same way. A bundle, a report and an upload leave out all three for
tests the run did not run (they stay on disk, and a warning counts them). A file
that cannot be removed, on Windows when another program holds it, is named in the
test's output.

Up to 0.9.2, failure screenshots ignored `screenshot.mask`, and stayed until the
same test failed again. The fix is in the
generated `conftest.py`, so run `steppy generate` after upgrading, and check what
earlier runs left: `output/screenshots/_failures/`, CI artifacts, results bundles,
published reports and uploaded runs. A project-local `templates/conftest.py.j2`
keeps its own behaviour until you bring the change into it; `steppy generate` warns
about one that masks no failure screenshot, and refuses a scenario mask it would
ignore.

### What a mask does not cover

- **Anything but pixels.** Text is not masked: error messages and tracebacks,
  Playwright's call logs, console output, page URLs and titles, `pytest.log`,
  captured variables, and a scenario's own values. See "Results bundles" below.
- **Traces and videos.** Playwright can mask neither, so both record what a mask
  covers: a trace holds DOM snapshots, network payloads and its own screenshots.
  `steppy run` prints a warning when a mask is declared and a trace or a video is
  on, and turns nothing off. Leave them out of what you share:
  `steppy bundle create --no-traces --no-videos`.
- **A step screenshot taken before the mask.** A mask acts as the picture is taken.
  Step screenshots stay on disk between runs, because guides are built from them: a
  report, a bundle and an upload carry only those their own run took, but `steppy
  guide` and `steppy build` publish whatever is on disk, and so does an artifact step
  that uploads `output/` whole. After adding a mask, take them again
  (`steppy run --screenshots` or `--guide`), or delete `output/screenshots/` and the
  guides built from it.
- **What a selector does not match.** A mask that matches nothing is not an error,
  and a renamed test-id stops being masked. Since 0.10.1 `steppy run` names a mask
  that matched nothing in any capture of a variant, at the end of the run and in the
  report's and the bundle's warnings; it cannot tell a mask that matched the wrong
  element. Look at the captures after changing the app, and prefer a `data-testid` to
  a positional selector (the selector lint of `steppy validate` reads masks too).
- **The inside of an iframe**, for a selector written for the outer page. Mask the
  `<iframe>` element, or cross into it with Playwright's
  `iframe >> internal:control=enter-frame >> .secret`.
- **A screenshot your own code takes.** `page.screenshot(...)` in a `custom` step or
  a `call` helper is not masked; `take_screenshot(...)` and
  `take_screenshot_with_bbox(...)` from the generated conftest are.

## Results bundles

`steppy bundle create` packages a whole run into one portable file: every
screenshot, the failure logs, and (unless excluded) Playwright traces and videos.
Masking is applied at capture time, so a bundle's screenshots inherit it, the
failure ones included, as long as the tests were generated with the masks in place.
Its traces, videos and text do not. It holds what its run left: the step screenshots
the run recorded taking, and of earlier runs no failure screenshot, trace or video,
and no guide built before the run or from screenshots it did not take. The
aggregation itself is the thing to think about:

- **A bundle is as sensitive as the screenshots in it.** One file, easy to attach
  to a ticket or forward. Treat it like the `output/` directory it contains.
- **Traces and videos are the least redacted artifacts.** A Playwright trace holds
  full DOM snapshots and network payloads, and no mask reaches a trace or a video.
  Drop them when a bundle is going anywhere you would not send the raw run:
  `steppy bundle create --no-traces --no-videos`.
- **Inspect before sharing.** `steppy bundle inspect <file>` prints the manifest —
  what is in the archive, by kind and count — without extracting anything.
- **No credential store is archived.** The bundler walks `output/` only, so
  `.auth/<role>.json` session state (which lives beside it, not inside it) and
  `credentials.yaml` are never included. The run spec in `manifest.json` records
  which flags ran, not what `${VAR}` refs resolved to.
- **Failure output is verbatim, though.** `manifest.tests[].fail_tail_b64`,
  `output/failures/<slug>/pytest.log` and traces are diagnostic text straight from
  pytest and Playwright. If a test surfaces a value in an error — a filled field in
  a call log, an API response in an assertion — it lands in the bundle unredacted.
  Masks cover pixels, not tracebacks.
- **A published report shows it.** `steppy report` prints the last lines of each
  failing test (`fail_tail`, at most 15) on its pages and in `report.json`, and an
  upload sends them: values from an error, and the absolute paths of the machine that
  ran the tests (a user name, a checkout). A cause's headline holds no such path; the
  log lines below it are verbatim, on purpose. Read them before making a report of a
  failing run public, or publish the passing runs only.

### Reading a bundle somebody else made

A bundle may come from anywhere: a fork's CI, an attachment. Steppy treats what it
holds as data. `steppy report` escapes its text and links only `http(s)` addresses; it
never follows a manifest path out of the bundle (`..`, absolute, a drive, an UNC path,
a link), whether it reads an archive or an unpacked directory, and lists the entries it
refused in the report's warnings. `steppy bundle inspect`, `verify` and `upload` read an
archive's members by name and extract nothing. What Steppy cannot decide for you:

- **Unpacking is your tool's job.** Extract with one that refuses paths and links that
  leave the directory (a current `tar`, Python's `filter="data"`), or let
  `steppy report <archive>` read it without unpacking.
- **An unpacked bundle used as a project is trusted like one.** `steppy guide` and
  `steppy build` read the captures under `output/` as they find them, except a
  symlink or a junction that leads outside `output/`, which they skip with a warning
  (since 0.10.1; before, a link to any file on the disk was read, and copied by
  `steppy build` into its site). But `config.yaml`, scenarios and seeds are code you
  run. Do not run them in a directory you would not run code from.
- **A report you did not make the run for shows that run's content.** Look at it before
  publishing it under your name.

## Publishing guides and tours

`steppy publish guides` and `steppy publish tours` (since 0.11.0) send a built guide
site or a compiled tour tree to a Steppy Cloud instance. They are the only commands
that publish, and only when they run: `steppy build`, `steppy tours` and `steppy run`
never publish, whatever the environment holds.

- **What is sent is what is on disk, byte for byte.** A guide site holds the
  screenshots `steppy build` copied from `output/`, which can be older than the
  latest mask (see "What a mask does not cover" above). After adding a mask, take the
  captures again, build, then publish. `steppy publish guides --dry-run` lists every
  file it would send, and sends nothing.
- **The key is never read from `config.yaml`**, which is committed: `--api-key`,
  `STEPPY_API_KEY` or `STEPPY_CLOUD_TOKEN` only. The files themselves go to the upload
  addresses the server returns, with no `Authorization` header, so the key never
  reaches the object store.
- **Refused before any request:** a symbolic link, a type outside the allowlist, a
  video, a site without `index.html` and `manifest.json`, and a tour tree that fails
  the overlay's own checks (an edited file, another build id). `_headers` and
  `.nojekyll` are left out: the content origin sets its own headers.
- **Who reads a publication is the project's setting, not the key's.** A project's
  hosting starts private. Its access level (private, unlisted, public) is changed in
  Steppy Cloud and applies to the production channel only; every version and every
  other channel stays private. A key publishes and moves the channel it names,
  nothing else. Build with `seo.mode: 'private'` (the default) for a site that must
  stay out of search engines whatever the level.
- **Published tour files are readable by anyone by default**, with CORS for the app
  origins declared on the project's page: the same as "Tour text is public" below.

## In-app tours

In-app tours put Steppy output into a production application: tour files the
app loads, and an overlay (`steppy-tour.js`) that runs in its pages. The
overlay is the security boundary, and it is built to live under a strict page.

### What the overlay accepts

- **Data, never code.** A tour file is JSON under a versioned contract. The
  overlay validates every file whole before rendering anything and rejects it on
  any violation — an unknown `schema` major, an unknown `advance.on` or
  `placement` value, a field over its size cap, a file without its SRI hash,
  two locales that differ only in case or `-`/`_`. Unknown keys are ignored,
  never copied.
- **Targets are test-id values**, matched as `[data-testid="…"]` (the attribute
  is configurable, `data-*` only) with `CSS.escape`, in the light DOM. A selector
  in a tour file is a contract violation, not something to evaluate.
- **Routes** are same-origin, base-relative patterns: no `//host`, no `/\host`,
  no scheme, no `.` or `..` segment — percent-encoded spellings (`%2e%2e`)
  included, since a URL parser resolves those too. The tour only ever changes
  routes through the app's `navigate` hook (default `location.assign`).
- **Text** is rendered as text with a small Markdown subset — no HTML. A link
  is live only when it is an app route (same tab, through `navigate`) or on the
  trusted guide origin (new tab, `rel="noopener noreferrer"`); anything else
  stays literal text. An app-route link is checked **after** URL resolution:
  `/.//evil.example`, `/a/..//evil.example` and `/%2e%2e//evil.example` look
  like site paths but resolve to the protocol-relative `//evil.example`, so they
  stay literal. The guide player's renderer refuses protocol-relative links too.
- The overlay needs no inline script, no inline `style` attribute and no `eval`,
  so it runs under `script-src 'self'; style-src 'self'` and under Trusted Types
  (`trusted-types lit-html`; add `'allow-duplicates'` when the app ships its own
  Lit or loads two overlay bundles).

### Loading

The bundled manifest must be same-origin. A remote manifest (a published guide
site) is fetched with `credentials: 'omit'`, `mode: 'cors'` and
`redirect: 'error'`; every body is read with a byte cap and refused when it is
HTML.

When the bundled manifest and another one — a remote guide site, or a
same-origin proxy — are for the same build, the other manifest only says where
the files are. The bundled manifest picks the tour, the locale and the SRI hash,
and the file is fetched with that hash as its `integrity`: a tampered copy is
rejected by the browser and the bundled copy is used, and a tour, a locale or a
case variant that only the other manifest lists is never fetched. It cannot
widen what the bundled one trusts either: the guide origin and the test-id
attribute come from the host or the bundled manifest first.

Without a bundled manifest of the same build (remote-only mode, or a host
`build-id` for another build), the remote manifest's own hashes are used. They
detect a file changed after its manifest, not a compromised guide host: in that
mode the guide host is trusted for tour text and links on the guide origin.
Bundle the manifest when that host is less trusted than the app.

### Auth-walled guides

Because remote requests carry no credentials, a guide behind a login cannot
serve tour files to the overlay directly. Ship them bundled (recommended), serve
them through a same-origin proxy that authenticates on its own, or supply them
through the host's `source` hook from your own authenticated client. A proxy's
files are pinned by the bundled manifest like a remote's, so it must relay the
bytes unchanged; in remote-only mode behind a proxy, set the host's
`guide-origin` rather than trusting the proxied manifest's.

### Interaction and storage

The overlay never clicks, types or submits for the user, and lets every click
through to the app. It stores one `sessionStorage` key (`steppy:tour`: the
running tour, step, locale and entry params, for 30 minutes; an expired or
malformed record is removed when read) and sends nothing anywhere; its events
stay in the page.

### Writing into the app

`steppy generate` and `steppy tours` write into an `app-assets` folder of
*your app's* repository. A folder is only ever written to when it is not the
project root, a parent of it, a folder Steppy owns for something else, or a
project-looking folder; a foreign `tours.manifest.json` stops the run; and a
file is only overwritten or deleted when it is itself a Steppy tour file (its
JSON `kind`). Any refusal (`target-path`) happens before the first byte is
written.

Generated tests set `globalThis.__STEPPY_TOURS_DISABLED__` in every browser
context when tours are enabled, so a tour the app starts on its own cannot cover
what a test clicks.

### Tour text is public

On a public guide site, tour files are as public as the guide — and the static
build's `_headers` sends `Access-Control-Allow-Origin: *` for them on private
builds too, so any page can read them from a host it can reach. Keep
confidential data out of `guide-text` and `tour-text`; the compiler warns when
step text repeats a value the test types (`fixture-leak`).

## Reporting a vulnerability

Please **do not open a public issue** for a suspected vulnerability. Report it
privately through GitHub's private vulnerability reporting: the repository's
**Security** tab → **Report a vulnerability**. That opens a private advisory
visible only to you and the maintainers.

Include what you can of: the affected command or config block, the Steppy version
(`pip show steppy-dev`), a minimal reproduction, and the impact you expect.

What to expect:

- an acknowledgement within 7 days;
- a fix, or an explanation of why the behaviour is intended, as soon as the
  issue is understood — fixes land on `main` and ship in the next tagged release;
- credit in the release notes and the published advisory, unless you prefer
  otherwise.

Only the latest release is supported with security fixes: 0.11.1 today.
A fix is not backported to 0.11.0, 0.10.x or earlier; upgrade instead.

**In scope:** Steppy's own code, including the code it generates (`conftest.py`,
test files), the guide/report sites it builds, the upload and publishing clients
(`steppy run --upload`, `steppy bundle upload` and `steppy publish`), and the in-app
tour overlay (`steppy-tour.js`) with the tour files Steppy generates.
**Out of scope:** the application under test, and the documented trade-offs above
(storage state on disk, shell capture once enabled, artifacts being unredacted
diagnostic text); for in-app tours, your application's CSP, the guide host's CORS
and caching, and any proxy or ticket service you build for auth-walled guides; for
uploading and publishing, the server Steppy sends to.
