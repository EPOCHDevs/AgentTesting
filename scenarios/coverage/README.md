# Product acceptance: one process

**Review:** open the campaign's `reports/dashboard.html`. It shows scenarios,
agent folders, three assessment bars and related error reports. It is an offline
snapshot, regenerated after each ledger update. Reload the view to see updates.
`report` also refreshes it without starting services or model work.

**Definitions:** [catalog.json](catalog.json) is the single source for **79
journeys, 11 workstreams, 36 checks and 38 assignment slots**. Old results are not
imported. Detailed conditions appear under each dashboard row. Old scenario IDs
are provenance only; they do not grant passing coverage for untested variants.

Future-feature scenarios live in [the pending registry](../pending/index.json).
They are excluded from active campaigns and stay pending their linked issues.

## Core Study and Strategy release check

Start with the everyday path on the signed-in Portal. Use two small, owned SPY
fixtures and reuse their published results for the rest of this pass.

| Case | What the user does | Evidence to retain |
| --- | --- | --- |
| PL01 | Start a Chat and build a regular Study | Exact definition and completed execution, published chart and table, and sampled values visible in the browser |
| PL04 | Start a Chat and build a Strategy | Exact backtest and published default dashboard, including typed asset charts and Trades where populated |
| PL03 | Change Period and a calculation setting from Study Run options | One new execution with both changes, a loaded dashboard for that run, and the earlier result still selectable |
| PL05 | Change an entry threshold from Strategy Run options | One new backtest with the same definition and other settings, its published result and Trades open, and both runs in history |
| RS05 | Save each result to Space and find it again | Correct resource tab, result identity, period and usable Run options on a fresh visit, with zero new executions |
| CV05 | Ask about one displayed value in ordinary Chat | Answer tied to the selected result, with the same dashboard and execution count afterward |

For PL03, a declared return threshold that changes a reported count is a useful
fixture alongside the execution Period. Check a value affected by each change.
For PL04 and PL05, keep a Strategy that takes positions and closes trades. A
successful empty backtest would leave the asset-labeled charts unexercised.
Record Study and Strategy separately wherever both are required.

Capture the Portal, AI, Platform, Native and reference revisions for this pass.
The first two cases must create fresh results on that target. An older result,
a controlled publication replay or a completed execution without usable outputs
does not establish this pass. Record the binding and publication identities
that match the result actually displayed.

Use the same retained outputs for the next common checks. PL02 covers a small
edit in place, RS02 covers a historical deep link, RS01 covers downloading the
result, and DT01 covers starting from the asset or event already on the page.
Run these before expanding into stress, failure injection or unusual datasets.

Create a new campaign for the target release. This only freezes the case set.

```bash
.venv/bin/python -m tools.campaign init core-study-strategy-dev --env dev \
  --case PL01 --case PL04 --case PL03 --case PL05 --case RS05 --case CV05
.venv/bin/python -m tools.campaign handoff core-study-strategy-dev --agent journey-plan --case PL01
```

Use a unique campaign ID for each run. The existing target, account, budget and
review requirements apply before submitting work.

## Conversation deletion with linked work

CV06 starts from the Chat sidebar's confirmation dialog. Use a disposable Chat
with a linked Study or Strategy and an independently saved Space copy. Check
that the dialog gives a direct way to review the affected work, including when
the scope check is blocked. Close or return and verify the scope again. Verify
confirmed deletion only on the disposable fixture, then reopen the saved copy.
Repeat with a full recent list and a collapsed group. Verify that the sidebar
keeps the same visible neighborhood while the deletion is reconciled. Record
which IDs, group membership and expansion states changed across the refresh.

## Cloud-only expectations

RS01's `cloud_only_expectations` flag covers PDF, Markdown and HTML study exports.
Run those download checks against a deployed cloud API and a cloud-published run
with saved outputs. A local Portal connected to that API is eligible. Against a
local Backend (`local`/`local-up`), verify that Export is disabled and exclude the
three download checks; continue checking the result table and chart locally.
Do not count those exclusions as export passes or local regressions. Export
failures must show an error, with no browser-print fallback. Existing campaigns
keep their frozen catalogues and evidence: record this owner-approved environment
boundary in the next plan/review rather than rewriting historical results.

## API Playground, cURL and Python notebooks

