# AP03 failure triage

DEV evidence from December 7, 2026. Status: open. The notebook records the
observed runs, and this triage describes the boundaries to verify before a
fix is selected.

## Observed outcomes

| Attempt | Execution | Saved API answer | Observed failure |
| --- | --- | --- | --- |
| Brief, JSON, performance table, trade-count table | Backtest completed and its dashboard opened | Unavailable | Platform returned `INVALID_STATE` during answer delivery. |
| Brief and JSON | Backtest completed and its dashboard opened | Unavailable | The same answer-delivery failure. |
| JSON and performance table | No backtest admitted | Unavailable | One-shot research returned `CLARIFICATION_REQUIRED` and said the outputs needed a report over the saved backtest. |
| Live follow-up requesting all four parts over the first saved run | The original run remained available. No report admitted. | Unavailable | EpochAI rejected the unselected source. The public result was a generic `EXECUTION_FAILED` 500. |

The live follow-up used the exact completed source and the four original
output declarations. The saved-input catalogue listed account, benchmark,
execution summary, and round-trip tables. A read-only SQL check returned
26 round-trip rows, including one with a residual position. The 25 flattened
rows agree with the dashboard's closed-trade count. A report must preserve
the realized-close rule, including the treatment of security dispositions.
Counting every row or every non-null close date would overcount this fixture.

## 1. Required API parts go missing after a completed backtest

**Expected.** AP03 delivers the previously accepted part names, types,
order, and schemas as one saved answer. A completed dashboard becomes
available independently of answer delivery.

**Observed.** Both strategy definitions authored standard backtests with no
API response declarations. Native accepted them, completed the numerical
work, and recorded dashboard outputs without a saved response ID or
version. Platform's linked-operation check recorded the output failure.
The AP02 control used the same lifecycle and recorded a saved answer with
its declared response parts.

**Boundary to review.** Native admission allows standard strategy outputs.
The public research request requires declared parts, some of which depend
on finalized backtest data. The first linked run becomes the answer owner
under the current contract. Review the proposed intermediate-backtest and
final-report ownership together across EpochAI, Backend, and Platform.

**Closure evidence.** A live AP03 request has one accepted backtest and its
report over that exact generation. The dashboard opens. All four parts
are published once in the requested order. The original calculation and
typed result remain readable after temporary conversation cleanup. A failure
between those stages keeps the dashboard and resumes the report or
publication using the retained backtest.

## 2. A complete request falls into clarification instead of report planning

**Expected.** A complete, supported request can plan a backtest and a report.
Any unavailable capability should produce precise guidance.

**Observed.** The JSON-plus-table variant identified the needed post-run
report and stopped before admission. It returned a one-shot clarification
with no pending interactive question. The test supplied the strategy,
period, data basis, execution timing, and output contract.

**Boundary to review.** Confirm whether the first-stage planner can represent
a report dependency for one-shot research. Keep true missing-input questions
distinct from capability or orchestration limits. Treat this as distinct
from output delivery because the strategy never ran.

**Closure evidence.** Run the same complete JSON-plus-table intent and a
genuinely underspecified AP recovery request. The supported comparison
completes its declared parts. The incomplete request retains actionable
clarification and starts no backtest.

## 3. A fresh API request cannot select the retained backtest through prose

**Expected.** The caller supplies an authorized, typed saved-execution
attachment. The report binds the exact completed generation and reuses it.

**Observed.** The API accepted the live follow-up. Its only source selection
was an execution ID in request text. The resource-plan middleware rejected
saved-input inspection because the execution had not been selected or
attached to that conversation. Platform recorded neither a Native report
operation nor a replacement backtest.

**Boundary to review.** Keep the existing owner and attachment check. The
current public research path receives natural-language context and rejects
the prepared-execution fields for this workflow. Review a typed attachment
at admission that resolves the completed generation and supplies a verified
binding to the graph. The report's source ID should come from that binding.

**Closure evidence.** A fresh API or MCP conversation uses a typed reference
to an owned completed run, and a live report returns the requested parts
without rerunning the source. Foreign, incomplete, and unselected runs are
rejected before report admission.

## 4. An attachment refusal surfaces as an opaque execution error

**Expected.** An absent attachment produces an actionable API result that
identifies the correction. A forbidden or unavailable attachment is handled
without exposing resource details.

**Observed.** The graph checkpoint recorded “Select or attach this execution
before reading it in this thread.” The public response returned the generic
500 “The accepted native graph run failed.” A user reviewing the notebook
could not infer the supported correction from that response.

**Boundary to review.** At the resource-plan admission boundary, distinguish
a missing selection from a foreign, unavailable, or unexpected failure.
Carry validated caller-safe guidance through the existing typed result
and preserve private diagnostics for support.

**Closure evidence.** A request using a prose-only, owned ID stops before
execution and explains how to attach the run. Cross-owner cases do not
disclose ownership, existence, or private content. Unexpected engine errors
retain their server-failure semantics.

## 5. The temporary conversation outlives the terminal cleanup window

**Expected.** Terminal one-shot requests get a five-minute grace period
followed by deletion on the sweeper's next pass. The failure record and any
owned backtest remain readable.

**Observed.** The follow-up's temporary thread was still readable by its
owner 11.4 minutes after the terminal failure, beyond the documented grace
plus the five-minute sweep interval. The failure record and original
backtest both reopened successfully. The thread read did not expose its
stored TTL, so its actual eventual expiry remains unconfirmed.

