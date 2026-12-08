# AgentTesting

**Current round:** [Fresh local scenarios](campaigns/product-local-20261123-round3/reports/dashboard.html) — [status table](campaigns/product-local-20261123-round3/reports/status.md). Previous rounds remain historical.


A small workspace for testing research agents through realistic, multi-turn
conversations and reviewing the evidence behind their results.

## Structure

| Folder | Purpose |
|---|---|
| `scenarios/` | Role briefs, opening questions, phased workflow coverage and known exclusions |
| `campaigns/` | Assignments, coverage and attempt records |
| `tools/` | Conversation and evidence helpers |
| `notebooks/` | Review views and examples |

For context delivery and saving timings, use the
[read-only capture report](tools/context_observability.md). It joins explicit
work, execution and browser interaction IDs and keeps missing measurements visible.

For Native-to-Platform migration checks, use the
[route parity comparison](tools/route_parity.md) with saved HTTP responses.

## Workflow

Choose a scenario → have a conversation → collect evidence → review → record findings.

Use the [single campaign guide](scenarios/coverage/README.md) for the whole-product
process, agent handoffs and dashboard. [catalog.json](scenarios/coverage/catalog.json)
owns scenario definitions and criteria; campaign event logs own observations.
The existing conversation runner below still collects evidence. A completed run
is not automatically a passing journey.

CLI, API and direct UI interaction are possible ways to drive a conversation.
Notebooks are an optional way to run or review it.

## Choose a stack

Requires Python 3.12+ on Linux or macOS.

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt
```

`environments.toml` contains `local`, `dev` and `prod` profiles. **Dev is the
default.** Select another explicitly with `--env` before the command:

```bash
.venv/bin/python -m tools.agent_testing --env local check
.venv/bin/python -m tools.agent_testing check                 # dev
.venv/bin/python -m tools.agent_testing --env prod status prod-review-01
```

Local defaults are Backend `localhost:9000`, AI `localhost:2024`, and UI
`localhost:3000`. To use different ports, copy the file to the ignored
`environments.local.toml`, edit that profile, and pass
`--config environments.local.toml --env local`. Selecting a profile does not
start or restart its services. HTTP is allowed for local; hosted profiles require HTTPS.
The former `dev.toml` is now `environments.toml`; existing custom `[dev]` files
still work when passed with `--config`.

Each attempt records its environment and exact service addresses. Use a new
attempt name when comparing environments; reconnecting under a different
profile is rejected before network access. Existing dev attempts remain readable.
The global index shows all recorded environments, and offline reports identify
the environment stored with the attempt.

## Repeat saved-result checks

Run the readback against the owned execution IDs and output revisions from the
campaign receipt. Each command checks the existing result and returns JSON that
can be saved with the campaign evidence.

```bash
.venv/bin/python -m tools.verify_saved_scenario /path/to/re01-manifest.json --env dev
.venv/bin/python -m tools.verify_saved_scenario /path/to/re04-manifest.json --env dev
```

Set `environment` to the profile that owns the saved executions. An RE01
manifest includes `case: "RE01"`, `execution`, `revision`, and an
`excluded` map from exact listing IDs to their displayed tickers. The check
reads revision 1 and the selected corrected revision, compares every original
row, reconciles the frozen roster, and verifies the published explanation.

An RE04 manifest includes `case: "RE04"`, `fit_execution`, `fit_revision`,
`evaluation_execution`, `evaluation_revision`, `predictor_asset`,
`target_asset`, `expected_count`, and `warmup` with ISO UTC `start` and `end`
timestamps. The two warmup sessions come from the earlier retained execution.
The check recomputes the predictions and scores from the saved fit and bars.
It reports the saved fit binding separately.
For an evaluation corrected by a report-only edit, include
`fit_binding_operation` with the edit's operation handle and select its new
`evaluation_revision`. The verifier checks the committed edit receipt and its
saved-fit selection against the exact published output revision.

### Repeat the RS03 browser fixture

Set `PORTAL_FIXTURE_TREE` to an isolated Portal checkout at the revision being
tested, with its pinned dependencies installed. From AgentTesting, copy the
fixture into that checkout and start its loopback server.

```bash
(
  set -e
  : "${PORTAL_FIXTURE_TREE:?Set this to an isolated Portal checkout}"
  fixture_dir="$PORTAL_FIXTURE_TREE/tools/rs03-publication-failure"
  test ! -e "$fixture_dir"
  cp -R scenarios/fixtures/rs03-publication-failure "$fixture_dir"
  cd "$PORTAL_FIXTURE_TREE"
  VITE_API_BASE_URL=http://127.0.0.1:3373 \
    VITE_LANGGRAPH_API_URL=http://127.0.0.1:3373 \
    VITE_SHOWCASE_MODE=false VITE_SENTRY_DSN= \
    corepack pnpm dev --host 127.0.0.1 --port 3373 --strictPort
)
```

With the server running, use the Portal checkout's Playwright Chromium to
check the failure message, unavailable results and retained view-only script.
Redirect the JSON receipt to a new evidence file.

```bash
node "$PORTAL_FIXTURE_TREE/tools/rs03-publication-failure/verify.mjs" \
  http://127.0.0.1:3373 > rs03-browser-verification.json
