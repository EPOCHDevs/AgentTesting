# Native-to-Platform route parity

Capture the same read from Native and Platform, then compare the saved results
offline. From the AgentTesting checkout, run `python -m tools.route_parity` with a
local case manifest. The comparator uses Python's standard library and reads the
files named in the manifest. A notebook can invoke the same module and display
its JSON report.

## Capture an approved pair

Choose the environment, Native baseline and Platform candidate versions, and an
owned execution whose accepted generation both handlers can read. Record the
execution ID and exact accepted generation alongside the captures. Verify from
authoritative run metadata that both requests used that generation. A matching
execution ID alone does not establish that both requests read the same data.
Verify that the origins reach different handlers. A shared front door can route
both requests to Native.

For each pair use the same request path, query and caller permissions. Use a
pre-created private curl header file for each origin. Those files and the output
directory must be readable only by the operator. Keep captures and manifests
outside tracked directories. The example uses caller-supplied origins and header
files, and is for an explicitly authorized read. Use only the exact approved
Native and Platform origins. Stop if either origin or its routing is uncertain.
Use HTTPS for hosted origins.

```bash
(
  set -eu
  umask 077
  : "${PARITY_NATIVE_ORIGIN:?Set the verified Native origin}"
  : "${PARITY_PLATFORM_ORIGIN:?Set the verified Platform origin}"
  : "${PARITY_NATIVE_HEADERS:?Set the private Native curl header file}"
  : "${PARITY_PLATFORM_HEADERS:?Set the private Platform curl header file}"
  : "${PARITY_EXECUTION_ID:?Set the accepted execution ID as a URL path segment}"
  parity_capture=$(mktemp -d "${TMPDIR:-/tmp}/epoch-route-parity.XXXXXXXX")
  parity_route="/api/v1/studies/executions/${PARITY_EXECUTION_ID}/orders?page=1"

  curl --disable --silent --show-error --max-time 30 --request GET \
    --header @"$PARITY_NATIVE_HEADERS" \
    --header 'Accept-Encoding: identity' \
    --output "$parity_capture/native.json" --write-out '%{http_code}\n' \
    "${PARITY_NATIVE_ORIGIN%/}$parity_route" > "$parity_capture/native.status"
  curl --disable --silent --show-error --max-time 30 --request GET \
    --header @"$PARITY_PLATFORM_HEADERS" \
    --header 'Accept-Encoding: identity' \
    --output "$parity_capture/platform.json" --write-out '%{http_code}\n' \
    "${PARITY_PLATFORM_ORIGIN%/}$parity_route" > "$parity_capture/platform.status"

  printf 'Private capture directory: %s\n' "$parity_capture"
)
```

The example retains non-success HTTP responses for comparison. A curl transport
failure is missing or invalid evidence. Review it privately before reusing a capture.
If a route requires exact bytes and an ETag, add `--dump-header` with a private output
path to each capture. Put only the relevant header values in the manifest. Keep
authorization headers, cookies and full header dumps out of the manifest and report.

## Compare saved responses

Save a local JSON manifest near the captures. Each `body` and `status_file` path
is relative to that manifest's directory unless absolute. For each side specify
either an integer `status` or a `status_file` containing the saved HTTP status.

```json
{
  "cases": [
    {
      "id": "orders-page-one",
      "comparison": "json",
      "baseline": {"body": "native.json", "status_file": "native.status"},
      "candidate": {"body": "platform.json", "status_file": "platform.status"}
    }
  ]
}
```

```bash
python -m tools.route_parity /absolute/private/path/to/manifest.json
```

Choose `comparison: "json"` for parsed response fields and values. Object property
order and whitespace can differ. Array order is part of the comparison, including
the result of a requested sort and page. The tool compares status codes in both
modes. For routes that promise byte-level identity, choose `comparison: "bytes"`,
set `compare_headers` to a list such as `["etag"]`, and supply the captured
`headers` object on each side with the exact ETag, including its quotes.

The report gives each case's outcome and a diagnostic code. It does not emit paths,
response bodies, status values or header values. An exit code of zero means all
cases passed. A mismatch, blocked evidence or invalid input gives a nonzero code.
JSON mode compares all fields by default. For an error case with a generated
timestamp, set `"ignore_json_fields": ["timestamp"]` on that case only. Both
JSON bodies must be objects containing that top-level field. The option is available only
in JSON mode. Preserve the raw captures. The same comparison still checks
the HTTP status and all other error fields.

## Completed-run acceptance

Add one case for each route and condition using the method, query, owner and
generation verified at capture time. Use unique case IDs that describe the operation
without embedding an owner ID, token, execution ID or raw data.

| GET path under `/api/v1/studies/executions/{id}` | Compare |
| --- | --- |
| `/analytics/metadata` | Status and parsed asset information, contract roots and chart metadata |
| `/orders` | Status, ordered rows, page and total pages under the same sort and page request |
| `/positions` | The same table contract using the accepted positions artifact |

Cover an accepted owned run, terminal empty data, an unfinished or late publication,
a wrong owner and corrupt or unavailable storage. Run corrupt and unavailable cases
against controlled test evidence. Record verified cases separately from missing
evidence. For a new variant, add a case with fresh capture files and its exact
expectation. Keep the original evidence when retrying.

Platform [PR #135](https://github.com/EPOCHDevs/EpochPlatform/pull/135) compared 90
rows from a retained Native orders response using Arrow reconstructed from that
response. It also checked original Native orders and positions Arrow files and
retained chart metadata offline. These checks support the read implementation.
Acceptance still needs the paired Native and Platform HTTP responses and original
artifacts from the same accepted generation.