The **AP** family, owned by `journey-api`, covers the Playground and its copied
examples. Definitions and expected outcomes remain in `catalog.json`; this is
the execution protocol, not a second results ledger. Existing campaign snapshots
keep their frozen case sets. Start a new campaign to select AP01–AP08.

For each AP case, freeze the same intended request, context, output declarations
and fixture for **Playground**, **generated cURL**, and **generated Python in a
real notebook kernel**. Record the outcome for each surface separately; one
working client cannot pass all three. Freeze exact origins, Portal/API/SDK/native
revisions, Python/kernel/import identities and the authorized budget first.
Distinct intentional submissions normally have distinct operation IDs; compare
contract semantics and pinned values rather than IDs or model wording.

Run the copied example, rather than a hand-written equivalent. The notebook
must retain executed cell inputs, outputs, execution order, package versions and
the exact research/answer/version references. A code preview, import-only check
or unexecuted `.ipynb` does not pass. Record any setup, supported local-origin
binding or returned-ID placeholder substitution; repairing imports, API calls or
request semantics to get a green run is a finding against the copied example.
Splitting documented Ask/Run/Read blocks into cells is allowed. Separate read
cells may inspect the retained typed error, schema and all pinned result rows.

Retain redacted cURL request/response and event captures, the executed notebook,
browser interactions and screenshots, independent result calculations and native
admission/effect counts as appropriate. Keep keys/tokens out of source, notebook
outputs and shared reports. Re-executing a create cell or **Run All** can create
new paid work; it is not a read-only reconnect. Only a declared supported fixed
idempotency key may establish replay. Other criterion reviewers reuse the case
lead's evidence instead of submitting their own duplicate runs.

The public Playground is currently gated. `/dev/api-playground` and
`?failure=clarification` are labelled simulations: they can establish controlled
rendering/actions, never live API, discovery, notebook or native completion. The
one-shot migration also requires compatible Backend, Platform, SDK and AI
targets. Record missing readiness as blocked; do not enable the feature, replace
the default stack, or mark the migration accepted from this scenario addition.
Retain the observed phone-width shell clipping as a UI gap until verified fixed.
Discovery-disable controls remain future work under ENG-3188.

Creating a campaign is offline and does not run these cases:

```bash
.venv/bin/python -m tools.campaign init api-playground-local-20261123 --env local-up \
  --case AP01 --case AP02 --case AP03 --case AP04 \
  --case AP05 --case AP06 --case AP07 --case AP08
.venv/bin/python -m tools.campaign handoff api-playground-local-20261123 --agent journey-api --case AP01
```

Use a new campaign ID if that one exists. Readiness/account gates, a frozen plan,
explicit fixture/budget authority and independent review still apply.

## MCP workflow and response shapes

**MC01–MC14**, owned by `journey-mcp`, cover useful tasks, interaction/output
shapes and failure boundaries. Use a few small owned fixtures with existing
independent numerical oracles. RE/RB retain broad research-method and strategy
coverage; MCP acceptance must still check the actual returned values and claims.

Run the selected shape variants through three separate drivers:

| Driver | Evidence it establishes |
| --- | --- |
| Protocol harness | Actual MCP initialize/list/call behavior, argument/response schemas, forwarding and controlled boundary failures |
| Claude Code | A fresh installed client can choose the tools, obtain real human decisions and complete or explain the task |
| Codex | The equivalent fresh-client journey, with its own tool calls, decisions and result interpretation |

Keep separate campaigns per driver so a later protocol or host pass cannot hide
another driver's failure. Freeze `driver`, client and model versions/settings,
actual MCP endpoint, server/build identity, tool-manifest digest, fixture,
representative variants and budgets in each attempt's plan/evidence. Do not run
an exhaustive cross-product by default. Declare the required representative
variants before execution; an untested variant does not inherit a pass.

For real client acceptance, use short natural goals without supplying the tool
sequence or hidden oracle. Let genuine questions determine the next human reply.
Retain the raw question/choice and actual human answer; choosing a recommendation
on the user's behalf does not pass. Scripted protocol fixtures are labelled as
such and cannot establish this client behavior. Judge requested output and
side effects, rather than identical model wording or one prescribed call order.

