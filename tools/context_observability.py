"""Read-only context phase report from explicit, bounded capture files.

No credentials, network clients, service control or execution APIs are used.
Unknown timings stay unknown. Raw log messages and unknown fields never enter
the report. Legacy adapters are deliberately narrow and labelled as such.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from collections import defaultdict, deque
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SERVICES = {"gds", "platform", "portal", "backend", "ai"}
ENVIRONMENTS = {"local", "dev", "qa", "prod", "unknown"}
OUTCOMES = {"started", "completed", "failed", "cancelled", "pending", "unavailable"}
IDS = ("interaction_id", "work_id", "execution_id", "result_id", "run_id", "request_id")
SAFE = re.compile(r"[A-Za-z0-9._:-]{1,160}\Z")
PHASE = re.compile(r"[a-z0-9][a-z0-9._-]{0,79}\Z")
CODE = re.compile(r"[A-Z][A-Z0-9_]{0,79}\Z")
KNOWN_CODES = set("""CONTENT_PENDING RETENTION_PENDING DELIVERY_READ_FAILED DELIVERY_DECODE_FAILED
BUNDLE_COMMIT_FAILED CONTEXT_FAILED CONTEXT_CANCELLED FINAL_UNAVAILABLE INVALID_CARRIER DIGEST_MISMATCH INVALID_JSON
HTTP_ERROR RECORD_CONFLICT RECORDS_UNAVAILABLE BLOB_UNAVAILABLE TIMEOUT ABORTED UNEXPECTED_ERROR
EXPLICIT_SELECTION SELECTION_UNCACHED JOINED_KNOWN_WORK REOPEN_RETAINED_RESULT SUPERSEDED CLOSED RUNNING
READ_FAILED CACHED_CONTEXT FINAL_CONTEXT RETAINED PUBLISHED PUBLICATION_FAILED VISIBLE_FRAME OFFSCREEN_DEFERRED
RENDERER_SIGNAL_UNAVAILABLE COMPONENT_FAILED SOURCE_BYTES_READY INLINE_COMPONENT ARTIFACT_READ_FAILED AI_RUN_FAILED""".split())
MAX_BYTES = 16 * 1024 * 1024
MAX_LINES = 50_000
MAX_INPUTS = 32
EXPECTED = {
    "producer.ready": "backend",
    "content_observed": "gds",
    "retention.outputs_wait": "platform",
    "retention.descriptor_read": "platform",
    "retention.artifact_read": "platform",
    "retention.blob_write": "platform",
    "retention.record_commit": "platform",
    "progress.frame": "portal",
    "text.frame": "portal",
    "chart.renderer_frame": "portal",
    "retained": "gds",
    "published": "gds",
}


class InvalidCapture(ValueError):
    """Only fixed diagnostics are returned; never attach a raw captured value."""


@dataclass(frozen=True)
class Record:
    data: dict[str, Any]
    source: str
    line: int
    origin: str = "context_phase_v1"
    capture_sha256: str | None = None

    @property
    def ids(self) -> set[tuple[str, str]]:
        return {(k, self.data[k]) for k in IDS if self.data.get(k)}

    @property
    def links(self) -> set[tuple[str, ...]]:
        links: set[tuple[str, ...]] = set(self.ids)
        if self.data.get("span_id") and self.data.get("clock_id"):
            links.add(("span_id", self.data["service"], self.data["clock_id"], self.data["span_id"]))
        return links


def safe(value: Any) -> bool:
    return isinstance(value, str) and SAFE.fullmatch(value) is not None


def number(value: Any) -> bool:
    try:
        return type(value) in (int, float) and math.isfinite(value) and value >= 0
    except OverflowError:
        return False


def timestamp(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.astimezone(UTC).isoformat() if dt.tzinfo is not None else None


def canonical(value: dict[str, Any], source: str, line: int) -> Record:
    if value.get("event") != "context_phase" or type(value.get("schema_version")) is not int or value.get("schema_version") != 1:
        raise InvalidCapture("UNSUPPORTED_PHASE_RECORD")
    if (not isinstance(value.get("service"), str) or value["service"] not in SERVICES
            or not isinstance(value.get("environment"), str) or value["environment"] not in ENVIRONMENTS
            or not isinstance(value.get("outcome"), str) or value["outcome"] not in OUTCOMES
            or not isinstance(value.get("kind"), str) or value["kind"] not in {"milestone", "span"}
            or not isinstance(value.get("phase"), str) or not PHASE.fullmatch(value["phase"])
            or type(value.get("attempt")) is not int or value["attempt"] < 1
            or timestamp(value.get("at")) is None):
        raise InvalidCapture("INVALID_PHASE_FIELDS")
    if "revision" not in value or (value["revision"] is not None and not safe(value["revision"])):
        raise InvalidCapture("INVALID_REVISION")
    out = {k: value[k] for k in ("event", "schema_version", "service", "environment", "phase", "outcome", "kind", "attempt")}
    out.update(at=timestamp(value["at"]), revision=value.get("revision"))
    for key in (*IDS, "clock_id", "span_id", "component_id", "execution_category"):
        if value.get(key) is not None:
            if not safe(value[key]):
                raise InvalidCapture("INVALID_SAFE_ID")
            out[key] = value[key]
    for key in ("mono_ms", "start_mono_ms", "end_mono_ms", "duration_ms"):
        if value.get(key) is not None:
            if not number(value[key]):
                raise InvalidCapture("INVALID_DURATION")
            out[key] = value[key]
    if any(k in out for k in ("mono_ms", "start_mono_ms", "end_mono_ms", "duration_ms")) and not out.get("clock_id"):
        raise InvalidCapture("MONOTONIC_CLOCK_UNIDENTIFIED")
    if out["kind"] == "milestone" and any(k in out for k in ("duration_ms", "start_mono_ms", "end_mono_ms")):
        raise InvalidCapture("MILESTONE_IS_NOT_A_DURATION")
    if out["kind"] == "span" and "mono_ms" in out:
        raise InvalidCapture("SPAN_IS_NOT_A_MILESTONE")
    if "start_mono_ms" in out and "end_mono_ms" in out:
        elapsed = out["end_mono_ms"] - out["start_mono_ms"]
        if elapsed < 0 or ("duration_ms" in out and abs(out["duration_ms"] - elapsed) > 1):
            raise InvalidCapture("INCONSISTENT_SPAN_CLOCK")
        out.setdefault("duration_ms", elapsed)
    if value.get("http_status") is not None:
        if type(value["http_status"]) is not int or not 100 <= value["http_status"] <= 599:
            raise InvalidCapture("INVALID_HTTP_STATUS")
        out["http_status"] = value["http_status"]
    if value.get("code") is not None:
        if not isinstance(value["code"], str) or not CODE.fullmatch(value["code"]):
            raise InvalidCapture("UNSAFE_ERROR_CODE")
        out["code"] = value["code"] if value["code"] in KNOWN_CODES else "UNRECOGNIZED_CODE"
    if value.get("adapter") is not None:
        if not isinstance(value["adapter"], str) or value["adapter"] not in {"local", "hosted"}:
            raise InvalidCapture("INVALID_ADAPTER")
        out["adapter"] = value["adapter"]
    if value.get("counts") is not None:
        if not isinstance(value["counts"], dict):
            raise InvalidCapture("INVALID_COUNTS")
        counts = {k: v for k, v in value["counts"].items() if k in {"polls", "retries", "files", "bytes"}}
        if any(type(v) is not int or v < 0 or v > 2**53 - 1 for v in counts.values()):
            raise InvalidCapture("INVALID_COUNTS")
        out["counts"] = counts
    return Record(out, source, line)


def legacy_gds(value: dict[str, Any], source: str, line: int, revision: str | None, environment: str) -> Record | None:
    if value.get("kind") != "mi-interactive" or not safe(value.get("workId")):
        return None
    if not isinstance(value.get("phase"), str):
        raise InvalidCapture("INVALID_LEGACY_PHASE")
    phase = {"final-content-ready": "content_observed"}.get(value["phase"], value["phase"])
    if phase not in {"accepted", "started", "invoked", "content_observed", "retained", "published", "failed", "unavailable"}:
        return None
    if not number(value.get("elapsedMs")) or timestamp(value.get("at")) is None:
        raise InvalidCapture("INVALID_LEGACY_LIFECYCLE")
    # elapsedMs has a work-local origin. It must never join another work's clock.
    clock = hashlib.sha256((source + ":" + value["workId"]).encode()).hexdigest()[:24]
    out = dict(service="gds", environment=environment, revision=revision, kind="milestone", phase=phase,
               outcome=phase if phase in {"failed", "unavailable"} else "completed", at=timestamp(value["at"]),
               attempt=None, work_id=value["workId"], mono_ms=value["elapsedMs"], clock_id="legacy-gds:" + clock)
    if value.get("executionId") is not None:
        if not safe(value["executionId"]):
            raise InvalidCapture("INVALID_LEGACY_EXECUTION_ID")
        out["execution_id"] = value["executionId"]
    return Record(out, source, line, "legacy_gds; attempt unreported")


MIRROR = re.compile(r"\[s3-jobstore\] mirror [^/\s]+/(?P<id>[A-Za-z0-9._:-]+) done in (?P<total>\d+) ms: queued (?P<queue>\d+) ms, admission (?P<admission>\d+) ms, finalize\+upload\+complete (?P<io>\d+) ms \(attempt (?P<attempt>\d+)\)")
HANDOFF = re.compile(r"\[s3-jobstore\] handoff [^/\s]+/(?P<id>[A-Za-z0-9._:-]+): begin (?P<begin>\d+) ms, upload (?P<upload>\d+) ms \((?P<sent>\d+) of (?P<files>\d+) files, (?P<bytes>\d+) bytes\), accept (?P<accept>\d+) ms")


def backend_line(text: str, source: str, line: int, revision: str | None, environment: str) -> list[Record]:
    match = MIRROR.search(text) or HANDOFF.search(text)
    if not match or not safe(match["id"]):
        return []
    values = match.groupdict()
    fields = {"total": "mirror.total", "queue": "mirror.queue", "admission": "mirror.admission", "io": "mirror.finalize_upload_complete"} if "total" in values else {"begin": "publication.begin", "upload": "publication.upload", "accept": "publication.accept"}
    # No clock/timestamp is invented for human-readable legacy logs.
    return [Record(dict(service="backend", environment=environment, revision=revision, kind="span", phase=phase,
                        outcome="completed", at=None, attempt=int(values["attempt"]) if values.get("attempt") else None,
                        execution_id=values["id"], duration_ms=int(values[key])), source, line,
                   "legacy_backend; position/overlap unmeasured") for key, phase in fields.items()]


def ai_run(value: dict[str, Any], source: str, line: int, revision: str | None, environment: str) -> Record | None:
    extra = value.get("extra") if isinstance(value.get("extra"), dict) else {}
    meta = value.get("metadata") or extra.get("metadata") or {}
    if not isinstance(meta, dict) or not any(safe(meta.get(k)) for k in ("execution_id", "epoch_request_id")):
        return None
    phase = {"llm": "model.call", "chain": "agent.run", "tool": "tool.call", "retriever": "retriever.call"}.get(str(value.get("run_type", "")).lower())
    if not phase:
        return None
    start, end = timestamp(value.get("start_time")), timestamp(value.get("end_time"))
    out = dict(service="ai", environment=environment, revision=revision, kind="span", phase=phase,
               outcome="failed" if value.get("error") else "completed" if end else "pending", at=end or start, attempt=None)
    for field, raw in (("execution_id", meta.get("execution_id")), ("request_id", meta.get("epoch_request_id")), ("run_id", value.get("id"))):
        if safe(raw):
            out[field] = raw
    if start and end:
        elapsed = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() * 1000
        if elapsed >= 0:
            out["approx_wall_interval_ms"] = elapsed
    if value.get("error"):
        out["code"] = "AI_RUN_FAILED"
    return Record(out, source, line, "legacy_ai; provider wall interval, not monotonic compute time")


def load(paths: list[Path], *, environment: str = "unknown", revisions: dict[str, str] | None = None) -> tuple[list[Record], dict[str, int]]:
    if not 1 <= len(paths) <= MAX_INPUTS or environment not in ENVIRONMENTS:
        raise InvalidCapture("INVALID_INPUT_SCOPE")
    revisions = revisions or {}
    if any(k not in SERVICES or not safe(v) for k, v in revisions.items()):
        raise InvalidCapture("INVALID_DECLARED_REVISION")
    records: list[Record] = []
    counts = {"ignored": 0, "rejected": 0, "dropped_at_source": 0}
    total = 0
    seen_paths = set()
    for path in paths:
        if path.resolve() in seen_paths:
            raise InvalidCapture("DUPLICATE_CAPTURE_FILE")
        seen_paths.add(path.resolve())
        if not path.is_file():
            raise InvalidCapture("CAPTURE_MUST_BE_A_FILE")
        with path.open("rb") as stream:
            raw = stream.read(MAX_BYTES - total + 1)
        total += len(raw)
        if total > MAX_BYTES:
            raise InvalidCapture("CAPTURE_BYTE_BOUND")
        source = str(path.resolve())
        source_hash = hashlib.sha256(raw).hexdigest()
        try:
            whole = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            entries = list(enumerate(raw.decode("utf-8").splitlines(), 1))
        else:
            if isinstance(whole, dict) and isinstance(whole.get("runs"), list):
                whole = whole["runs"]
            elif isinstance(whole, dict) and isinstance(whole.get("records"), list):
                if type(whole.get("dropped")) is int and whole["dropped"] > 0:
                    counts["dropped_at_source"] += whole["dropped"]
                whole = whole["records"]
            entries = list(enumerate(whole if isinstance(whole, list) else [whole], 1))
        if len(entries) > MAX_LINES:
            raise InvalidCapture("CAPTURE_RECORD_BOUND")
        observed_revision = revisions.get("gds")
        for line, entry in entries:
            if isinstance(entry, str):
                try:
                    value = json.loads(entry)
                except ValueError:
                    rows = backend_line(entry, source, line, revisions.get("backend"), environment)
                    records.extend(replace(row, capture_sha256=source_hash) for row in rows)
                    counts["ignored"] += not bool(rows)
                    continue
            else:
                value = entry
            if isinstance(value, dict) and isinstance(value.get("message"), str):
                try:
                    value = json.loads(value["message"])
                except ValueError:
                    rows = backend_line(value["message"], source, line, revisions.get("backend"), environment)
                    records.extend(replace(row, capture_sha256=source_hash) for row in rows)
                    counts["ignored"] += not bool(rows)
                    continue
            if not isinstance(value, dict):
                counts["ignored"] += 1
                continue
            if value.get("state") == "VerifiedRuntime" and safe(value.get("revision")):
                if revisions.get("gds") and revisions["gds"] != value["revision"]:
                    raise InvalidCapture("DECLARED_REVISION_CONFLICT")
                observed_revision = value["revision"]
            try:
                if isinstance(value.get("context_phase"), dict):
                    row = canonical(value["context_phase"], source, line)
                elif value.get("event") == "context_phase":
                    row = canonical(value, source, line)
                else:
                    row = legacy_gds(value, source, line, observed_revision, environment) or ai_run(value, source, line, revisions.get("ai"), environment)
                if row:
                    records.append(replace(row, capture_sha256=source_hash))
                else:
                    counts["ignored"] += 1
            except InvalidCapture:
                counts["rejected"] += 1
    return records, counts


def select(records: list[Record], field: str, identity: str) -> list[Record]:
    if field not in IDS or not safe(identity):
        raise InvalidCapture("INVALID_LOOKUP_ID")
    seeds = [r for r in records if r.data.get(field) == identity]
    if not seeds:
        raise InvalidCapture("NO_MATCHING_PHASE_EVIDENCE")
    contextual = field in {"work_id", "interaction_id", "result_id"}
    works = {r.data["work_id"] for r in seeds if r.data.get("work_id")} if contextual else set()
    if len(works) > 1:
        raise InvalidCapture("AMBIGUOUS_CONTEXT_MAPPING")
    portal_works: dict[str, set[str]] = defaultdict(set)
    for record in records:
        d = record.data
        if d["service"] == "portal" and d.get("interaction_id") and d.get("work_id"):
            portal_works[d["interaction_id"]].add(d["work_id"])
    index: dict[tuple[str, ...], list[int]] = defaultdict(list)
    for position, record in enumerate(records):
        for link in record.links:
            index[link].append(position)
    linked: set[tuple[str, ...]] = {(field, identity)}
    queue = deque(linked)
    selected: set[int] = set()
    while queue:
        for position in index[queue.popleft()]:
            if position in selected:
                continue
            record = records[position]
            data = record.data
            if field == "interaction_id" and data.get("service") == "portal" and data.get("interaction_id") != identity:
                continue
            if works and data.get("work_id") and data["work_id"] not in works:
                continue
            if works and data.get("service") == "portal" and data.get("interaction_id"):
                declared = portal_works[data["interaction_id"]]
                if declared and not declared <= works:
                    continue
            selected.add(position)
            for link in record.links - linked:
                linked.add(link)
                queue.append(link)
    result = [r for i, r in enumerate(records) if i in selected]
    if not result:
        raise InvalidCapture("NO_MATCHING_PHASE_EVIDENCE")
    if contextual and len({r.data["work_id"] for r in result if r.data.get("work_id")}) > 1:
        raise InvalidCapture("AMBIGUOUS_CONTEXT_MAPPING")
    envs = {r.data["environment"] for r in result} - {"unknown"}
    if len(envs) > 1:
        raise InvalidCapture("MIXED_ENVIRONMENT_CAPTURE")
    for service in SERVICES:
        revs = {r.data.get("revision") for r in result if r.data["service"] == service} - {None}
        if len(revs) > 1:
            raise InvalidCapture("MIXED_SERVICE_REVISION_CAPTURE")
    return result


def interval(start: Record | None, end: Record | None) -> dict[str, Any]:
    out = {"duration_ms": None, "approx_wall_ms": None, "basis": "unknown"}
    if not start or not end:
        return out
    a, b = start.data, end.data
    if a.get("clock_id") and a.get("clock_id") == b.get("clock_id") and number(a.get("mono_ms")) and number(b.get("mono_ms")):
        if b["mono_ms"] >= a["mono_ms"]:
            return dict(duration_ms=b["mono_ms"] - a["mono_ms"], approx_wall_ms=None, basis="same_clock_milestones")
    if a.get("at") and b.get("at"):
        elapsed = (datetime.fromisoformat(b["at"]) - datetime.fromisoformat(a["at"])).total_seconds() * 1000
        if elapsed >= 0:
            out.update(approx_wall_ms=elapsed, basis="wall_clock_approximate")
    return out


def browser_intervals(rows: list[Record]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Only join explicit identities; never infer a producer from chronology alone."""
    groups: dict[str, list[Record]] = defaultdict(list)
    for row in rows:
        if row.data["service"] == "portal" and row.data.get("interaction_id"):
            groups[row.data["interaction_id"]].append(row)
    intervals, interactions = [], []
    kinds = {"SELECTION_UNCACHED": "uncached_selection", "JOINED_KNOWN_WORK": "joined_known_work",
             "REOPEN_RETAINED_RESULT": "retained_reopen"}
    for identity, points in groups.items():
        linked = set().union(*(p.ids for p in points))
        producers = [r for r in rows if r.data["service"] == "gds" and r.data["phase"] == "content_observed"
                     and r.data["outcome"] == "completed" and r.ids & linked]
        canonical_producers = [r for r in producers if r.origin == "context_phase_v1"]
        if canonical_producers:
            producers = canonical_producers
        # Multiple attempts/captures are deliberately not resolved by nearest timestamp.
        producer = producers[0] if len(producers) == 1 else None
        interactions.append({"interaction_id": identity,
                             "kind": next((kinds[p.data["code"]] for p in points if p.data.get("code") in kinds), "unknown"),
                             "observed_text_components": sorted({p.data["component_id"] for p in points if p.data["phase"] == "text.frame" and p.data["outcome"] == "completed" and p.data.get("component_id")}),
                             "observed_chart_components": sorted({p.data["component_id"] for p in points if p.data["phase"] == "chart.renderer_frame" and p.data["outcome"] == "completed" and p.data.get("component_id")})})
        for point in points:
            d = point.data
            if d["phase"] in {"descriptor.received", "text.frame", "chart.renderer_frame", "retention.observed"} and d["outcome"] == "completed":
                intervals.append({"interaction_id": identity, "component_id": d.get("component_id"),
                                  "from": "gds.content_observed", "to": "portal." + d["phase"],
                                  **interval(producer, point),
                                  "producer_evidence": "one_explicit_id_match" if producer else "ambiguous_or_missing"})
    return intervals, interactions


