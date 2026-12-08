from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.route_parity import compare_manifest


class RouteParityTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.manifest = self.directory / "captures" / "manifest.json"
        self.manifest.parent.mkdir()
        self.write_body("native-sensitive.json", '{"a":9223372036854775807,"b":[true,1,null]}')
        self.write_body("platform-sensitive.json", '{"b": [true, 1.0, null], "a": 9223372036854775807}')
        self.write_body("platform-sensitive.status", "200\n")

    def write_body(self, name: str, wire: str | bytes):
        path = self.manifest.parent / name
        path.write_bytes(wire.encode("utf-8") if isinstance(wire, str) else wire)
        return path

    def case(self, **changes):
        item = {
            "id": "orders",
            "comparison": "json",
            "baseline": {"body": "native-sensitive.json", "status": 200},
            "candidate": {"body": "platform-sensitive.json", "status_file": "platform-sensitive.status"},
        }
        item.update(changes)
        return item

    def write_manifest(self, *cases):
        self.manifest.write_text(json.dumps({"cases": cases}), encoding="utf-8")

    def assert_case(self, outcome: str, diagnostic: str):
        self.assertEqual(compare_manifest(self.manifest), {
            "cases": [{"id": "orders", "outcome": outcome, "diagnostic": diagnostic}]
        })

    def test_semantic_json_relative_paths_and_status_receipt(self):
        self.write_manifest(self.case())
        self.assert_case("passed", "match")

    def test_large_integer_difference_is_not_rounded_away(self):
        self.write_body("platform-sensitive.json", '{"b":[true,1,null],"a":9223372036854775806}')
        self.write_manifest(self.case())
        self.assert_case("mismatch", "body_mismatch")

    def test_boolean_and_array_order_are_part_of_semantics(self):
        self.write_manifest(self.case())
        for body in [
            '{"a":9223372036854775807,"b":[1,1,null]}',
            '{"a":9223372036854775807,"b":[1,true,null]}',
        ]:
            with self.subTest(body=body):
                self.write_body("platform-sensitive.json", body)
                self.assert_case("mismatch", "body_mismatch")

    def test_exact_bytes_mode_and_absolute_capture_path(self):
        same = self.directory / "same.bin"
        same.write_bytes(b"\x00\xff\x01")
        self.write_body("platform-sensitive.json", b"\x00\xff\x01")
        self.write_manifest(self.case(comparison="bytes", baseline={"body": str(same), "status": 200}))
        self.assert_case("passed", "match")
        self.write_body("platform-sensitive.json", b"\x00\xff\x01\n")
        self.assert_case("mismatch", "body_mismatch")

    def test_status_mismatch_and_invalid_receipt(self):
        self.write_manifest(self.case())
        self.write_body("platform-sensitive.status", "404\n")
        self.assert_case("mismatch", "status_mismatch")
        self.write_body("platform-sensitive.json", "<html>unavailable</html>")
        self.write_body("platform-sensitive.status", "503\n")
        self.assert_case("mismatch", "status_mismatch")
        self.write_body("platform-sensitive.status", "200\n")
        self.assert_case("invalid", "invalid_json")
        for wire in ["000", "200.0", "200\n200", "999", "", "１２３"]:
            with self.subTest(wire=wire):
                self.write_body("platform-sensitive.status", wire)
                self.assert_case("invalid", "invalid_status")

    def test_missing_capture_body_and_status_are_blocked(self):
        self.write_manifest(self.case())
        (self.manifest.parent / "platform-sensitive.status").unlink()
        self.assert_case("blocked", "missing_evidence")
        self.write_body("platform-sensitive.status", "200\n")
        (self.manifest.parent / "native-sensitive.json").unlink()
        self.assert_case("blocked", "missing_evidence")

    def test_header_parity_is_opt_in_case_insensitive_and_value_exact(self):
        sides = {
            "baseline": {"body": "native-sensitive.json", "status": 200, "headers": {"ETag": '"abc"', "X-Ignored": "other"}},
            "candidate": {"body": "platform-sensitive.json", "status": 200, "headers": {"etag": '"abc"', "x-ignored": "different"}},
        }
        self.write_manifest(self.case(**sides, compare_headers=["eTaG"]))
        self.assert_case("passed", "match")
        sides["candidate"]["headers"]["etag"] = '"def"'
        self.write_manifest(self.case(**sides, compare_headers=["ETag"]))
        self.assert_case("mismatch", "header_mismatch")
        self.write_manifest(self.case(**sides))
        self.assert_case("passed", "match")
        del sides["candidate"]["headers"]["etag"]
        self.write_manifest(self.case(**sides, compare_headers=["etag"]))
        self.assert_case("blocked", "missing_headers")

    def test_explicit_top_level_ignore_for_generated_error_timestamp(self):
        self.write_body("native-sensitive.json", '{"error":"DataNotFound","timestamp":"2026-12-08T00:00:00Z"}')
        self.write_body("platform-sensitive.json", '{"error":"DataNotFound","timestamp":"2026-12-08T00:00:01Z"}')
        self.write_manifest(self.case())
        self.assert_case("mismatch", "body_mismatch")
        self.write_manifest(self.case(ignore_json_fields=["timestamp"]))
        self.assert_case("passed", "match")
        self.write_body("platform-sensitive.json", '{"error":"InternalServerError","timestamp":"2026-12-08T00:00:01Z"}')
        self.assert_case("mismatch", "body_mismatch")
        for missing_field in ['{"error":"DataNotFound"}', '["2026-12-08T00:00:01Z"]']:
            with self.subTest(body=missing_field):
                self.write_body("platform-sensitive.json", missing_field)
                self.assert_case("invalid", "invalid_ignored_fields")

    def test_duplicate_keys_and_invalid_json_are_rejected(self):
        self.write_manifest(self.case())
        for body in [
            '{"a":1,"a":1}', '{"b":{"a":1,"a":2}}', '{"b":NaN}', 'null trailing',
            '{"a":1e999999999999999999999999999999999999}', b'"\xff"',
        ]:
            with self.subTest(body=body):
                self.write_body("platform-sensitive.json", body)
                self.assert_case("invalid", "invalid_json")

    def test_invalid_manifest_never_reports_a_pass(self):
        invalid_cases = [
            self.case(comparison="yaml"),
            self.case(candidate={"body": "platform-sensitive.json", "status": True}),
            self.case(candidate={"body": "platform-sensitive.json", "status": 200, "status_file": "platform-sensitive.status"}),
            self.case(candidate={"body": "platform-sensitive.json"}),
            self.case(compare_headers=["ETag", "etag"]),
            self.case(candidate={"body": "platform-sensitive.json", "status": 200, "headers": {"ETag": "a", "etag": "b"}}),
            self.case(id="path/private.json"),
            self.case(unexpected="ignored"),
            self.case(comparison="bytes", ignore_json_fields=[]),
            self.case(ignore_json_fields=["timestamp", "timestamp"]),
            self.case(ignore_json_fields=["timestamp", []]),
        ]
        for bad in invalid_cases:
            with self.subTest(case=bad):
                self.write_manifest(self.case(id="metadata"), bad)
                self.assertEqual(compare_manifest(self.manifest),
                                 {"cases": [], "outcome": "invalid", "diagnostic": "invalid_manifest"})
        self.write_manifest(self.case(), self.case())
        self.assertEqual(compare_manifest(self.manifest)["diagnostic"], "invalid_manifest")
        self.write_manifest()
        self.assertEqual(compare_manifest(self.manifest)["diagnostic"], "invalid_manifest")

    def test_cli_reports_only_identifiers_and_diagnostics(self):
        cwd = Path(__file__).resolve().parents[1]

        def run_cli(*args: str):
            return subprocess.run([sys.executable, "-m", "tools.route_parity", *args],
                                  cwd=cwd, capture_output=True, text=True, check=False)

        self.write_manifest(self.case())
        passed = run_cli(str(self.manifest))
        self.assertEqual(passed.returncode, 0)
        self.assertEqual(json.loads(passed.stdout)["cases"][0]["outcome"], "passed")
        self.write_body("platform-sensitive.status", "private token in invalid file")
        failed = run_cli(str(self.manifest))
        self.assertEqual(failed.returncode, 1)
        self.assertEqual(json.loads(failed.stdout)["cases"][0]["diagnostic"], "invalid_status")
        self.assertEqual(failed.stderr, "")
        for hidden in ["private token", str(self.manifest), "platform-sensitive", "9223372036854775807"]:
            self.assertNotIn(hidden, failed.stdout)

        invalid_usage = run_cli()
        self.assertEqual(invalid_usage.returncode, 1)
        self.assertEqual(json.loads(invalid_usage.stdout)["diagnostic"], "invalid_usage")

        (self.manifest.parent / "platform-sensitive.status").unlink()
        blocked = run_cli(str(self.manifest))
        self.assertEqual(blocked.returncode, 1)
        self.assertEqual(json.loads(blocked.stdout)["cases"][0]["outcome"], "blocked")

        self.manifest.unlink()
        missing = run_cli(str(self.manifest))
        self.assertEqual(missing.returncode, 1)
        self.assertEqual(json.loads(missing.stdout), {"cases": [], "outcome": "blocked", "diagnostic": "missing_manifest"})