```

For manual review, open `http://127.0.0.1:3373/tools/rs03-publication-failure/`
and inspect **Script**. This is a controlled LOCAL browser check. The signed-in
DEV check requires a real failed publication record.

## Start locally

The launcher uses the primary repositories beside AgentTesting:

| Directory | Branch |
|---|---|
| `EpochBackend/` | `main` |
| `EpochAI/` | `main` |
| `EpochClientPortal/` | `main` |
| `EpochPlatform/` | `dev` |

Before login or startup it checks those branches, rejects linked worktrees and
uncommitted tracked changes, and compares each checkout with its current remote
branch. Clean local commits ahead of that branch are allowed for testing before
push; behind, diverged or unverifiable checkouts are rejected. It prints the local
commits and records both local and remote revisions. It never switches or pulls
repositories automatically. Worktree/path overrides are not enabled.

Use the primary Backend's existing `build/bin/epoch_stratifyx_server`, the
primary EpochAI's `.venv`, and installed UI and Platform dependencies (Node 24+
with Corepack and the UI's pinned pnpm; `pnpm install` in EpochPlatform). Source
freshness does not certify a native executable's build revision; rebuild it from
that source through the normal Backend workflow. The launcher compiles Platform's
TypeScript in place (`tsc -b`, incremental; Git ignores the output).

Files and Space run on Epoch Platform, as in dev, QA and production. A front door
on the profile's Backend port (9000) applies the deployed load balancer's path
rules: `/api/v1/files*`, `/api/v1/space*`, the Files workers' `/internal/...`
routes and `/api/v1/platform/*` go to Platform (port 9020); everything else goes
to Backend (port 9010). The Portal, the agent and AgentTesting keep one API origin.
Platform runs its general service in local mode (`EPOCH_FILES_LOCAL_ROOT`): no AWS
account, with its objects and records in Backend's `personal_content` directory
(`.artifacts/local-stack/backend/personal_content`), where the engine's local job
store reads saved datasets, so a dataset saved locally is a local study input.
The same Platform build also runs the separate identity role on port 9021. The
agent's internal token calls use that role through `EPOCH_PLATFORM_SERVICE_URL`;
public authentication and JWKS routes keep their existing Native/front-door path.
Identity uses the existing `EPOCH_TOKEN_ISSUER`, `EPOCH_TOKEN_SIGNING_KEYS` and
`EPOCH_TOKEN_SERVICE_TOKEN` from Backend's private environment. The agent must
already have the same service credential. Signing keys never enter its generated
configuration, general or the browser. Startup checks identity's role, revision
and public keys against Native before starting the agent. `langgraph up` uses
the normal `host.docker.internal` origin and matching service hostname.
No cloud key/grant tables are inherited: session-backed local tokens work, while
credentials requiring an unavailable API-key or sign-in grant store retain the
identity service's explicit failure. The launcher does not create replacement
keys, credentials, stores or authority.
The front door also sends engine reference and discovery routes to Platform. Reference files come
from the primary engine's `epoch_reference_files` exporter, not another environment. Build that
target once alongside the server; the launcher exports a fresh immutable generation before startup
and Platform verifies its files against the exported manifest. New engine references require a stack
restart. The launcher still does not compile C++ or install dependencies.
Discovery optionally uses `EPOCH_DISCOVERY_GDS_URL` and `EPOCH_DISCOVERY_SERVICE_TOKEN`
from the primary `EpochPlatform/.env.local`. Supply both to use the shared GDS catalogue;
the launcher sends observation previews to the local engine and keeps selections on local disk.
Other settings in that file are not inherited. Keep the file private and untracked.
Asset metadata, logo selection and image routes also go to Platform. Configure
`EPOCH_IDENTITY_GDS_URL` and `EPOCH_IDENTITY_GDS_TOKEN` together in the same private
file to use GDS identity delivery. This credential is independent of discovery;
it stays on Platform and is never passed to Backend, the agent or the browser.
The launcher does not retrieve credentials or substitute external image URLs.
Studio connections use the same Cognito Authorization header as ordinary local agent requests;
the generated configuration requires custom authentication for Studio too.
Files uploaded through Backend's former local Files are not carried over. The
agent's Files workers use the front door with the shared worker token, which goes
to Platform, not Backend.