def observed_mono(record: Record) -> float | None:
    return next((record.data[k] for k in ("end_mono_ms", "mono_ms", "start_mono_ms") if number(record.data.get(k))), None)


def report(records: list[Record], field: str, identity: str, *, capture_counts: dict[str, int] | None = None) -> dict[str, Any]:
    rows = select(records, field, identity)
    rows.sort(key=lambda r: (r.data.get("at") is None, r.data.get("at") or "", r.source, r.line))
    intervals = []
    for service, key, pairs in (
        ("gds", "work_id", (("accepted", "content_observed"), ("content_observed", "retained"), ("retained", "published"), ("accepted", "published"))),
        ("portal", "interaction_id", (("interaction.start", "progress.frame"), ("interaction.start", "text.frame"), ("interaction.start", "chart.renderer_frame"), ("interaction.start", "retention.observed"))),
    ):
        groups: dict[tuple[Any, ...], list[Record]] = defaultdict(list)
        for row in rows:
            d = row.data
            if d["service"] == service and d.get(key) and d["kind"] == "milestone":
                groups[(d[key], d.get("attempt"), d.get("clock_id"))].append(row)
        for (group, attempt, _clock), points in groups.items():
            points.sort(key=lambda p: p.data.get("mono_ms", math.inf))
            phases = {p.data["phase"]: p for p in reversed(points) if p.data["outcome"] == "completed"}
            for first, last in pairs:
                intervals.append({"service": service, key: group, "attempt": attempt, "from": first, "to": last,
                                  **({"component_id": phases[last].data.get("component_id")} if service == "portal" and last in phases else {}),
                                  **interval(phases.get(first), phases.get(last))})
    spans = [r for r in rows if r.data["kind"] == "span" and number(r.data.get("duration_ms"))]
    largest = max(spans, key=lambda r: r.data["duration_ms"], default=None)
    missing = [{"service": service, "phase": phase, "duration_ms": None, "status": "not_captured"}
               for phase, service in EXPECTED.items() if not any(r.data["service"] == service and r.data["phase"] == phase for r in rows)]
    failures = [r for r in rows if r.data["outcome"] in {"failed", "unavailable"}]
    latest = {}
    for row in rows:
        d = row.data
        key = (("span", d["service"], d["clock_id"], d["span_id"])
               if d.get("span_id") and d.get("clock_id") else
               ("interaction", d["service"], d["phase"], d.get("attempt"), d["interaction_id"], d.get("component_id"))
               if d.get("interaction_id") else
               (d["service"], d["phase"], d.get("attempt"), d.get("component_id"),
                d.get("work_id"), d.get("execution_id")))
        previous = latest.get(key)
        before, after = observed_mono(previous) if previous else None, observed_mono(row)
        if (previous and d.get("clock_id") and previous.data.get("clock_id") == d["clock_id"]
                and before is not None and after is not None and after < before):
            continue
        latest[key] = row
    deferred = [r for r in latest.values() if r.data.get("code") == "OFFSCREEN_DEFERRED"]
    pending = [r for r in latest.values() if r.data["outcome"] in {"started", "pending"}
               and r not in deferred and (r.data["outcome"] == "pending" or r.data["kind"] == "span")
               and not (r.data["kind"] == "span" and any(k in r.data for k in ("end_mono_ms", "duration_ms")))]
    timed = [r for r in rows if r.data.get("at")]
    last = timed[-1] if timed else None
    invocation_ids = sorted({r.data["execution_id"] for r in rows if r.data["service"] == "gds" and r.data["phase"] == "invoked"
                             and r.data["kind"] == "milestone" and r.data["outcome"] == "completed" and r.data.get("execution_id")})
    stages = [i for i in intervals if i["duration_ms"] is not None and (i["from"], i["to"]) != ("accepted", "published")]
    longest_interval = max(stages, key=lambda i: i["duration_ms"], default=None)
    cross_intervals, interactions = browser_intervals(rows)
    return {"schema_version": 1, "lookup": {field: identity}, "environment": sorted({r.data["environment"] for r in rows}),
            "revisions": {service: next((r.data["revision"] for r in rows if r.data["service"] == service and r.data.get("revision")), None) for service in sorted(SERVICES)},
            "records": [{**r.data, "evidence": {"file": r.source, "line": r.line, "sha256": r.capture_sha256}, "source_format": r.origin} for r in rows],
            "intervals": intervals, "largest_measured_span": ({"service": largest.data["service"], "phase": largest.data["phase"], "duration_ms": largest.data["duration_ms"]} if largest else None),
            "longest_observed_stage_interval": longest_interval,
            "content_to_browser_intervals": cross_intervals, "interactions": interactions,
            "failures": [{"service": r.data["service"], "phase": r.data["phase"], "attempt": r.data.get("attempt"), "http_status": r.data.get("http_status"), "code": r.data.get("code")} for r in failures],
            "pending": [{"service": r.data["service"], "phase": r.data["phase"], "attempt": r.data.get("attempt")} for r in pending],
            "deferred_offscreen": [{"service": r.data["service"], "phase": r.data["phase"], "component_id": r.data.get("component_id"), "interaction_id": r.data.get("interaction_id")} for r in deferred],
            "last_observed_phase": ({"service": last.data["service"], "phase": last.data["phase"], "outcome": last.data["outcome"]} if last else None),
            "last_event_order_basis": "cross_service_wall_clock_approximate" if last else "unknown",
            "observed_invoked_execution_ids": invocation_ids, "observed_unique_invocation_acknowledgements": len(invocation_ids) if invocation_ids else None,
            "missing_evidence": missing, "capture_counts": capture_counts or {},
            "limits": ["Retained capture analysis, not a fresh benchmark or proof of every invocation.",
                       "Wall-clock placement across services is approximate; same-clock durations are separate.",
                       "Rows may overlap or nest. Their durations are never summed as serial elapsed.",
                       "Browser component frames cover observed components, not a proved complete initial-visible inventory or physical display.",
                       "Missing evidence is unknown, not zero or proof the stage did not run.",
                       "A model/run wall interval is not pure inference or compute time."]}


