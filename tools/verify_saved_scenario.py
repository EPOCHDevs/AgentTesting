"""Verify an owned RE01 or RE04 saved result from a replay manifest."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from datetime import datetime
from pathlib import Path

import httpx
import pyarrow as pa

from .agent_testing import ROOT, Stack


def get_json(client, path, **params):
    response = client.get(path, params=params)
    response.raise_for_status()
    return response.json()


def answer_table(node, name):
    if isinstance(node, dict):
        if node.get("name") == name and "source" in node:
            return node
        return answer_table(list(node.values()), name)
    if isinstance(node, list):
        return next((value for item in node if (value := answer_table(item, name))), None)
    return None


def saved_rows(client, output, name):
    ref, version = output["response_id"], output["response_version"]
    answer = get_json(client, f"/api/v1/research/responses/{ref}", version=version)
    table = answer_table(answer, name)
    if table is None:
        raise ValueError(f"The pinned answer has no {name} table")
    source = table["source"]
    execution = output["execution_id"]
    if source["execution_id"] != execution:
        raise ValueError(f"The saved {name} table belongs to a different execution")
    columns = [field["name"] for field in table["schema"]]
    count = source["row_count"]
    selector = {k: source[k] for k in ("table", "field_ids", "order_by") if source.get(k)}
    rows = []
    for offset in range(0, count, 100):
        response = client.post(
            f"/api/v1/studies/executions/{execution}/response-tables",
            json={**selector, "offset": offset, "page_size": 100},
        )
        response.raise_for_status()
        batch = pa.ipc.open_stream(response.content).read_all()
        if (
            int(response.headers["X-Arrow-Total-Rows"]) != count
            or int(response.headers["X-Arrow-Row-Offset"]) != offset
            or batch.num_rows != min(100, count - offset)
            or batch.num_columns != len(columns)
        ):
            raise ValueError(f"The {name} page differs from its saved table metadata")
        rows.extend(
            dict(zip(columns, (row[field] for field in batch.column_names), strict=True))
            for row in batch.to_pylist()
        )
    return rows


def outputs(client, execution, revision):
    output = get_json(client, f"/api/v1/studies/executions/{execution}/outputs", revision=revision)
    if output["execution_id"] != execution or output["output_revision"]["version"] != revision:
        raise ValueError("The selected execution or output revision differs")
    return output


def verify_re01(client, manifest):
    execution = manifest["execution"]
    before = saved_rows(client, outputs(client, execution, 1), "screen_rows")
    current = outputs(client, execution, manifest["revision"])
    after = saved_rows(client, current, "screen_rows")
    original = {row["asset_identity"]: row for row in before}
    corrected = {row["asset_identity"]: row for row in after}
    snapshot = get_json(client, f"/api/v1/studies/executions/{execution}/study")
    roster = snapshot["study"]["data"]["screen"]["ids"]
    excluded = manifest["excluded"]
    if (
        len(original) != len(before)
        or len(corrected) != len(after)
        or len(roster) != len(set(roster))
        or set(corrected) != set(roster)
        or set(corrected) - set(original) != set(excluded)
        or any(corrected.get(key) != row for key, row in original.items())
    ):
        raise ValueError("The corrected report does not preserve the original rows and exact frozen roster")
    for key in excluded:
        row = corrected[key]
        if row["coverage_status"] != "Excluded from the resolved execution universe":
            raise ValueError("An excluded listing has a different recorded disposition")
        if any(value is not None for field, value in row.items()
               if field not in {"asset_identity", "valuation_date", "coverage_status"}):
            raise ValueError("An excluded listing contains evaluated values")
    pin = current["extension_outputs"]["dashboards"][0]["presentation"]
    view = get_json(client, f"/api/v1/contexts/publications/{pin['publication_id']}/presentation",
                    edit_version=pin["edit_version"])
    if view["edit_version"] != pin["edit_version"] or view["catalog_revision"] != pin["catalog_revision"]:
        raise ValueError("The displayed report differs from the saved presentation pin")
    answer = next(part for part in view["dashboard"]["content"]["markdown"] if part["id"] == "answer")
    narrative = " ".join(part["text"] for part in answer["briefing"]["items"])
    classified = sum(row["pass_status"] is not None for row in before)
    if (
        f"{len(before)} of {len(roster)} requested listings" not in narrative
        or f"{classified} of {len(before)} admitted listings" not in narrative
        or any(label not in narrative for label in excluded.values())
    ):
        raise ValueError("The published explanation does not reconcile the saved coverage")
    return {
        "execution": execution, "revision": current["output_revision"], "requested": len(roster),
        "admitted": len(before), "classified": classified, "excluded": sorted(excluded.values()),
        "original_rows_equal": True,
    }


def retained_closes(client, execution, asset, **params):
    response = client.get(f"/api/v1/studies/executions/{execution}/tables/1D/{asset}", params=params)
    response.raise_for_status()
    table = pa.ipc.open_stream(response.content).read_all()
    points = dict(zip(table.column(0).to_pylist(), table["src#c"].to_pylist(), strict=True))
    if len(points) != table.num_rows or any(ts is None or px is None or not math.isfinite(px) or px <= 0
                                             for ts, px in points.items()):
        raise ValueError("The saved price series has missing, duplicate or invalid observations")
    return points, hashlib.sha256(response.content).hexdigest()


def verify_re04(client, manifest):
    fit_id = manifest["fit_execution"]
    evaluation_id = manifest["evaluation_execution"]
    fit = outputs(client, fit_id, manifest["fit_revision"])
    evaluation = outputs(client, evaluation_id, manifest["evaluation_revision"])
    training, = saved_rows(client, fit, "TrainingFit")
    published, = saved_rows(client, evaluation, "ForecastAccuracy")
    forecast = saved_rows(client, evaluation, "DailyForecasts")
    fit_tail = {
        edge + "_ms": int(datetime.fromisoformat(manifest["warmup"][edge]).timestamp() * 1000)
        for edge in ("start", "end")
    }
    prices = {}
    digests = {}
    for role in ("predictor", "target"):
        asset = manifest[role + "_asset"]
        history, digest = retained_closes(client, fit_id, asset, **fit_tail)
        held_out, held_digest = retained_closes(client, evaluation_id, asset)
        if len(history) != 2 or not held_out or max(history) >= min(held_out):
            raise ValueError("The retained series do not have two distinct pre-window sessions")
        prices[role] = history | held_out
        digests[role] = {"warmup": digest, "held_out": held_digest}
    dates = sorted(prices["predictor"].keys() & prices["target"].keys())
    actual_count = manifest["expected_count"]
    if len(forecast) != actual_count or dates[2:] != [r["target_time"] for r in forecast]:
        raise ValueError("The held-out dates differ from the original paired-session definition")
    predictor, target = prices["predictor"], prices["target"]
    slope, intercept, mean = (training[k] for k in ("slope", "intercept", "training_mean"))
    squared_errors, baseline_errors = [], []
    for j, row in enumerate(forecast, 2):
        day, signal, prior = dates[j], dates[j - 1], dates[j - 2]
        prediction = intercept + slope * (predictor[signal] / predictor[prior] - 1.0)
        realized = target[day] / target[signal] - 1.0
        if (
            row["signal_time"] != signal
            or not math.isclose(row["prediction"], prediction, rel_tol=0, abs_tol=1e-12)
            or not math.isclose(row["actual"], realized, rel_tol=0, abs_tol=1e-12)
        ):
            raise ValueError(f"The stored forecast does not match the original fit and retained bars on {day.date()}")
        squared_errors.append((realized - prediction) ** 2)
        baseline_errors.append((realized - mean) ** 2)
    computed = {
        "model_rmse_bps": 10_000 * math.sqrt(math.fsum(squared_errors) / actual_count),
        "baseline_rmse_bps": 10_000 * math.sqrt(math.fsum(baseline_errors) / actual_count),
    }
    if published["matched_count"] != actual_count or any(
        not math.isclose(value, published[k], rel_tol=0, abs_tol=1e-8) for k, value in computed.items()
    ):
        raise ValueError("The published scores do not match the saved inputs")
    request = evaluation.get("request", {})
    operation = manifest.get("fit_binding_operation")
    if operation is not None:
        edit = get_json(
            client, f"/api/v1/studies/executions/{evaluation_id}/output-edits/by-handle/{operation}"
        )
        if (
            edit["execution_id"] != evaluation_id
            or edit["phase"] != "completed"
            or edit.get("accepted_revision") != evaluation["output_revision"]
            or edit["request"]["kind"] != "report"
        ):
            raise ValueError("The fit-binding edit has no matching accepted output revision")
        request = edit["request"]["report"]
        replaced = {item.get("response_name") for item in request["replace"]}
        if not {"DailyForecasts", "ForecastAccuracy"} <= replaced:
            raise ValueError("The fit-binding edit does not publish both forecast tables")
    primary = request.get("source_execution_id") == fit_id and "TrainingFit" in (
        request.get("input_tables") or []
    )
    additional = any(
        item.get("source_execution_id") == fit_id and "TrainingFit" in (item.get("tables") or [])
        for item in request.get("additional_sources") or []
    )
    fit_bound = primary or additional
    if operation is not None and not fit_bound:
        raise ValueError("The published report edit did not bind the selected saved fit")
    return {
        "fit_execution": fit_id, "evaluation_execution": evaluation_id, "matched_count": actual_count,
        "first_target": dates[2].isoformat(), "last_target": dates[-1].isoformat(),
        **computed, "saved_fit_binding_present": fit_bound, "fit_binding_operation": operation,
        "retained_bar_sha256": digests,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="Local manifest of exact, owned saved execution IDs")
    parser.add_argument("--env", choices=("dev", "local", "local-up"), default="dev")
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text())
    if manifest["environment"] != args.env:
        parser.error("The manifest belongs to a different environment")
    check = {"RE01": verify_re01, "RE04": verify_re04}[manifest["case"]]
    profile = Stack.load(ROOT / "environments.toml", args.env)
    with httpx.Client(base_url=profile.backend_url,
                      headers={"Authorization": profile.bearer()}, timeout=20) as client:
        result = check(client, manifest)
    print(json.dumps({"case": manifest["case"], "environment": args.env, **result}, indent=2))


if __name__ == "__main__":
    main()