```bash
.venv/bin/python -m tools.local_stack
```

For an operator using an existing opaque-token provider, add `--id-token-stdin`
and supply its ID token through a private pipe. This mode reads no login cache,
does not parse token claims, and never falls back to interactive login. Empty,
whitespace-containing or oversized input stops before preparing services.
The token is used only for readiness requests; it is not written to launcher
artifacts or passed to a server. Do not combine it with `--login`, `--email`
or `--refresh-ui`.

The agent server runs under `langgraph dev` on port 2024 by default (`local`
profile). That server shares one Python process, so concurrent runs wait on each
other. For parallel runs, start the licensed server instead:

```bash
.venv/bin/python -m tools.local_stack --ai-runtime up
```

This uses the `local-up` profile: the same Backend (9000) and Portal (3000) with
the agent on **2124** under `langgraph up` (Postgres, Redis queue, background
workers, custom auth). It needs Docker and a `LANGSMITH_API_KEY` with LangSmith
Deployment access plus the matching `LANGSMITH_ENDPOINT`; no Enterprise licence
key is used. The launcher builds `epoch-ai-up:<EpochAI commit>` from EpochAI's
own `langgraph.json` once per commit (log: `.artifacts/local-stack/ai-build.log`),
writes `langgraph-up.local.json`, `.env.up.local` (mode 600) and
`docker-compose.up.local.yml` in EpochAI's directory, keeps them out of `git status`
through `.git/info/exclude`, points the container at the host's Backend through
`host.docker.internal`, and mounts host directories named by the agent env
read-only at the same paths. Ctrl+C stops the services and runs
`docker compose down`; Postgres data stays in its volume. Use
`--env local-up` with `tools.agent_testing` for this stack.

`local-stack.toml` is optional and may set `node_bin`; see
`local-stack.example.toml`. Remove old worktree paths from an existing local
configuration. A missing primary build/dependency is an explicit error, never a
fallback to another checkout.

For launchers started with the supervised Portal-refresh capability, a later
qualified Portal code change can replace only the UI process:

```bash
.venv/bin/python -m tools.local_stack --refresh-ui \
  --ui-commit <qualified-full-commit> --ui-configuration <current-configuration-sha256>
```

Read the current configuration hash and active bundle from
`.artifacts/local-stack/ui-refresh-capability.json`. The primary Portal must be
clean, on its expected branch, and at that exact qualified commit. The owner
stages a separate immutable bundle and temporary loopback preview, checks the
served index and module asset hashes, revalidates the clean exact source before
publishing a build and immediately before stopping the old UI, then replaces
only its UI child. A build-time source drift leaves an unpublished partial, so
an explicit restored-source retry rebuilds it. A bind or
readiness failure rolls back to the retained bundle; Backend, AI, Platform and
the front door are not restarted. A failed acknowledgement write cannot repeat
the swap. If a command times out, reconcile the saved request/result instead of
submitting another.