def table(value: dict[str, Any]) -> str:
    lines = ["Context timing report", "Lookup: " + next(iter(value["lookup"])) + " = " + next(iter(value["lookup"].values())),
             "Environment: " + ", ".join(value["environment"]),
             "Revisions: " + ", ".join(service + "=" + (revision or "unknown") for service, revision in value["revisions"].items()),
             "Service | Phase | Attempt | Outcome | Duration ms | Status/code | Evidence", "---|---|---|---|---|---|---"]
    for row in value["records"]:
        duration = f"{row['duration_ms']:.3f}" if number(row.get("duration_ms")) else "unknown"
        evidence = row["evidence"]
        status = " ".join(str(row[k]) for k in ("http_status", "code") if row.get(k) is not None) or "—"
        lines.append(f"{row['service']} | {row['phase']} | {row.get('attempt') or 'unknown'} | {row['outcome']} | {duration} | {status} | {Path(evidence['file']).name}:{evidence['line']}")
    lines += ["", "Milestone intervals (not additional serial work):"]
    for item in value["intervals"]:
        duration = f"{item['duration_ms']:.3f} ms" if item["duration_ms"] is not None else f"~{item['approx_wall_ms']:.3f} ms (wall clock)" if item["approx_wall_ms"] is not None else "unknown"
        component = f" [{item['component_id']}]" if item.get("component_id") else ""
        lines.append(f"- {item['service']} {item['from']} -> {item['to']}{component}: {duration}")
    for item in value["content_to_browser_intervals"]:
        duration = f"~{item['approx_wall_ms']:.3f} ms (wall clock)" if item["approx_wall_ms"] is not None else "unknown"
        lines.append(f"- {item['from']} -> {item['to']} [{item['interaction_id']}/{item['component_id'] or 'context'}]: {duration}")
    largest = value["largest_measured_span"]
    longest = value["longest_observed_stage_interval"]
    lines += ["", "Largest measured span: " + (f"{largest['service']}/{largest['phase']} {largest['duration_ms']:.3f} ms" if largest else "unknown"),
              "Longest observed milestone stage: " + (f"{longest['service']} {longest['from']} -> {longest['to']} {longest['duration_ms']:.3f} ms" if longest else "unknown")]
    for interaction in value["interactions"]:
        lines.append(f"Interaction {interaction['interaction_id']}: {interaction['kind']}")
    lines += ["", "Pending: " + (", ".join(x["service"] + "/" + x["phase"] for x in value["pending"]) or "none observed; incomplete logs may omit pending work"),
              "Deferred offscreen: " + (", ".join(x["component_id"] or "unknown component" for x in value["deferred_offscreen"]) or "none observed"),
              "Capture counts: " + ", ".join(f"{k}={v}" for k, v in value["capture_counts"].items()),
              "Not captured: " + ", ".join(x["service"] + "/" + x["phase"] for x in value["missing_evidence"]),
              "Do not add overlapping span durations or treat missing measurements as zero."]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, action="append", required=True, help="Explicit JSON/JSONL/log capture; no discovery or network")
    lookup = parser.add_mutually_exclusive_group(required=True)
    for field in IDS:
        lookup.add_argument("--" + field.replace("_", "-"))
    parser.add_argument("--environment", choices=sorted(ENVIRONMENTS), default="unknown", help="Explicit declaration for legacy records only")
    parser.add_argument("--revision", action="append", default=[], help="Explicit legacy service=source revision; never guessed")
    parser.add_argument("--format", choices=("table", "json"), default="table")
    parser.add_argument("--json-output", type=Path, help="Create a new report file; never overwrite captured evidence")
    args = parser.parse_args(argv)
    try:
        revisions = dict(x.split("=", 1) for x in args.revision)
        rows, counts = load(args.input, environment=args.environment, revisions=revisions)
        field = next(k for k in IDS if getattr(args, k) is not None)
        value = report(rows, field, getattr(args, field), capture_counts=counts)
        encoded = json.dumps(value, indent=2, allow_nan=False) + "\n"
        if args.json_output:
            with args.json_output.open("x", encoding="utf-8") as stream:
                stream.write(encoded)
        print(encoded if args.format == "json" else table(value), end="")
        return 0
    except (InvalidCapture, OSError, ValueError, UnicodeError):
        print("Context report unavailable: invalid, conflicting, oversized or missing capture evidence. No service action was taken.")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
