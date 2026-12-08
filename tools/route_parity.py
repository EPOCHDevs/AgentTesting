"""Compare captured Native and Platform responses without sending requests."""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Sequence

_CASE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
_HEADER = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")


class EvidenceIssue(Exception):
    def __init__(self, outcome: str, diagnostic: str) -> None:
        super().__init__(diagnostic)
        self.outcome = outcome
        self.diagnostic = diagnostic


@dataclass(frozen=True)
class Capture:
    body: Path
    status: int | Path
    headers: dict[str, str]


@dataclass(frozen=True)
class Case:
    id: str
    comparison: str
    baseline: Capture
    candidate: Capture
    compare_headers: tuple[str, ...]
    ignore_json_fields: tuple[str, ...]


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_constant(_: str) -> None:
    raise ValueError("invalid JSON number")


def _decode_json(raw: bytes, *, lossless: bool) -> Any:
    return json.loads(
        raw.decode("utf-8"),
        object_pairs_hook=_unique_object,
        parse_constant=_reject_constant,
        parse_int=Decimal if lossless else int,
        parse_float=Decimal if lossless else float,
    )


def _object(value: Any, required: set[str], optional: set[str] | None = None) -> dict[str, Any]:
    if not isinstance(value, dict) or not required <= value.keys() or value.keys() - required - (optional or set()):
        raise ValueError("invalid manifest object")
    return value


def _path(value: Any, directory: Path) -> Path:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError("invalid evidence path")
    return directory / value


def _header_name(value: Any) -> str:
    if not isinstance(value, str) or not _HEADER.fullmatch(value):
        raise ValueError("invalid header name")
    return value.lower()


def _capture(value: Any, directory: Path) -> Capture:
    item = _object(value, {"body"}, {"status", "status_file", "headers"})
    if ("status" in item) == ("status_file" in item):
        raise ValueError("status requires one source")
    status = item.get("status")
    if "status" in item:
        if type(status) is not int or not 100 <= status <= 599:
            raise ValueError("invalid literal status")
    else:
        status = _path(item["status_file"], directory)

    headers: dict[str, str] = {}
    values = item.get("headers", {})
    if not isinstance(values, dict):
        raise ValueError("invalid headers")
    for key, value in values.items():
        name = _header_name(key)
        if name in headers or not isinstance(value, str):
            raise ValueError("invalid pinned header")
        headers[name] = value
    return Capture(_path(item["body"], directory), status, headers)


def _manifest_cases(value: Any, directory: Path) -> list[Case]:
    items = _object(value, {"cases"})["cases"]
    if not isinstance(items, list) or not items:
        raise ValueError("manifest must declare cases")
    cases: list[Case] = []
    ids: set[str] = set()
    for item in items:
        case = _object(item, {"id", "comparison", "baseline", "candidate"}, {"compare_headers", "ignore_json_fields"})
        case_id = case["id"]
        if not isinstance(case_id, str) or not _CASE_ID.fullmatch(case_id) or case_id in ids:
            raise ValueError("invalid or duplicate case id")
        ids.add(case_id)
        mode = case["comparison"]
        if mode not in ("json", "bytes"):
            raise ValueError("invalid comparison")
        names = case.get("compare_headers", [])
        if not isinstance(names, list):
            raise ValueError("invalid compare_headers")
        compare_headers = tuple(_header_name(name) for name in names)
        if len(set(compare_headers)) != len(compare_headers):
            raise ValueError("duplicate compare_headers")
        ignored = case.get("ignore_json_fields", [])
        if ("ignore_json_fields" in case and mode != "json") or not isinstance(ignored, list):
            raise ValueError("invalid ignore_json_fields")
        if any(not isinstance(name, str) or not name for name in ignored) or len(set(ignored)) != len(ignored):
            raise ValueError("invalid ignored field")
        cases.append(Case(case_id, mode, _capture(case["baseline"], directory),
                          _capture(case["candidate"], directory), compare_headers, tuple(ignored)))
    return cases


def _read(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        raise EvidenceIssue("blocked", "missing_evidence") from None
    except (OSError, ValueError):
        raise EvidenceIssue("blocked", "unreadable_evidence") from None


def _status(source: int | Path) -> int:
    if isinstance(source, int):
        return source
    raw = _read(source).strip()
    if not re.fullmatch(rb"[1-5][0-9]{2}", raw):
        raise EvidenceIssue("invalid", "invalid_status")
    return int(raw)


def _same_json(baseline: Any, candidate: Any) -> bool:
    if type(baseline) is not type(candidate):
        return False
    if isinstance(baseline, dict):
        return baseline.keys() == candidate.keys() and all(
            _same_json(value, candidate[key]) for key, value in baseline.items()
        )
    if isinstance(baseline, list):
        return len(baseline) == len(candidate) and all(
            _same_json(left, right) for left, right in zip(baseline, candidate)
        )
    return baseline == candidate


def _compare(case: Case) -> tuple[str, str]:
    baseline_status = _status(case.baseline.status)
    candidate_status = _status(case.candidate.status)
    baseline_body = _read(case.baseline.body)
    candidate_body = _read(case.candidate.body)
    if baseline_status != candidate_status:
        return "mismatch", "status_mismatch"

    if case.comparison == "json":
        try:
            baseline = _decode_json(baseline_body, lossless=True)
            candidate = _decode_json(candidate_body, lossless=True)
            if case.ignore_json_fields:
                _ignore_fields(baseline, candidate, case.ignore_json_fields)
            same_body = _same_json(baseline, candidate)
        except (ValueError, InvalidOperation, RecursionError, OverflowError):
            raise EvidenceIssue("invalid", "invalid_json") from None
    else:
        same_body = baseline_body == candidate_body

    if any(name not in case.baseline.headers or name not in case.candidate.headers
           for name in case.compare_headers):
        return "blocked", "missing_headers"
    if not same_body:
        return "mismatch", "body_mismatch"
    if any(case.baseline.headers[name] != case.candidate.headers[name] for name in case.compare_headers):
        return "mismatch", "header_mismatch"
    return "passed", "match"


def _ignore_fields(baseline: Any, candidate: Any, names: tuple[str, ...]) -> None:
    if not isinstance(baseline, dict) or not isinstance(candidate, dict) or any(
        name not in baseline or name not in candidate for name in names
    ):
        raise EvidenceIssue("invalid", "invalid_ignored_fields")
    for name in names:
        del baseline[name]
        del candidate[name]


def _failure(outcome: str, diagnostic: str) -> dict[str, Any]:
    return {"cases": [], "outcome": outcome, "diagnostic": diagnostic}


def compare_manifest(path: Path) -> dict[str, Any]:
    try:
        manifest = _read(path)
    except EvidenceIssue as issue:
        diagnostic = "missing_manifest" if issue.diagnostic == "missing_evidence" else "unreadable_manifest"
        return _failure(issue.outcome, diagnostic)
    try:
        cases = _manifest_cases(_decode_json(manifest, lossless=False), path.parent)
    except (ValueError, RecursionError, OverflowError):
        return _failure("invalid", "invalid_manifest")

    results = []
    for case in cases:
        try:
            outcome, diagnostic = _compare(case)
        except EvidenceIssue as issue:
            outcome, diagnostic = issue.outcome, issue.diagnostic
        results.append({"id": case.id, "outcome": outcome, "diagnostic": diagnostic})
    return {"cases": results}


def main(argv: Sequence[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    report = compare_manifest(Path(args[0])) if len(args) == 1 else _failure("invalid", "invalid_usage")
    print(json.dumps(report))
    return 0 if report["cases"] and all(result["outcome"] == "passed" for result in report["cases"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