An older already-running launcher needs **one coordinated restart** to enable
this capability; changing its Python files does not enable it in the existing
process. This first slice preserves the current proxy/configuration and pinned
preview dependency inputs. Changes to those inputs need a reviewed bootstrap.
Building never prunes an active or rollback bundle. The command sends no model,
provider, study or account operations and does not reload a person's browser.

An explicitly reviewed rollback may select previously qualified artifacts while
the primary checkouts remain at their current qualified revisions:

```bash
.venv/bin/python -m tools.local_stack --ai-runtime up --ui-runtime build \
  --retained-cut /absolute/path/manifest.json \
  --retained-cut-admission /absolute/path/review.json \
  --retained-cut-admission-sha <review-file-sha256>
```

This is a separate operator-selected mode, never an automatic fallback. The
normal clean, current integration-branch checks still run. The manifest pins
workspace revisions separately from the runtime revisions, the existing AI
image's full immutable ID, the original managed UI bundle and every file hash,
configuration/dependency inputs, primary Native binaries/reference, stack
identity and the original runtime qualification receipt. The independent
passing review binds the exact manifest hash. The files contain hashes and
paths, not environment credentials. Missing or changed artifacts/configuration
fail before service preparation; this mode never builds, pulls, resets source
or relabels an old artifact as new source. Readiness verifies the selected AI
source/reference and the served UI hashes. Its health receipt explicitly records
the retained runtime and current workspace separately.

Portal refresh is disabled in retained mode, and UI failure retains the original
all-service shutdown behavior. Leaving this mode requires a separately reviewed
normal bootstrap. A failed startup preflight never runs Compose cleanup against
an already-running stack; cleanup belongs only to a launcher that started AI.

Local Markets pages (Equities, Rates, Calendar, FX, Commodities and Crypto) are
**off by default**. The local stack uses the production vendor accounts, and
automatic page refresh can spend the shared Barchart hourly quota that
production pages and local research runs also need. To populate them, set
`market_pages = true` after building a Backend version that includes them. The primary Backend's
`.env.local` must set `EPOCH_CATALOG_ROOT` to an absolute path containing a selected
native catalogue generation (`current/catalog_manifest.json`). Backend validates
its hashes and provenance at startup; the launcher does not manufacture a generation
from an unversioned asset file. This enables native source
capture, page publication and automatic refresh using the configured vendors.
It updates only the generated `build/bin/config.json` Calendar settings and
supplies the Rates, FX, Commodities and Crypto settings to the process, with the
deployed environments' Equities source batch size (128); source configuration
stays unchanged.
Omitting `market_pages` (or setting it to `false`) disables automatic page work. Page preparation does not start LLM work;
opening a Rates context can run its declared text model, and previously accepted
context tasks can resume after a restart. Calendar V1 event rows remain read-only.

The launcher asks for your Epoch email/password on first use, starts Backend →
Platform general → Platform identity → front door → AI → UI, and checks
authenticated readiness. Open `http://localhost:3000` and
sign in with the same account. The CLI and browser maintain separate sessions.
The local commentary deployment is identified by the verified AI commit, or by
`EPOCH_COMMENTARY_DEPLOYMENT_REVISION` in the AI environment when explicitly set.
It is recorded in `source-checkouts.json`; rotate an explicit revision when a
remote model deployment changes without a source change. Readiness checks the
commentary policy without making a model call.
Ctrl+C stops only the services started by this command. An occupied port or a
failed service stops startup; the launcher never substitutes a hosted service.

The password is not saved. Refreshable local CLI tokens are stored with private
permissions in `~/.config/epoch-agent-testing/local-login.json`; use `--login` to
change the account, or delete that file to forget it. `--env local` test commands
use this login automatically unless `EPOCH_TOKEN` is explicitly set.

A hosted stack whose Portal publishes `epoch-runtime-config.json` (QA today) has
its own login:

```bash
.venv/bin/python -m tools.agent_testing --env qa login
```

It reads the sign-in pool from that Portal and refuses when the Portal names a
different Backend, agent or assistant than `environments.toml`. Each login is
cached per Portal host, so one stack's login never authenticates another. A stack
without a published runtime config (dev and prod for now) needs its configured
token variable.