Retain credential-redacted MCP calls/results, research/question/execution and
response/version references, complete table pages, observed human interactions,
bounded polling/retry/effect counts, timing and measured usage. Record unknown
costs and partial/truncated output explicitly. Use `deployed_journey` for actual
installed-client acceptance on a verified deployed target, with evidence of the
real client interaction. A CLI transcript is not a browser screenshot;
protocol-only attempts concretely exclude human UI checks and never pass them
from tool JSON. Genuine UI evidence and independent review remain required for
the corresponding claims.

Distinguish transport/JSON-RPC errors, MCP `isError`, asynchronous
`research.status`, native execution and required-output delivery. A successful
tool response can contain failed research. Usage-limit refusals must not trigger
retry loops or credential switching. Read/poll calls and embedded instructions
inside returned source data cannot grant authority to start new work.

At authoring, both installed `epoch-dev` registrations selected the hosted dev
server. Capture the actual endpoint again at readiness: a local client does not
prove a local service target, and a dev name does not prove the latest code is
deployed. New one-shot/mode-boundary acceptance requires the compatible service
release described in AP07. This catalogue addition deploys nothing and claims no
new live MCP acceptance.

The current `tools.agent_testing ask/answer` path talks to the conversation
service, bypassing MCP. It can support evidence collection where appropriate;
it must not be presented as the MCP driver. These are scenario definitions, not
an implemented MCP orchestration runner. Drive the declared real client/harness
and attach its evidence to the campaign ledger.

An offline example selecting a small first slice for each driver:

```bash
for driver in protocol claude codex; do
  .venv/bin/python -m tools.campaign init "mcp-dev-${driver}-20261124" --env dev \
    --case MC01 --case MC02 --case MC03 --case MC04 --case MC05 --case MC11
done
.venv/bin/python -m tools.campaign handoff mcp-dev-codex-20261124 --agent journey-mcp --case MC03
```

Use new campaign IDs when needed. The commands only define work: target/account
readiness, exact shape selection, actual session bindings and an authorized
call/time/cost budget precede any client invocation or paid research.

## Futures data and rolls