**Boundary to review.** The cleanup hook runs after the agent. The attachment
exception was thrown from the after-model hook. Verify whether the exception
skipped terminal lifetime shortening. Separate verified terminal settlement
from success in the agent graph while preserving explicit retained
conversations and pending human input.

**Closure evidence.** Force an early graph failure on the normal one-shot
path. Verify the thread disappears after the grace and sweep window, and
reopen the same failure record and any retained result. Run successful,
interactive, and retained-key controls.

## Release acceptance

Use the existing immutable backtests for report verification. Test the
current failure and the proposed path locally, then run AP01, AP02, and the
three AP03 output combinations through live API notebooks. Verify the
corresponding saved-result reads through MCP, dashboard routing, exact source
and answer revisions, temporary conversation cleanup, and preserved answers
after cleanup. Closed-trade counts must match the realized-trade basis.

The earlier local fixture results cover contract and commit behavior. Live
results above exercise the current service. The unified publisher, typed
attachment path, and actionable failure mapping remain implementation
work. Record the evidence and rerun acceptance before selecting a release.

## DEV cutover preflight

The natural AP03 replay passed on the isolated candidate. One API request ran
one AAPL backtest and one saved-result report. It published the JSON and table
in 2 minutes 15 seconds, with no clarification or failed progress step. The
same answer reopened after the temporary conversation expired. The
[notebook](../../notebooks/api-playground/AP03-mixed-outputs.ipynb) records the
exact request and the saved results.

The first cutover preflight checked whether DEV’s existing answer links could be kept. A complete
read-only listing scanned 6,495 legacy answers. Of those, 49 reference an
execution whose job index or sealed output revision is missing, including 34
answers with table references. Strongly consistent reads confirmed 44 missing
execution index entries. Thirty-three source records lack a sealed revision
and have no retained snapshot at the expected object prefix. The new publisher
requires these facts to reopen the same history. The local importer also has
no DEV S3 application mode. Its in-memory rehearsal imported and reopened
all six retained answers that have no Native relation dependency. The live
answer store stayed unchanged. The legacy inventory increased during verification, so final
migration also needs a verified drain of the old writer.

The Native package check and the Platform check passed. The wider SDK tests
still include failing pre-cutover answer and lifecycle cases. DEV remains on
Native RC140 until the paired release completes.
[AP04](../../notebooks/api-playground/AP04-sp500-liquidity-screen.ipynb) is
prepared and awaits its DEV run after deployment.


The review branches are staged. Native packaging, Platform checks, and the
shared SDK contract and TypeScript checks passed in CI. Focused local checks
passed for EpochAI (124), SDK paging and research (131), Portal retained
reports (7), and the infrastructure environment and firewall (175). The
infrastructure change keeps the publisher credential on the coordinator and
preserves the Markets Batch worker's existing secret set.
[Native](https://github.com/EPOCHDevs/EpochBackend/pull/1014) ·
[Platform](https://github.com/EPOCHDevs/EpochPlatform/pull/132) ·
[SDK](https://github.com/EPOCHDevs/EpochSDK/pull/96) ·
[Portal](https://github.com/EPOCHDevs/EpochClientPortal/pull/440) ·
[Infrastructure](https://github.com/EPOCHDevs/epoch-terraform/pull/378)


The owner confirmed that DEV can start with a fresh answer store. The old data
stays in storage, and shared DEV will retire the existing answer links at
cutover. The history findings above are evidence from the original preflight.

The shared SDK passed 884 Python and 104 JavaScript tests against the generated
Native preview packages. The verified Platform change set is staged
alongside the exact Native and Agent releases. The post-deployment sequence is
one natural AP03 replay, then the AP04 screen and subsequent notebooks.
[SDK conformance](https://github.com/EPOCHDevs/EpochSDK/pull/97) ·
[RC141 release build](https://github.com/EPOCHDevs/EpochBackend/actions/runs/47999736660)

## DEV cutover and replay

Backend RC141, Platform, and EpochAI were aligned on the same published reference. The Portal build completed. The first Backend deployment used the image-promotion role, which lacked permission to update the IAM policies supplied by the reviewed infrastructure change. The standard DEV CloudFormation execution role restored the stack and applied the scoped change successfully. The seven-point SPY smoke check passed before the Agent switch.

The natural API replay completed in 2 minutes 59 seconds. It used one AAPL backtest and one report. The version 1 answer and table reopened after automatic thread cleanup. API and MCP returned the same published contents. An undeclared table returned `400 INVALID_REQUEST` with actionable guidance, and a missing answer version returned `404`. The dashboard opened in DEV after the Portal build.

The performance figures agree across the two outputs. The trade count did not pass. The API report returned `0`, and the retained Native ledger and dashboard show 25 realized closes and one open position. The saved report selects `Round_trips.Status` and counts rows where `lower(status) = 'closed'`. The stored status is the trade outcome, such as `WIN` or `LOSS`. The close datetime can be a terminal mark on an open position. The zero was calculated by the report, and the publisher delivered that calculation as authored.

Use the realized-close definition from the Native trade ledger for retained reports. A targeted replay should use the same backtest and check that the typed answer agrees with the ledger for ordinary closes, a residual open position, and dispositions. The scenario’s original answer remains accessible for comparison.