Service logs, AI state and Backend study records stay under
`.artifacts/local-stack/`. The generated AI configuration can contain service
keys and is private; do not publish this directory. Product source configuration
files are left unchanged. Backend listener addresses still follow its existing
`config.json`. The launcher does not build, install dependencies, submit research,
or deploy anything. To change ports, pass `--environments environments.local.toml`
and use that same file with the conversation CLI.

## Run a conversation

The runner checks AI readiness and its
reported Backend address before sending work. It records the reported server
versions for each submission. Selecting a stack does not deploy a product branch.

```bash
# Supply EPOCH_TOKEN through your existing Epoch login; do not commit it.
.venv/bin/python -m tools.agent_testing check
.venv/bin/python -m tools.agent_testing ask conversation-01 --key opening --owner journey-chat \
  --scenario CV01 "I'm comparing Fastenal and MSC Industrial for a long-term watchlist. Which business looks better able to withstand a slowdown in customer orders, and what makes you think so?"
.venv/bin/python -m tools.agent_testing pull conversation-01 --follow
.venv/bin/python -m tools.agent_testing status conversation-01
```

Read the returned answer before choosing a follow-up. Another `ask` with a new
`--key` continues the same thread. Repeating the same key and input reconnects;
changing its input is rejected. An uncertain submission is never silently retried.
A definite server rejection is recorded separately; correct its cause and submit
under a new key. Failed attempts remain available for review.

The CLI prints run identities, status and pending questions. Server-returned run
configuration stays out of terminal output because it can contain authentication
data. Raw diagnostic artifacts remain private under `.artifacts/`.

For a clarification, `status` shows the current interrupt IDs and payloads. Write
a local JSON file mapping the selected IDs to their explicit response payloads,
then use `answer conversation-01 --key clarification-1 --responses /path/to/answers.json`.
No option is selected automatically.

`pull` saves the server conversation; `pull --follow` also captures a resumable
live stream. Run it promptly: expired server streams cannot be reconstructed
from a later checkpoint. Stopping this local observer does not cancel the run.
Evidence lives in ignored `.artifacts/<attempt>/`. `metrics.json` distinguishes
observed token counts and server elapsed time from unknown model time/cost.

Every scenario attempt has a **$20 soft budget**, shared across its follow-up
turns. `ask --budget-usd AMOUNT` can set another warning-only target; `answer`
retains the attempt's target unless explicitly changed. Budget observations
never cancel a run or authorize a retry.

The runner reuses `GET /api/v1/platform/usage` on the selected Backend origin
with the existing sign-in. It captures a baseline immediately before the first
submission, then refreshes usage before later submissions and on `status` and
`pull`. `usage.json`, immutable `usage/reads/` snapshots, and the offline report
retain the readings, credit changes and API allowance warnings. Reconnecting a
turn never resets the baseline. An attached or previously started conversation
has no pre-submission baseline; a failed first read stays visibly unavailable.

This endpoint reports **account-wide weekly credits**, not USD. Other activity
on that account can move the counters, and ingestion is asynchronous. The
runner preserves the pricing version, provisional status and unreported/unrated
counts. A week/rate change or invalid/decreasing counters leaves the delta
unavailable. It does not invent a price table, treat credits as dollars, or
claim to detect the $20 crossing: dollar comparison is explicitly unavailable
until the existing API supplies a dollar-valued contract. An unavailable usage
read warns without changing the scenario's outcome. No extra account, profile,
credential, child-stream or billing-service lookup is made.

## Inspect deployed evidence

A conversation started in the UI can be attached without sending a message:

```bash
.venv/bin/python -m tools.agent_testing attach review-01 THREAD_ID --owner reviewer-a
.venv/bin/python -m tools.agent_testing pull review-01 --traces --executions
.venv/bin/python -m tools.agent_testing report review-01
```

For `--traces`, configure `LANGSMITH_ENDPOINT` and `LANGSMITH_API_KEY` in the
environment; `LANGSMITH_WORKSPACE_ID` is optional. A profile that names its
`langsmith_project` (local and qa) reads that project; set `LANGSMITH_PROJECT`
for the others. A `LANGSMITH_PROJECT` that contradicts the profile is refused.
A profile switch does not guess or change LangSmith credentials. Each profile's `token_env` can name
its own Epoch token variable when credentials differ. Never commit the keys.

