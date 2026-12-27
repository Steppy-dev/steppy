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
  hand-over ([below](#private-guides)) or by a Steppy user who can view the
  project.
- **Unlisted**: anyone with the secret link; never indexed.
- **Public**: anyone, and indexable as far as the build allows. On a
  self-hosted instance, anyone only when its operator lets anonymous visitors
  in; otherwise a public guide needs a session too.

<a id="private-guides"></a>

## Private guides for the app's users

Private access by JWT opens a project's private guides to the app's own
signed-in users, each reading the sites of their roles, with no Steppy account.
The app's **server** signs a short-lived token for its user and hands the
browser to the guides; Steppy checks it with the app's **public** key, so it
never holds a key able to sign one. It is set up on the "Private access" card
of the project's Guides page.

`H` is the project's guide address from that page; a site is one role (the
build config's `role`), at `H<role>/`.

1. A signed-in user follows a help link to a route on the app's server, such as
   `/help/guides?return_to=<a page under H>`. A help link points at that route,
   never at `H` directly, and is a full page load (a plain `href`).
2. The route signs a token for the user its own session names and answers with
   a page that auto-submits it by `POST` to `H-/auth`, with `return_to`. Answer
   that page with `Cache-Control: no-store` and `Referrer-Policy: no-referrer`;
   under a Content-Security-Policy, give its inline script your nonce and add
   the guides' origin to `form-action`.
3. Steppy checks the token, spends it (a token works once), opens a reader
   session on the guides' origin, and answers `303` to `return_to`, which must
   be under `H` (anything else lands on `H`).
4. When the session ends (8 hours by default, from 15 minutes to 24 hours, never
   extended), or a reader arrives with none (a bookmark, a tour's "Open the
   full guide" link), Steppy sends them to the project's **`login_url`** with
   `return_to`. Point it at the same route; it must be on one of the project's
   app origins.

`GET H-/auth?token=…&return_to=…` works too, but leaves the token in the
browser's history until it expires. To sign out of the guides with the app,
send the browser to `H-/logout?return_to=<an app page>`.

**The token** is a JWT signed with a key pair: **RS256** (RSA, 2048 bits or
more), **ES256** (P-256) or **EdDSA** (Ed25519); `none` and the shared-secret
algorithms (`HS256`…) are refused.

| Claim | Rule |
|---|---|
| `iss` | Required: exactly the card's issuer (the app's address, or the identity provider's issuer) |
| `aud` | Required: the card's audience, `steppy:<project id>` unless it sets another |
| `sub` | Required: the user, 1 to 255 characters |
| `iat`, `exp` | Required: `exp` at most the card's maximum age after `iat` (120 s by default, 600 s at most), 30 s of clock leeway |
| `nbf`, `jti` | Optional; every token is single use either way |
| Roles | The card's roles claim (`roles` by default, or a JSON Pointer such as `/realm_access/roles`): a list, or one space-separated string, named like the sites' roles |

Put the key's `kid` in the header: a token without one is accepted only while
the project trusts a single key.

| Card setting | |
|---|---|
| Issuer, Audience | As in the claims above |
| Keys | One to three public keys, each with its `kid` (a PEM public key or certificate, its base64, or a JWK), or a JWKS URL |
| Roles claim | `roles`, or a JSON Pointer into nested claims |
| Roles every reader may open | Sites every reader opens beside their own roles' |
| Token's maximum age | 120 s by default, 600 s at most |
| Session length | 8 hours by default, 15 minutes to 24 hours |
| Sign-in address (`login_url`) | On one of the project's app origins |

Changing the issuer, or turning private access off, ends every reader session;
adding or rotating keys does not.

**A JWKS URL** (the app's own, or an identity provider's) is fetched over https
only, within 5 seconds, 64 KiB at most, with no redirect followed. It is kept
for its `max-age` (between 5 minutes and 24 hours, 1 hour without one) and
fetched again when a token names a `kid` the set lacks, at most once a minute:
publish a new key there before signing with it. When the URL fails, the last
good set serves for 24 hours past its expiry, then hand-overs are refused; open
sessions are not affected. On the SaaS the URL must be reachable from the
internet; a self-hosted instance takes any address it reaches. Pasted keys need
no connection out.

**An identity provider** can sign instead of the app when it issues tokens for
Steppy's audience, short-lived, with the roles in a claim, and the app's server
still sends one fresh token per hand-over:

- **Keycloak**: issuer `https://<keycloak>/realms/<realm>` (no trailing slash),
  JWKS `…/protocol/openid-connect/certs`, an *Audience* mapper adding
  `steppy:<project id>` to the access token, roles claim `/realm_access/roles`
  (or `/resource_access/<client>/roles`), an access-token lifespan of 2 minutes
  or a maximum age to match.
- **Auth0**: issuer `https://<tenant>.<region>.auth0.com/` (with its trailing
  slash), JWKS `…/.well-known/jwks.json`, an API whose identifier is
  `steppy:<project id>` with a 120-second token expiration, and the roles added
  by a post-login Action under a namespaced claim (`https://example.com/roles`),
  named on the card as `/https:~1~1example.com~1roles`.

```js
// Node, with jose: the route the help links and login_url point at.
const token = await new SignJWT({ roles: req.user.roles })       // e.g. ['editor']
  .setProtectedHeader({ alg: 'ES256', kid: 'invoice-app-1' })
  .setIssuer('https://app.example.com')
  .setAudience('steppy:<project id>')
  .setSubject(String(req.user.id))
  .setIssuedAt()
  .setExpirationTime('60s')
  .sign(await importPKCS8(process.env.STEPPY_GUIDES_KEY, 'ES256'));
// Answer with an HTML form posting `token` and `return_to` to H-/auth,
// submitted by script, with a <noscript> button.
```

**Check a token**, on the same card, runs every check on a pasted token and
names the first that fails, without opening a session or spending it. A
refused hand-over shows the reader a page naming the failed check, never the
token.

| The check says | Fix |
|---|---|
| `iat … in the future`, `expired` | The server's clock (30 s of leeway) |
| `the token lives N s from iat to exp` | Shorten `exp`, or raise the maximum age (600 s at most) |
| `single_use` | The same token was posted twice: sign one per click |
| `no key with kid …` | Paste the key, or publish it in the JWKS |

Never sign a long-lived or reused token, never put one in a URL that gets
logged, and never use a shared secret: a key pair, its private half in the
app's secrets only.

## A hosted guide inside the app

The `<steppy-guide>` player can read a guide's `guide.json`
(`modes: ['interactive']`) from Steppy Cloud: `src="H<role>/<slug>/guide.json"`.
That is a cross-origin read, so declare the app's origin on the Guides page
(*App origins*: a scheme and a host, with its port when it is not the default).
Steppy then answers the production channel's files with
`Access-Control-Allow-Origin: <that origin>` (never `*`, never credentials) and
`Vary: Origin`, at the public and unlisted levels; with no origin declared there
is no CORS header. That limits which apps can read the files in a browser; it is
not access control. An unlisted guide's address is under its secret link, which
then sits in the app's code. **A private guide cannot be shown inside the app
yet** (in the player or an iframe, it would need a third-party cookie): a link
that opens it in a tab works at every level.

The screenshot addresses in a static build's `guide.json` are relative to it
(`../assets/<slug>/…`). Since 0.11.1, `@steppy/player` resolves them against the
address `guide.json` was read from (after any redirect), so a guide mounted in
the app shows the screenshots Steppy Cloud serves. An older player resolves them
against the app's page, which serves none: upgrade `@steppy/player` to 0.11.1 or
later.

The same goes for a guide that suggests what to read next (the scenario's
`next:`): its `guide.json` gains a `next` field, which `@steppy/player` 0.11.1
and older refuse, so they show an error instead of the guide. **Upgrade
`@steppy/player` to 0.12.0 or later in every app that mounts a hosted guide
before that guide uses `next`.** Since 0.12.0, the player ignores a top-level
field it does not know, so a later addition will not need this order. Tour files have no such
constraint: an older overlay ignores their `next`.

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