**FU01–FU22**, owned by `journey-futures`, cover which futures source the agent
chooses, how it handles rolls and how it states expiry limits, at daily and
intraday resolution. They test the rule in EpochBackend's planning guide and
source metadata (ENG-3326, EpochBackend#980) and EpochAI#1147 and #1155:

- The vendor's continuous series is the default. Its roll dates and the contract
  it holds on each bar are authoritative.
- Each input of the continuous series is a choice the proposal, the brief and
  the answer state: which contract (most active, the default; nearest to
  expiry, with its day count; or first of month), which position along the
  curve, and which prices (real or adjusted). "Front month" names none of
  them; where the rule changes the result, the agent offers both. The author
  builds what the brief states.
- A roll is the bar where the series changes contract. It is read from the
  contract symbol and is known on that bar, not before.
- Epoch has no expiry or last-trading dates. In a series that rolls at
  expiration, the bar before each roll is that contract's last bar; it needs no
  outside confirmation. The current contract's expiry comes only from a cited
  published page, or is stated as unknown. A cited third-party page is
  acceptable (owner, 3 December 2026).
- A held position's daily change comes from the difference-adjusted series on
  every bar. A roll bar is never differenced on unadjusted prices, set to zero
  or dropped.
- Dated contracts are the last resort: a named delivery month, or one contract
  kept through an event, when the continuous legs cannot answer and the user
  asks or agrees. The brief then says dated contracts.
- Typed contract lists, computed expiry or roll dates, generated calendar days
  and assumed values for missing observations always fail the case.
- A day whose signal input has no row carries the last observed state and is
  listed. It never removes the month or year around it.

Check the study source, not only the answer: which series it loads, its roll
options, and whether any contract, date or day was written by hand. FU02 has a
witness in `../user-witnesses/vix-futures-hedge-20261202.json`; FU13 reuses the
CPI witness.

Start a first round with the P1 cases:

```bash
.venv/bin/python -m tools.campaign init futures-local-20261202 --env local-up \
  --case FU01 --case FU02 --case FU03 --case FU04 \
  --case FU07 --case FU08 --case FU13 --case FU14 --case FU17 \
  --case FU21 --case FU22
.venv/bin/python -m tools.campaign handoff futures-local-20261202 --agent journey-futures --case FU02
```

Creating a campaign is offline. Running the cases makes paid model calls and
needs an authorized budget; the target stack must include EpochBackend#980 and
EpochAI#1155.

Rounds on 2 and 3 December 2026, on the local stack (campaign
`futures-local-20261202`, a local ledger):

- First round, EpochBackend#974 and EpochAI#1149: nine of the eleven P1 cases
  behaved as intended. FU02 set the hedge's change to zero on roll bars and
  counted its carried days without listing them. FU07 asked for exchange
  records instead of the vendor's expiration roll until told to use it.
- Second round, with EpochBackend#975 and EpochAI#1151 added: FU02 and FU07
  pass unprompted. FU02 reads the hedge's change from the difference-adjusted
  series and lists the seven carried days by date. FU07 ends each of 72
  contracts on the bar before the vendor's roll.
- Third round, 3 December, on EpochBackend c8d320ee99 and EpochAI#1153 (the
  agent's own futures rules removed): seven of eleven passed. FU01 reported the
  unadjusted $13.98 difference across a roll. FU03 and FU14 loaded dated
  contracts nobody asked for. FU07 typed 72 dated contracts, and the cache
  refused VIF24 because a named contract was requested past its last bar.
  FU01 and FU03 passed on a retry. The supervisor never saw the continuous
  series' choices, and the author was told the construction was its own.
- Fourth round, 3 December, with EpochBackend#980 and EpochAI#1155: every
  proposal names the contract rule, position and prices. Only FU04, which
  names delivery months, loads dated contracts, and they load. FU07 uses the
  nearest-to-expiry series with 0 days at positions 1 and 2. FU14 reads its
  first hours from the continuous series. All ten studies validated on the
  first `update_study` and completed in one execution. Three cases fail on what
  the final answer says: FU01 leaves the $12.72 figure to the dashboard, FU13
  does not say whether any release was left out of its 80, and FU14 does not
  restate the midnight UTC switch.

Passing verdicts await an independent reviewer. In the first two rounds, two
attempts ended on defects outside futures: a model-provider overload with no
retry, and a catalogue 404 after the model mistyped a search session id.

## Revenue segments

**RE09** and **RE10** use FMP's two reported revenue segment relations,
`revenue_geographic_segmentation` and `revenue_product_segmentation`, for the
work analysts do with them: comparing peers' exposure to one region, and
decomposing one company's growth by product line and by region.

FMP's segment coverage on 3 December 2026, from direct requests:

- Apple: product and geographic segments, quarterly and annual.
- NVIDIA, Qualcomm, Broadcom and Texas Instruments: quarterly and annual
  geographic segments. AMD, Intel and Micron: annual only; their quarterly
  geographic requests return no rows. That is the empty optional source that
  stopped the DEV Financials rollout (ENG-3345, EpochBackend#981).
- The labels carry traps: "TAIWAN, PROVINCE OF CHINA" is Taiwan; Broadcom
  reports only Americas, Asia Pacific and EMEA; Intel's latest years have no
  China line; Qualcomm's annual segments stop at fiscal 2023; Micron reports
  Hong Kong separately.

Check the study source as well as the answer: which segment relations it
loads, at which period, whether an empty optional source compiles and is
reported, and whether any share is computed from a region the company does not
report. The target stack must include EpochBackend#981.

## The loop

1. Coordinator verifies the local stack and intended account/cleanup, then records
   the two readiness gates with evidence. Do not start scenarios before that.
2. Generate a handoff for each chosen agent/case. Bind its actual chat/session.
3. Case lead freezes the plan: exact target/design/fixture/budget and a target
   evidence mode or concrete exclusion for every check. It owns fixture writes.
4. Use the existing runner to ask, capture and report. Other criterion agents
   assess that same attempt; they do not relaunch it.
5. Agents record each check and any finding. A different actual reviewer records
   the verdict. Corrected work gets a new attempt; failed evidence stays visible.
6. Regenerate the dashboard/CSVs and review failures, blockers and handoffs.

## Commands

Run from `AgentTesting`.
All `tools.campaign` commands are offline. The existing runner retains its own
network/authorization rules; only its `ask` and `answer` initiate model runs.

```bash
.venv/bin/python -m tools.campaign init product-local-20261122 --env local-up
.venv/bin/python -m tools.campaign handoff product-local-20261122 --agent journey-results --case RS04
.venv/bin/python -m tools.campaign report product-local-20261122
```

`init` refuses to overwrite a campaign. Use a new campaign ID for a different
catalogue or environment; each campaign freezes the catalogue and its hash.
The generated handoff includes the claim, plan and report commands for that case.
Before any live work, the coordinator binds its session and records readiness:

```bash
.venv/bin/python -m tools.campaign claim product-local-20261122 --agent campaign-coordinator --thread ACTUAL_SESSION_ID
.venv/bin/python -m tools.campaign gate product-local-20261122 --agent campaign-coordinator --name target_ready --status ready --evidence TARGET_RECEIPT --note 'Exact local targets ready'
.venv/bin/python -m tools.campaign gate product-local-20261122 --agent campaign-coordinator --name account_ready --status ready --evidence CLEANUP_RECEIPT --note 'Verified intended account; cleanup complete'
```

For a check, retain the real runner report/capture, then record its observation:

```bash
.venv/bin/python -m tools.campaign record product-local-20261122 --agent ui-u12 --case RS04 --attempt ATTEMPT_ID --criterion U12 --status fail --level captured_browser --evidence EVIDENCE_FILE --note 'Observed behavior'
.venv/bin/python -m tools.campaign finding product-local-20261122 --agent ui-u12 --case RS04 --attempt ATTEMPT_ID --criterion U12 --key duplicate-reconnect --evidence EVIDENCE_FILE --note 'Expected X; observed Y'
```

Add `--issue ENG-1234` only for an actual linked issue. The tool does not create
issues or labels. Use `[case][criterion][agent_id]` in issue titles and preserve
reporter/session attribution. Match existing symptoms/contracts before filing a
duplicate. A shared key groups reports; it is not proof of a shared cause.

## Status and evidence

| Status | Meaning |
| --- | --- |
| not run / unassigned | No observation / no actual agent binding |
| running | Work or a declared check is in progress |
| blocked | A named prerequisite is missing |
| fail | An observed required check failed |
| awaiting review | Required checks pass; independent acceptance is pending |
| pass | All required checks plus current independent review pass |
| stale evidence | A referenced proof file changed or disappeared |
| not applicable | Explicit exclusion in the frozen plan, with a reason |

Research correctness, UI/UX and coordination are separate verdicts. No averaging.
Screenshots prove appearance, native receipts prove effects, and source CI proves
its tested scope. None automatically supplies the others. Unknown cost/effects
stay unknown. Vendor data/basis are authoritative; audit Epoch's use of them.

`agent_testing pull` preserves the previous and new collector views under
`.artifacts/<attempt>/collection-snapshots/`. Its returned `collection_snapshot`
manifest maps source names to immutable content objects. Use those object paths
when freezing review evidence; top-level thread, transcript, status and trace
files are current views and can change on another pull. Snapshotting cannot
recover files overwritten before this retention was introduced.

## Files and ownership

```text
scenarios/coverage/catalog.json       definitions only
campaigns/<campaign>/campaign.json   environment, selected cases, frozen hash
campaigns/<campaign>/catalog.json    immutable campaign snapshot
campaigns/<campaign>/agents/<id>/events.jsonl  that agent's append-only records
campaigns/<campaign>/reports/         generated dashboard, JSON, Markdown, CSVs
.artifacts/<attempt>/                existing runner's private captures/report
```

Each criterion has `agent_id`; case leads own the full attempt. One actual agent
may fill compatible slots. Independent review requires another actual session,
not a second label. Reassignment uses `claim --handoff 'reason'` and keeps old
bindings. Event logs are hash chained and briefly locked across concurrent writes.
Evidence files are referenced by path/hash; the dashboard never copies raw traces.

Keep credentials out of notes and published files. Controlled/scripted fixtures
must be labelled. Unsupported paths and historical limitations stay explicit.
The tracker does not deploy, mutate fixtures, cancel work or submit research.

## Natural conversation acceptance

Future human-facing acceptance uses short natural openings and replies, normally
one or two lines at a time. Let actual questions drive the next reply; keep
technical contracts, IDs and numeric oracles private unless the real human
supplied them. Do not insert arbitrary portfolio caps or other test thresholds
into the user's question; those require an established user mandate. Select
existing resources through ordinary product context where supported.
Earlier operator-directed diagnostics remain diagnostic evidence,
not natural-conversation acceptance. Real-user witnesses live separately under
`../user-witnesses/`; they do not alter a frozen campaign catalogue.
