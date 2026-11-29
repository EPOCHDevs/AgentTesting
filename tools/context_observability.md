# Context timing report

Run from the AgentTesting repository. Python's standard library is sufficient.
The tool reads only the capture files supplied on the command line. It does not
contact services, run studies, fetch artifacts, obtain credentials or call models.

```bash
python3 -m tools.context_observability \
  --input /absolute/path/gds.jsonl \
  --input /absolute/path/platform.jsonl \
  --input /absolute/path/browser.json \
  --work-id gds_context_example \
  --json-output /absolute/path/new-report.json
```

Choose one lookup: `--work-id`, `--execution-id`, `--interaction-id`,
`--result-id`, `--run-id` or `--request-id`. Use `--format json` for JSON on
stdout; the default is a readable table. An existing output file is never
overwritten. Exit 2 means that a capture is missing, invalid, oversized,
conflicting or does not contain the requested ID.

Inputs are JSON, JSONL or existing Backend text logs, at most 32 files and 16 MiB
combined. Each file is limited to 50,000 entries. Pass explicit bounded captures,
not whole log archives. Duplicate input paths are refused. Original captures are
unchanged. A browser export's `dropped` count is retained as a coverage gap.

## Record format and service joins

[context_phase_v1.schema.json](context_phase_v1.schema.json) describes the small
record emitted by the service instrumentation. A record may be flat or nested
under `context_phase` in an existing structured logger. The report drops unknown
fields, rejects invalid known fields and replaces unfamiliar error codes with
`UNRECOGNIZED_CODE`. Emitters must use fixed internal codes and never include
owners, prompts, content, raw exceptions, signed URLs or credentials.

| Producer | Existing identities used |
| --- | --- |
| Portal | A new interaction ID for each explicit selection/reopen; joins existing work, execution and result IDs from delivery |
| GDS | Existing work ID, Native execution ID and saved result ID |
| Platform | Existing execution/category and result IDs at retention/publication |
| Backend | Execution ID in existing mirror and publication-handoff measurements |
| AI | Execution ID and request ID in exported trace metadata; provider run ID |

Joins use both the field name and its exact value. A work lookup can show several
browser interactions sharing one execution. An interaction lookup keeps its own
browser wait while including shared server evidence. A shared execution never
overrides a different explicit work ID. Ambiguous context mappings are refused.
No new trace headers or cross-service ID propagation are required.

The browser reports `uncached_selection`, `joined_known_work` or `retained_reopen`
only when the captured fixed code supports it. An uncached browser selection
does not prove a fresh server invocation. Missing classification is `unknown`.

Known environments and source revisions must agree within the selected evidence.
Mixed environments or multiple known revisions of one service are refused.
Unknown revision/environment stays unknown. Legacy captures may use explicit
`--environment local` and `--revision backend=EXACT_SOURCE` declarations; those
flags must describe the captured runtime, not today's checkout. GDS's retained
`VerifiedRuntime` event supplies its captured revision when available.

## Reading the result

- A milestone is a point on a process clock. Its elapsed timestamp is not the
  duration of the phase named by that milestone.
- A span measures one existing operation. Started spans without a terminal
  observation remain pending. A finished HTTP 425 read remains in the report but
  is not an operation still running; the surrounding polling window records
  the ongoing wait.
- Same-clock milestone differences are measured durations. Cross-service wall
  differences are approximate and are shown separately. Multiple candidate
  producer observations leave the browser interval unknown rather than guessing
  the nearest one.
- GDS content observation, browser text/chart frames, Platform retention and GDS
  publication are distinct. Producer readiness is unknown unless a captured
  event proves it. A descriptor read alone does not establish browser display.
- Browser frames cover observed components. They do not prove a complete set of
  initially visible components or the physical screen's display time. Charts
  observed offscreen remain deferred, separate from failures and pending saves.
  `text.frame` can describe metrics or markdown; its component ID identifies
  which appeared. An interaction interval uses the first captured matching
  component, not completion of all required prose. Individual frames remain in
  the records and content-to-browser intervals.
- Failures and original attempts remain visible after a later success. The
  unique invocation acknowledgement count deduplicates observed GDS execution
  IDs; incomplete logs cannot prove every invocation was captured.
- Spans and polling windows can overlap. The report never adds their durations
  as serial work. `delivery.decode` includes existing acceptance/validation
  work, which can await reads; it is not a pure JSON parsing or CPU measurement.
- Missing internal phases, browser capture and runtime identities are unknown,
  never zero. A source field in the report points to the explicit input file and
  entry/line and the input's SHA-256. Retain the original files alongside the report.

When old GDS lifecycle logs and new phase records both describe content readiness,
the new record supplies the browser interval. Both original observations remain
visible. Multiple new producer candidates leave that interval unknown.

Existing Backend logs provide mirror queue/admission/finalize-upload and
publication begin/upload/accept durations, without a trustworthy timeline
position. Existing AI trace exports provide wall intervals, not pure inference
or numerical compute time. These adapters do not fetch additional evidence.

## Retained slow-context example

The saved LOCAL NVDA capture from source `6d48a4bf` gives:

| Interval | Measured time |
| --- | ---: |
| Accepted → GDS observed content | 22.721 s |
| GDS observed content → retained | 50.258 s |
| Retained → published | 2.296 s |

The old capture has no internal Platform retention timings or exact browser
frames. The report identifies the 50.258 s interval and leaves its internal cause
unknown. This is retained evidence, not a fresh benchmark or a DEV112 result.

## Verification

```bash
python3 -m unittest discover -s tests -p test_context_observability.py -v
```

These offline tests forbid socket connections. Service component tests separately
exercise real instrumented paths with fixtures, held retention and injected
failures. Fixture records check parser compatibility, not live latency or
full-stack E2E. Capture the next separately authorized bounded selection/reopen
on a coherent instrumented stack before claiming a runtime performance result.