The pull collects the thread and full run list, LangSmith trace trees, and Backend
records for the thread's accepted execution IDs. An explicit `--execution-id ID`
can add a known execution receipt. Each requested source is attempted separately.
Missing, expired or incomplete evidence is reported; a partial pull exits with
code 2 after saving what it obtained.

Run evidence replaces credentials in the server-owned authenticated-user,
runtime-context and legacy configurable-header fields with `[REDACTED]`.
LangSmith captures likewise redact legacy auth headers promoted into trace
metadata. Message/tool payloads, financial fields, identities and usage remain
unchanged. Backend execution records separately redact `artifact_source.signed_query`.
This is targeted transport redaction, not a scan of arbitrary text. Older files
are not rewritten in bulk; an already-running collector keeps its loaded code.

`report.md` shows agent usage, observed errors, span timing and reported cost, plus
Backend status, logs, configuration/HTTP/record events and native job timing where
those were retained. Raw records stay beside the report for debugging. Historical
streams are not a guarantee of every live event. LangSmith cost is a reported
estimate, not an invoice or Backend infrastructure bill; unknown cost stays unknown.

`report` and `index` work offline. Assign one owner per attempt and use distinct
attempt names for parallel research. Record a separate review explicitly:

```bash
.venv/bin/python -m tools.agent_testing review review-01 --reviewer reviewer-b \
  --outcome partial --finding "The comparison is incomplete." --evidence conversation.md
.venv/bin/python -m tools.agent_testing index > .artifacts/index.md
```

Reviews retain their history and never change the execution's status. Keep
numerical answer keys separate from the researcher brief. See the
[migration map](MIGRATION.md) for retained legacy code.

Only `ask` and `answer` initiate agent runs. Validation includes offline protocol
tests and read-only retrieval of existing hosted Backend executions. No new live
research acceptance is claimed; complete agent-trace validation needs an
accessible thread in the selected environment.
Keep credentials and raw session artifacts outside version control. Publish
reviewed examples only.

## Check study exports

`tools.export_e2e` exports one study run per shape the Terminal can export and
checks the files Platform makes against the study page. The fixtures are listed
in [`campaigns/export-e2e/catalog.json`](campaigns/export-e2e/catalog.json).

```bash
.venv/bin/python -m tools.export_e2e --env dev run                      # every fixture
.venv/bin/python -m tools.export_e2e --env dev run --only wide-table
.venv/bin/python -m tools.export_e2e --env dev prepare                  # pin or create runs only
.venv/bin/python -m tools.export_e2e --env dev inventory --refresh      # which runs fit which shape
.venv/bin/python -m tools.export_e2e recheck ATTEMPT                    # re-judge saved evidence offline
.venv/bin/python -m tools.export_e2e --env dev run --only wide-table --server-formats pdf,markdown,html
```

Exports only work against a deployed environment (dev, prod), and only when its
Terminal and Platform are the same release: a local stack has no export
renderer. The Terminal's print page opens only with an export's read pass, which
Platform makes for its own renderer (ENG-3029), so the suite can't open it. It
judges what Platform prints instead: the PDF, read with poppler (`pdftotext`,
`pdftoppm`, `pdfimages`), and the Markdown and HTML files.

`--ui-url` drives a Terminal on this machine, for example a Vite dev server of an
unmerged branch built against the dev API, with dev's Backend, sign-in and
fixtures. Only a loopback origin is accepted, because the browser is signed in
there. Only the study page and Export → PDF come from it: Platform still prints
the environment's own Terminal. The attempt is named after the override and
records it, so its results aren't read as dev's.

It uses the installed Google Chrome (`channel="chrome"`); it never downloads a
browser. Sign in first with `tools.agent_testing --env dev login`. The browser
gets the cached ID and access tokens in localStorage, under the keys Amplify
reads, but never the refresh token.

