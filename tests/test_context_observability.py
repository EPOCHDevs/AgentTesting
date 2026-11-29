import contextlib
import hashlib
import io
import json
import socket
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from tools import context_observability as c


def point(service, phase, ms, **values):
    return dict(event="context_phase", schema_version=1, service=service, environment="local", revision=service + "-source",
                phase=phase, kind="milestone", outcome="completed", attempt=1,
                at=(datetime(2026, 11, 28, tzinfo=UTC) + timedelta(milliseconds=ms)).isoformat(),
                clock_id=service + "-clock", mono_ms=ms, execution_id="exec-1", **values)


def span(phase, start, end=None, *, attempt=1, outcome="completed", **values):
    d = point("platform", phase, start)
    d.pop("mono_ms")
    d.update(kind="span", start_mono_ms=start, span_id=phase + "-" + str(attempt), attempt=attempt, outcome=outcome, **values)
    if end is not None:
        d.update(end_mono_ms=end, duration_ms=end - start,
                 at=(datetime(2026, 11, 28, tzinfo=UTC) + timedelta(milliseconds=end)).isoformat())
    return d


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for target in ("socket.socket.connect", "socket.getaddrinfo"):
            p = patch(target, side_effect=AssertionError("network forbidden"))
            p.start()
            self.addCleanup(p.stop)

    def capture(self, values, name="capture.jsonl"):
        p = self.root / name
        p.write_text("".join(json.dumps(v) + "\n" for v in values))
        return p

    def read(self, values, **kwargs):
        return c.load([self.capture(values)], **kwargs)

    def test_retained_legacy_latency_has_unknown_internal_and_browser_steps(self):
        rows = [{"state": "VerifiedRuntime", "revision": "source6d"}]
        for phase, elapsed in [("accepted", .027579), ("started", 79.266506), ("invoked", 2053.283826),
                               ("final-content-ready", 22720.841373), ("retained", 72978.580106), ("published", 75274.90812)]:
            rows.append(dict(kind="mi-interactive", workId="work-a", executionId="exec-1", phase=phase,
                             elapsedMs=elapsed, at="2026-11-28T18:56:40Z", body="SECRET_PAYLOAD", token="SECRET_TOKEN"))
        loaded, counts = self.read(rows, environment="local")
        result = c.report(loaded, "work_id", "work-a", capture_counts=counts)
        interval = next(i for i in result["intervals"] if i["from"] == "content_observed")
        self.assertAlmostEqual(interval["duration_ms"], 50257.738733)
        self.assertEqual(result["revisions"]["gds"], "source6d")
        self.assertIsNone(result["largest_measured_span"])
        self.assertIn("retention.blob_write", [x["phase"] for x in result["missing_evidence"]])
        self.assertIn("text.frame", [x["phase"] for x in result["missing_evidence"]])
        self.assertNotIn("SECRET", json.dumps(result))
        self.assertIsNone(result["records"][0]["attempt"])

    def test_failed_stage_and_original_attempt_survive_later_success(self):
        failed = span("retention.artifact_read", 10, 25, outcome="failed", http_status=503, code="ARTIFACT_READ_FAILED")
        later = span("retention.artifact_read", 30, 42, attempt=2)
        loaded, _ = self.read([failed, later])
        result = c.report(loaded, "execution_id", "exec-1")
        self.assertEqual(result["failures"], [{"service": "platform", "phase": "retention.artifact_read", "attempt": 1, "http_status": 503, "code": "ARTIFACT_READ_FAILED"}])
        self.assertIn("503 ARTIFACT_READ_FAILED", c.table(result))
        self.assertEqual([r["attempt"] for r in result["records"]], [1, 2])

    def test_held_retention_reports_pending_while_text_is_visible(self):
        a = point("portal", "interaction.start", 0, interaction_id="click-a", work_id="work-a")
        b = point("portal", "text.frame", 20, interaction_id="click-a", work_id="work-a")
        held = span("retention.outputs_wait", 10, outcome="started")
        loaded, _ = self.read([a, held, b])
        result = c.report(loaded, "interaction_id", "click-a")
        self.assertEqual(result["pending"][0]["phase"], "retention.outputs_wait")
        self.assertEqual(next(i["duration_ms"] for i in result["intervals"] if i["to"] == "text.frame"), 20)
        self.assertIn("retained", [x["phase"] for x in result["missing_evidence"]])

    def test_two_interactions_share_one_execution_without_cross_selection(self):
        events = [point("gds", "invoked", 1, work_id="shared-work")]
        for interaction, start in [("click-a", 5), ("click-b", 25)]:
            events += [point("portal", "interaction.start", start, interaction_id=interaction, work_id="shared-work"),
                       point("portal", "text.frame", start + 10, interaction_id=interaction, work_id="shared-work")]
        loaded, _ = self.read(events)
        whole = c.report(loaded, "work_id", "shared-work")
        one = c.report(loaded, "interaction_id", "click-a")
        self.assertEqual(whole["observed_unique_invocation_acknowledgements"], 1)
        self.assertEqual({r.get("interaction_id") for r in whole["records"] if r["service"] == "portal"}, {"click-a", "click-b"})
        self.assertNotIn("click-b", json.dumps(one))
        self.assertEqual(len([i for i in whole["intervals"] if i["to"] == "text.frame"]), 2)

    def test_independent_context_never_joins_without_a_shared_identity(self):
        a = point("gds", "accepted", 0, work_id="work-a")
        b = point("gds", "accepted", 5, work_id="work-b")
        b["execution_id"] = "exec-b"
        loaded, _ = self.read([a, b])
        result = c.report(loaded, "work_id", "work-a")
        self.assertEqual(len(result["records"]), 1)
        self.assertNotIn("work-b", json.dumps(result))

    def test_equal_values_in_different_id_fields_do_not_join(self):
        a = point("gds", "accepted", 0, work_id="work-a")
        b = point("gds", "accepted", 5, work_id="exec-1")
        b["execution_id"] = "exec-b"
        loaded, _ = self.read([a, b])
        self.assertEqual(len(c.report(loaded, "work_id", "work-a")["records"]), 1)

    def test_shared_execution_does_not_override_an_explicit_other_work(self):
        a = point("gds", "invoked", 1, work_id="work-a")
        b = point("gds", "invoked", 2, work_id="work-b")
        clicks = [point("portal", "interaction.start", 0, interaction_id="click-b"),
                  point("portal", "descriptor.received", 3, interaction_id="click-b", work_id="work-b"),
                  point("portal", "descriptor.received", 3, interaction_id="click-a", work_id="work-a")]
        loaded, _ = self.read([a, b, *clicks, span("retention", 0, 10)])
        for field, identity in [("work_id", "work-a"), ("interaction_id", "click-a")]:
            result = c.report(loaded, field, identity)
            self.assertNotIn("work-b", json.dumps(result))
            self.assertNotIn("click-b", json.dumps(result))
            self.assertIn("platform", [r["service"] for r in result["records"]])
        result = c.report(loaded, "execution_id", "exec-1")
        self.assertEqual({r.get("work_id") for r in result["records"] if r.get("work_id")}, {"work-a", "work-b"})

    def test_failed_invoked_marker_is_not_an_acknowledgement(self):
        event = point("gds", "invoked", 0, work_id="work-a")
        event["outcome"] = "failed"
        loaded, _ = self.read([event])
        self.assertIsNone(c.report(loaded, "work_id", "work-a")["observed_unique_invocation_acknowledgements"])

    def test_ambiguous_result_mapping_is_refused(self):
        a = point("gds", "accepted", 0, work_id="work-a", result_id="shared-result")
        b = point("gds", "accepted", 1, work_id="work-b", result_id="shared-result")
        loaded, _ = self.read([a, b])
        with self.assertRaisesRegex(c.InvalidCapture, "AMBIGUOUS_CONTEXT"):
            c.report(loaded, "result_id", "shared-result")

    def test_terminal_identity_can_join_its_same_clock_start_without_guessing(self):
        started, completed = span("publication.begin", 0, outcome="started"), span("publication.begin", 0, 10)
        started.pop("execution_id")
        unrelated = {**started, "clock_id": "other-process"}
        loaded, _ = self.read([started, unrelated, completed])
        result = c.report(loaded, "execution_id", "exec-1")
        self.assertEqual(len(result["records"]), 2)
        self.assertEqual(result["pending"], [])

    def test_deferred_component_can_finish_after_work_identity_arrives(self):
        deferred = point("portal", "chart.renderer_frame", 10, interaction_id="click-a", component_id="chart-a", code="OFFSCREEN_DEFERRED")
        deferred["outcome"] = "pending"
        completed = point("portal", "chart.renderer_frame", 20, interaction_id="click-a", component_id="chart-a", work_id="work-a")
        loaded, _ = self.read([deferred, completed])
        result = c.report(loaded, "interaction_id", "click-a")
        self.assertEqual(result["deferred_offscreen"], [])
        self.assertEqual(result["pending"], [])

    def test_browser_wait_is_approximate_and_offscreen_is_deferred(self):
        producer = point("gds", "content_observed", 20, work_id="work-a")
        events = [producer, point("portal", "interaction.start", 5, interaction_id="click-a", work_id="work-a"),
                  point("portal", "interaction.start", 6, interaction_id="click-a", work_id="work-a", code="JOINED_KNOWN_WORK"),
                  point("portal", "text.frame", 30, interaction_id="click-a", component_id="text-1"),
                  point("portal", "chart.renderer_frame", 35, interaction_id="click-a", component_id="chart-2", code="OFFSCREEN_DEFERRED")]
        events[-1]["outcome"] = "pending"
        loaded, _ = self.read(events)
        result = c.report(loaded, "interaction_id", "click-a")
        self.assertEqual(result["interactions"][0]["kind"], "joined_known_work")
        text_interval = next(i for i in result["intervals"] if i["to"] == "text.frame")
        self.assertEqual(text_interval["component_id"], "text-1")
        self.assertEqual(result["pending"], [])
        self.assertEqual(result["deferred_offscreen"][0]["component_id"], "chart-2")
        self.assertEqual(result["content_to_browser_intervals"][0]["approx_wall_ms"], 10)
        self.assertIsNone(result["content_to_browser_intervals"][0]["duration_ms"])
        # Extra producer attempts must not be resolved by guesswork.
        duplicate = {**producer, "attempt": 2}
        loaded, _ = self.read(events + [duplicate])
        result = c.report(loaded, "interaction_id", "click-a")
        self.assertEqual(result["content_to_browser_intervals"][0]["basis"], "unknown")

    def test_wall_clock_offset_is_never_a_same_clock_duration(self):
        a, b = point("portal", "interaction.start", 100), point("portal", "text.frame", 200)
        b["clock_id"] = "different-process"
        interval = c.interval(c.canonical(a, "a", 1), c.canonical(b, "b", 1))
        self.assertIsNone(interval["duration_ms"])
        self.assertEqual(interval["approx_wall_ms"], 100)
        b["at"] = "2026-11-27T00:00:00Z"
        self.assertIsNone(c.interval(c.canonical(a, "a", 1), c.canonical(b, "b", 1))["approx_wall_ms"])

    def test_new_gds_record_takes_precedence_over_its_legacy_mirror(self):
        legacy = dict(kind="mi-interactive", phase="final-content-ready", workId="work-a", executionId="exec-1",
                      elapsedMs=20, at="2026-11-28T00:00:00.020Z")
        events = [legacy, point("gds", "content_observed", 20, work_id="work-a"),
                  point("portal", "text.frame", 30, interaction_id="click-a", work_id="work-a")]
        loaded, _ = self.read(events, environment="local")
        result = c.report(loaded, "interaction_id", "click-a")
        self.assertEqual(result["content_to_browser_intervals"][0]["approx_wall_ms"], 10)
        self.assertEqual(len(result["records"]), 3)  # Original evidence remains visible.

    def test_overlap_is_not_added_to_total(self):
        loaded, _ = self.read([span("retention", 0, 100), span("retention.artifact_read", 10, 70), span("retention.blob_write", 30, 90)])
        result = c.report(loaded, "execution_id", "exec-1")
        self.assertEqual(result["largest_measured_span"]["duration_ms"], 100)
        self.assertNotIn("total_duration_ms", result)
        self.assertIn("never summed", " ".join(result["limits"]))

    def test_mixed_environment_or_revision_is_refused(self):
        a, b = point("gds", "accepted", 0), point("gds", "published", 10)
        b["environment"] = "dev"
        loaded, _ = self.read([a, b])
        with self.assertRaisesRegex(c.InvalidCapture, "MIXED_ENVIRONMENT"):
            c.report(loaded, "execution_id", "exec-1")
        b.update(environment="local", revision="another-source")
        loaded, _ = self.read([a, b])
        with self.assertRaisesRegex(c.InvalidCapture, "MIXED_SERVICE_REVISION"):
            c.report(loaded, "execution_id", "exec-1")

    def test_unknown_and_sensitive_fields_never_enter_output(self):
        event = point("gds", "accepted", 0, work_id="work-a")
        event.update(authorization="Bearer SECRET", url="https://secret/signed", prompt="SECRET_PROMPT", error="SECRET_ERROR")
        malformed = {**event, "code": "Bearer SECRET"}
        loaded, counts = self.read([{"context_phase": event, "msg": "SECRET_BODY"}, malformed])
        result = c.report(loaded, "work_id", "work-a", capture_counts=counts)
        self.assertEqual(result["capture_counts"]["rejected"], 1)
        self.assertNotIn("SECRET", json.dumps(result))
        self.assertNotIn("https://", c.table(result))

    def test_milestone_cannot_disguise_elapsed_time_as_phase_duration(self):
        event = point("gds", "published", 20, work_id="work-a")
        event["duration_ms"] = 20
        with self.assertRaisesRegex(c.InvalidCapture, "MILESTONE"):
            c.canonical(event, "x", 1)
        event.pop("duration_ms")
        event["mono_ms"] = float("nan")
        with self.assertRaisesRegex(c.InvalidCapture, "INVALID_DURATION"):
            c.canonical(event, "x", 1)

    def test_legacy_backend_keeps_measured_stages_but_not_user_or_raw_error(self):
        p = self.root / "backend.log"
        p.write_text("[s3-jobstore] mirror SECRET_OWNER/exec-1 done in 100 ms: queued 10 ms, admission 20 ms, finalize+upload+complete 70 ms (attempt 2)\n"
                     "[s3-jobstore] mirror for SECRET_OWNER/exec-1 deferred: SECRET_TOKEN\n"
                     "[s3-jobstore] handoff SECRET_OWNER/exec-1: begin 4 ms, upload 9 ms (2 of 3 files, 400 bytes), accept 2 ms\n")
        loaded, _ = c.load([p], environment="local", revisions={"backend": "native-source"})
        result = c.report(loaded, "execution_id", "exec-1")
        self.assertEqual(len(result["records"]), 7)
        self.assertIsNone(result["last_observed_phase"])
        self.assertEqual(result["largest_measured_span"]["duration_ms"], 100)
        self.assertNotIn("SECRET", json.dumps(result))

    def test_legacy_ai_capture_does_not_expose_inputs_or_claim_compute_time(self):
        trace = {"runs": [{"id": "run-1", "run_type": "llm", "start_time": "2026-11-28T00:00:00Z", "end_time": "2026-11-28T00:00:02Z",
                           "metadata": {"execution_id": "exec-1", "epoch_request_id": "request-1"},
                           "inputs": "SECRET_PROMPT", "outputs": "SECRET_RESPONSE", "error": "SECRET_PROVIDER_ERROR"},
                          {"extra": "untrusted-shape"}]}
        p = self.root / "ai.json"
        p.write_text(json.dumps(trace))
        loaded, _ = c.load([p])
        result = c.report(loaded, "run_id", "run-1")
        self.assertEqual(result["records"][0]["approx_wall_interval_ms"], 2000)
        self.assertIsNone(result["largest_measured_span"])
        self.assertEqual(result["failures"][0]["code"], "AI_RUN_FAILED")
        self.assertNotIn("SECRET", json.dumps(result))

    def test_lookup_requires_the_requested_id_field(self):
        loaded, _ = self.read([point("gds", "accepted", 0, work_id="work-a")])
        with self.assertRaisesRegex(c.InvalidCapture, "NO_MATCHING"):
            c.report(loaded, "work_id", "exec-1")

    def test_cli_creates_table_and_json_without_mutation_or_network(self):
        p = self.capture([point("gds", "accepted", 0, work_id="work-a")])
        before = hashlib.sha256(p.read_bytes()).hexdigest()
        target = self.root / "report.json"
        with contextlib.redirect_stdout(io.StringIO()) as output:
            status = c.main(["--input", str(p), "--work-id", "work-a", "--json-output", str(target)])
        self.assertEqual(status, 0)
        self.assertIn("unknown", output.getvalue())
        self.assertEqual(json.loads(target.read_text())["lookup"], {"work_id": "work-a"})
        self.assertEqual(json.loads(target.read_text())["records"][0]["evidence"]["sha256"], before)
        self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(), before)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(c.main(["--input", str(p), "--work-id", "work-a", "--json-output", str(target)]), 2)

    def test_byte_limit_and_invalid_safe_fields_are_bounded(self):
        p = self.root / "big.json"
        p.write_text("[1,2,3]")
        with patch.object(c, "MAX_BYTES", 4):
            with self.assertRaisesRegex(c.InvalidCapture, "BYTE_BOUND"):
                c.load([p])
        event = point("gds", "accepted", 0)
        event["execution_id"] = "https://secret/credential"
        with self.assertRaisesRegex(c.InvalidCapture, "INVALID_SAFE_ID"):
            c.canonical(event, "x", 1)

    def test_malformed_container_fields_are_rejected_without_crashing(self):
        records = []
        for field in ("service", "environment", "outcome", "kind", "phase", "adapter"):
            record = point("gds", "accepted", 0)
            record[field] = {"unexpected": "SECRET"}
            records.append(record)
        loaded, counts = self.read(records)
        self.assertEqual(loaded, [])
        self.assertEqual(counts["rejected"], len(records))

    def test_known_revision_is_not_hidden_by_earlier_unknown(self):
        a, b = point("gds", "accepted", 0), point("gds", "published", 10)
        a["revision"] = None
        loaded, _ = self.read([a, b])
        self.assertEqual(c.report(loaded, "execution_id", "exec-1")["revisions"]["gds"], "gds-source")

    def test_terminal_span_survives_wall_clock_step_backwards(self):
        started = span("retention", 10, outcome="started")
        completed = span("retention", 10, 20)
        completed["at"] = "2026-11-27T00:00:00Z"
        loaded, _ = self.read([started, completed])
        self.assertEqual(c.report(loaded, "execution_id", "exec-1")["pending"], [])

    def test_finished_not_ready_response_does_not_remain_an_open_span(self):
        early = span("retention.descriptor_read", 0, 5, outcome="pending", http_status=425, code="CONTENT_PENDING")
        early["span_id"] = "returned-read"
        later = span("retention.descriptor_read", 10, 20)
        loaded, _ = self.read([early, later])
        result = c.report(loaded, "execution_id", "exec-1")
        self.assertEqual(result["pending"], [])
        self.assertEqual(result["records"][0]["outcome"], "pending")

    def test_source_drops_and_unknown_codes_are_explicit(self):
        event = point("portal", "interaction.start", 0, interaction_id="click-a", code="SECRET_TOKEN")
        p = self.root / "browser.json"
        p.write_text(json.dumps({"records": [event], "dropped": 12}))
        loaded, counts = c.load([p])
        result = c.report(loaded, "interaction_id", "click-a", capture_counts=counts)
        self.assertEqual(result["capture_counts"]["dropped_at_source"], 12)
        self.assertEqual(result["records"][0]["code"], "UNRECOGNIZED_CODE")
        self.assertNotIn("SECRET", json.dumps(result))
        with self.assertRaisesRegex(c.InvalidCapture, "DUPLICATE_CAPTURE"):
            c.load([p, p])

    def test_explicit_legacy_revision_cannot_override_a_captured_runtime(self):
        p = self.capture([{"state": "VerifiedRuntime", "revision": "captured-source"}])
        with self.assertRaisesRegex(c.InvalidCapture, "DECLARED_REVISION_CONFLICT"):
            c.load([p], revisions={"gds": "different-source"})


if __name__ == "__main__":
    unittest.main()