For each fixture the suite opens the study page's Export menu and measures the
study page's dashboard: its section headings, its charts and tables in order,
and its links. The print page draws the saved run with the study page's own
components (ENG-3313), so Platform's files are compared with that dashboard and
with Backend's record of the run (its tables' rows and columns, its charts'
kinds, and whether its AI text was skipped or failed).

It asks Platform for each fixture's files (`POST /api/v1/platform/exports`), as
the signed-in owner, through the API. `--server-formats` names the formats
(default `pdf`; `pdf,markdown,html` for all three; without `pdf` the print page
isn't checked) and `--server-theme` their theme (default `light`). It reads each
export every 2 s for up to 2 minutes and downloads a ready file without the
bearer.

- PDF (A4), kept as `server-export-a4.pdf` with a picture of page 1: made and
  named "<title> – <run date>.pdf" on A4 paper (`pdf-server`); the dashboard's
  section headings and its charts', tables' and panels' titles in the study
  page's order (`pdf-matches-dashboard`); the cover's title, period and run date
  (`cover`); an image for every chart the study page draws, none blank
  (`charts-drawn`); no text past the page's side margins (`pdf-within-margins`);
  the 200-row limit line and every column part of a wide table (`row-limit`);
  the AI text notices Backend's record calls for (`ai-text-notices`); no
  screen-only control (`pdf-no-screen-controls`); and the fixture's shape.
- Markdown, kept as `server-export.zip`: `report.md` has the study's title, the
  dashboard's sections and its charts and tables in its order, each table's
  every row as Backend counts them, a PNG per chart, the notices and every link
  the study page shows (`markdown-server`).
- HTML, kept as `server-export.html`: the same, in the theme asked for, with
  links that open with `noopener` and no script, event attribute or external
  load (`html-server`).
- The chart PNGs in Markdown and HTML decode, aren't blank and are drawn at
  twice their pixels (`chart-images`).

A run without a dashboard must be refused (422) or fail cleanly as
`no_dashboard`. A run with a dashboard that Platform refuses (422, for example
one that predates saved study outputs) is a skip naming the known limitation:
the Terminal no longer prints in the browser instead, so its reader can't get a
PDF ([ENG-3314](https://linear.app/epoch-inc/issue/ENG-3314)). Once per attempt, on the
first dashboard checked, it cancels a queued export (`pdf-server-cancel`) and
clicks Export → PDF in the Terminal (`pdf-server-ui`). That check expects
"Preparing your PDF…" and then a download on the reader's paper (Letter for the
suite's `en-US` browser), or "The export couldn’t be made. Try again." when
Platform refuses. That PDF is in the reader's theme (the Terminal's default,
dark), so with the API's light one `export-themes` checks both themes to page
1's margin. A 404 (route not deployed), a 503 (unavailable) or the hourly limit
(429) is a skip, not a failure. The suite has
one identity, so another owner's read is skipped (`pdf-server-other-owner`).
Signed download addresses are never recorded.

Platform allows 20 exports an hour per owner. A full run asks for about 13 with
the default `pdf`; each format added in `--server-formats` asks for one more per
dashboard fixture, so run all three with `--only` or spread across hours.
Plan-result exports (`/plan-results/{id}/exports`) are not covered yet. Nor are
table cells that overflow their column or break mid-word, which only the print
page's layout showed; the PDF check catches text past the page's margins.

The suite reuses the owner's existing runs where it can. A shape that no
existing run has comes from a script in `campaigns/export-e2e/scripts`. Those
scripts are research-only, source-free and without `llm_call`, so Backend makes
no model call for them. The report text of backtests, Monte Carlo and tuning
runs is charged to the owner's AI allowance. The suite never creates a backtest,
and creates a Monte Carlo or tuning run only when the owner approves the cost:
`prepare --allow-ai-cost monte-carlo` (or `tuning`) makes one, and reads the
usage meters before the request and a minute after the run settles.
Pinned and created run ids are kept per environment in the git-ignored
`.artifacts/export-e2e/state-<env>.json`, so a rerun reuses them and never
makes duplicates.

Each attempt writes to `.artifacts/<attempt>/`: `report.md`, `summary.json`, and
per fixture the study page's screenshots, Platform's files with a picture of each
PDF's page 1, and the raw observation. The command exits 1 when a check fails.
