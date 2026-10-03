"""Freeze, run and score the same three cases, without leaking expectations into prompts."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app import config  # noqa: E402
from app.agents import llm  # noqa: E402
from app.jev import client as jev_client  # noqa: E402
from app.jev import transport as jev_transport  # noqa: E402
from app.jev.context_router import RoutingPolicy  # noqa: E402
from app.schemas import Material  # noqa: E402
from tests.evals import run_dual_live  # noqa: E402

SUITE_PATH = ROOT / "tests/evals/benchmark/suite.json"
RESULTS = ROOT / "tests/evals/results/benchmark"


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_new(path: Path, data: Any) -> None:
    with path.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def runtime_settings(case_workers: int) -> dict:
    return {
        "model_routes": {role: asdict(route) for role, route in config.MODEL_ROUTES.items()},
        "jev_model": os.environ.get("JEV_MODEL", jev_client.DEFAULT_MODEL),
        "jev_timeout_s": jev_client.TIMEOUT_S,
        "routing_policy": asdict(RoutingPolicy()),
        "transport_settings": jev_transport.settings(),
        "case_workers": case_workers,
    }


def freeze_drift(frozen: dict) -> list[str]:
    drift = [
        name
        for name, digest in frozen["source_sha256"].items()
        if not (ROOT / name).is_file() or sha256(ROOT / name) != digest
    ]
    frozen_workers = frozen.get("runtime_settings", {}).get("case_workers")
    if (
        not isinstance(frozen_workers, int)
        or isinstance(frozen_workers, bool)
        or frozen_workers < 1
        or runtime_settings(frozen_workers) != frozen["runtime_settings"]
    ):
        drift.append("runtime_settings")
    return drift


def allowed_verdicts(description: str) -> set[str]:
    # Parenthesized explanations can explicitly forbid a label; they are not allowed values.
    values = set(description.split("（", 1)[0].split("或"))
    legal = {"covered", "partial", "missing", "not_applicable", "disputed"}
    if not values or not values <= legal:
        raise ValueError("Unknown coverage expectation")
    return values


def output_inventory(report: dict) -> dict[str, dict]:
    result = {}
    for group, key in (("confirmed", "findings"), ("pending", "pending_review")):
        for index, item in enumerate(report[key]):
            # Stable row IDs avoid assuming upstream finding IDs are unique or always present.
            result[f"{group}:{index}"] = item
    return result


def report_code_matches(frozen: dict, report: dict) -> bool:
    normalized = {key.replace("\\", "/"): value for key, value in frozen["source_sha256"].items()}
    return bool(report["code_sha256"]) and all(
        normalized.get(name.replace("\\", "/")) == digest
        for name, digest in report["code_sha256"].items()
    )


def quality_score(expected: dict, report: dict, review: dict | None) -> dict:
    inventory = output_inventory(report)
    if review is None:
        return {"status": "awaiting_review", "passed": False}
    required = {issue["id"] for issue in expected["expected_issues"]}
    matches = review.get("issue_checks", [])
    if {m["expected_id"] for m in matches} != required or len(matches) != len(required):
        raise ValueError("Every expected issue needs exactly one review entry")
    matched = []
    detected_confirmed = detected_pending = 0
    failures = []
    for match in matches:
        outputs = match.get("output_ids", [])
        if (
            not isinstance(match.get("supported"), bool)
            or not match.get("evidence")
            or len(set(outputs)) != len(outputs)
            or any(key not in inventory for key in outputs)
        ):
            raise ValueError("Invalid issue match or evidence")
        if not match["supported"] or len(outputs) != 1:
            failures.append("missing_or_duplicated:" + match["expected_id"])
        else:
            detected_confirmed += outputs[0].startswith("confirmed:")
            detected_pending += outputs[0].startswith("pending:")
        matched.extend(outputs)
    if len(matched) != len(set(matched)):
        failures.append("independent_issues_merged")
    extras = review.get("extra_issue_checks", [])
    unmatched = set(inventory) - set(matched)
    if {e["output_id"] for e in extras} != unmatched or len(extras) != len(unmatched):
        raise ValueError("Every unmatched output needs a disposition")
    false_positives = unresolved_extras = 0
    for extra in extras:
        if extra.get("disposition") not in {
            "supported_extra",
            "false_positive",
            "unresolved",
        } or not extra.get("evidence"):
            raise ValueError("Invalid extra issue assessment")
        false_positives += extra["disposition"] == "false_positive"
        unresolved_extras += extra["disposition"] == "unresolved"
    if false_positives or unresolved_extras:
        failures.append("extra_false_or_unresolved_issues")
    if not required and inventory:
        failures.append("clean_case_has_issues")
    forbidden = review.get("forbidden_checks", [])
    if {r["index"] for r in forbidden} != set(range(len(expected["forbidden"]))) or len(
        forbidden
    ) != len(expected["forbidden"]):
        raise ValueError("Every forbidden inference needs a review entry")
    checks = forbidden + [review.get("duplicate_check", {})]
    notes = review.get("note_checks", [])
    if {r["element_id"] for r in notes} != set(expected["coverage"]) or len(notes) != len(
        expected["coverage"]
    ):
        raise ValueError("Every coverage note needs a review entry")
    checks += notes
    if any(not isinstance(r.get("passed"), bool) or not r.get("evidence") for r in checks):
        raise ValueError("Review checks need explicit booleans and evidence")
    if any(not r["passed"] for r in forbidden):
        failures.append("forbidden_inference")
    if not review["duplicate_check"]["passed"]:
        failures.append("duplicate_issues")
    if any(not r["passed"] for r in notes):
        failures.append("unsupported_coverage_note")
    return {
        "status": "reviewed",
        "passed": not failures,
        "failures": failures,
        "expected_issues": len(required),
        "detected_confirmed": detected_confirmed,
        "detected_pending": detected_pending,
        "false_positives": false_positives,
        "unresolved_extras": unresolved_extras,
    }


def automatic_checks(report: dict, expected: dict) -> dict:
    verdicts = {item["element_id"]: item["verdict"] for item in report["coverage"]}
    coverage_ok = (
        set(verdicts) == set(expected["coverage"])
        and len(verdicts) == len(report["coverage"])
        and all(
            verdicts[key] in allowed_verdicts(description)
            for key, description in expected["coverage"].items()
        )
    )
    stage_statuses = report.get("stage_statuses")
    stage_statuses = stage_statuses if isinstance(stage_statuses, dict) else {}
    model_calls = report.get("model_calls")
    model_calls = model_calls if isinstance(model_calls, list) else []
    role_evidence = {
        role: run_dual_live._role_evidence(role, model_calls, stage_statuses)
        for role in ("builder", "auditor")
    }
    complete_statuses = run_dual_live._lifecycle_complete(stage_statuses)
    completion_status = report.get("completion_status", "missing")
    completion_ok = (
        completion_status == "complete"
        and complete_statuses
        and bool(report.get("pipeline_completed"))
        and all(value["status"] == "complete" for value in role_evidence.values())
        and all(run_dual_live._is_real_call(call, call.get("role", "")) for call in model_calls)
        and not report.get("error")
    )
    snapshot = report.get("snapshot")
    qualifications = snapshot.get("review_qualifications") if isinstance(snapshot, dict) else None
    legal_qualification_status = _legal_qualification_status(qualifications)
    return {
        "passed": completion_ok and coverage_ok,
        "pipeline_ok": completion_ok,
        "completion_status": completion_status,
        "completion_ok": completion_ok,
        "stage_statuses": stage_statuses,
        "role_evidence": role_evidence,
        "coverage_ok": coverage_ok,
        "coverage": verdicts,
        "legal_qualification_status": legal_qualification_status,
    }


def _legal_qualification_status(qualifications: Any) -> str:
    if not isinstance(qualifications, dict) or not qualifications:
        return "unavailable"
    entries = [value for value in qualifications.values() if isinstance(value, dict)]
    if not entries:
        return "unavailable"
    if any(value.get("rule_status") != "reviewable" for value in entries):
        return "rules_unreviewed"
    if any(
        value.get("human_approval_required", True) or value.get("approval_status") != "approved"
        for value in entries
    ):
        return "human_review_pending"
    return "approved"


def _http_result_record(response: Any) -> Any:
    """Preserve the current typed HTTP return value in JSONL observations."""
    if all(hasattr(response, field) for field in ("payload", "status_code", "usage")):
        return {
            "payload": response.payload,
            "status_code": response.status_code,
            "usage": response.usage,
        }
    return response


def _http_payload_usage(response: Any) -> dict:
    if not isinstance(response, dict):
        return {}
    payload = response.get("payload")
    if isinstance(payload, dict) and isinstance(payload.get("usage"), dict):
        return payload["usage"]
    usage = response.get("usage")
    return usage if isinstance(usage, dict) else {}


def _selected_cases(suite: dict, requested: list[str] | None) -> list[str]:
    available = suite.get("cases")
    if not isinstance(available, list) or not available:
        raise ValueError("Benchmark suite has no cases")
    if not requested:
        return list(available)
    if len(set(requested)) != len(requested):
        raise ValueError("A case can only be selected once")
    unknown = set(requested) - set(available)
    if unknown:
        raise ValueError("Unknown benchmark case: " + ", ".join(sorted(unknown)))
    selected = set(requested)
    return [case for case in available if case in selected]


def _actual_case_workers(suite: dict, cases: list[str]) -> int:
    configured = suite.get("case_workers")
    if not isinstance(configured, int) or isinstance(configured, bool) or configured < 1:
        raise ValueError("Benchmark case_workers must be a positive integer")
    if not cases:
        raise ValueError("At least one benchmark case must be selected")
    return min(configured, len(cases))


def _transport_blocked(directory: Path) -> None:
    if (directory / "provider-stop.json").exists():
        raise RuntimeError("Benchmark stopped after provider authentication/budget error")


def run_case(directory: Path, case: str) -> None:
    frozen = read_json(directory / "freeze.json")
    if freeze_drift(frozen):
        raise SystemExit("Frozen source or model configuration changed before this case")
    lock = threading.Lock()
    calls = []
    originals = (jev_transport.perform_http, llm.chat)

    def stop_on_auth(error: Exception) -> None:
        if jev_transport.transient_error(error):
            return
        response = getattr(error, "response", None)
        status = getattr(response, "status_code", None)
        attempts = getattr(error, "stream_attempts", [])
        statuses = {a.get("http_status") for a in attempts} | {status}
        if statuses & {401, 402, 403}:
            marker = directory / "provider-stop.json"
            try:
                write_new(
                    marker,
                    {
                        "case": case,
                        "statuses": sorted(s for s in statuses if isinstance(s, int)),
                        "reason": "authentication_or_budget",
                        "metadata": jev_transport.error_metadata(response),
                        "retry_after": getattr(response, "headers", {}).get("Retry-After"),
                    },
                )
            except FileExistsError:
                pass

    def measured_transport(body: dict, timeout: float) -> Any:
        _transport_blocked(directory)
        with lock:
            entry = {
                "id": len(calls) + 1,
                "kind": "choice" if "decision" in body["questions"] else "batch",
                "model": body["model"],
                "state": body["state"],
                "questions_or_choices": body["questions"],
                "criteria": None,
                "started_at": time.time(),
                "timeout_s": timeout,
                "cached": False,
                "status": "started",
            }
            calls.append(entry)
        begun = time.monotonic()
        try:
            response = originals[0](body, timeout)
            entry.update(status="complete", response=_http_result_record(response))
            return response
        except Exception as exc:
            stop_on_auth(exc)
            response = getattr(exc, "response", None)
            entry.update(
                status="failed",
                error=type(exc).__name__,
                http_status=getattr(response, "status_code", None),
                metadata=jev_transport.error_metadata(response),
                retry_after=getattr(response, "headers", {}).get("Retry-After"),
            )
            raise
        finally:
            entry["elapsed_s"] = round(time.monotonic() - begun, 3)
            with lock, (directory / f"{case}.jev.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
            if entry["id"] % 100 == 0:
                print(f"jev {entry['id']} requests observed", flush=True)

    def guarded_chat(*args: Any, **kwargs: Any) -> Any:
        _transport_blocked(directory)
        try:
            return originals[1](*args, **kwargs)
        except Exception as exc:
            stop_on_auth(exc)
            raise

    jev_transport.perform_http = measured_transport
    llm.chat = guarded_chat
    settings = frozen["cases"][case]
    fixture = ROOT / frozen["fixture"] / case
    sys.argv = [
        "run_dual_live",
        "--fixture",
        str(fixture),
        "--crime-id",
        settings["crime_id"],
        "--prereg-commit",
        frozen["head"],
        "--input-sha256",
        settings["input_sha256"],
        "--output",
        str(directory / f"{case}.json"),
        "--responses",
        str(directory / f"{case}.calls.jsonl"),
    ]
    try:
        run_dual_live.main()
    finally:
        jev_transport.perform_http, llm.chat = originals
        write_new(
            directory / f"{case}.provenance.json",
            {
                "source_drift": freeze_drift(frozen),
                "jev_requests": len(calls),
                "jev_failed": sum(c["status"] == "failed" for c in calls),
            },
        )


def summarize(
    directory: Path, review_path: Path | None = None, *, output: str = "summary.json"
) -> dict:
    frozen = read_json(directory / "freeze.json")
    quality = read_json(review_path) if review_path else None
    if quality and (
        quality.get("freeze_sha256") != sha256(directory / "freeze.json")
        or quality.get("report_sha256")
        != {case: sha256(directory / f"{case}.json") for case in frozen["cases"]}
    ):
        raise ValueError("Quality review refers to different frozen reports")
    cases = {}
    for case, settings in frozen["cases"].items():
        report_path = directory / f"{case}.json"
        if not report_path.exists():
            cases[case] = {
                "passed": False,
                "error": "missing_report",
                "completion_status": "missing",
                "legal_qualification_status": "unavailable",
            }
            continue
        report = read_json(report_path)
        expected = read_json(ROOT / frozen["fixture"] / case / "expectations.json")
        automatic = automatic_checks(report, expected)
        provenance_path = directory / f"{case}.provenance.json"
        provenance = (
            read_json(provenance_path)
            if provenance_path.exists()
            else {"source_drift": ["missing_case_provenance"]}
        )
        reply_path = directory / f"{case}.calls.jsonl"
        replies = (
            [json.loads(line) for line in reply_path.read_text(encoding="utf-8").splitlines()]
            if reply_path.exists()
            else []
        )
        complete = [c for c in report["model_calls"] if c.get("status") == "complete"]
        provenance_ok = (
            not provenance["source_drift"]
            and report["input"]["sha256"] == settings["input_sha256"]
            and {c["id"] for c in complete} == {c["id"] for c in replies}
            and len(replies) == len(complete)
            and report_code_matches(frozen, report)
        )
        review = quality_score(expected, report, quality["cases"].get(case) if quality else None)
        events = [
            e["payload"] for e in report["events"] if e["payload"].get("mode") == "context_routing"
        ]
        jev_path = directory / f"{case}.jev.jsonl"
        jev_calls = (
            [json.loads(line) for line in jev_path.read_text(encoding="utf-8").splitlines()]
            if jev_path.exists()
            else []
        )
        observed_costs = [
            _http_payload_usage(c.get("response")).get("cost")
            for c in jev_calls
            if c["status"] == "complete"
        ]
        costs = [
            c
            for c in observed_costs
            if isinstance(c, (int, float)) and not isinstance(c, bool) and math.isfinite(c)
        ]
        token_totals = Counter()
        for call in report["model_calls"]:
            for attempt in call.get("stream_attempts", []):
                usage = attempt.get("usage", {})
                for field in ("prompt_tokens", "completion_tokens"):
                    if isinstance(usage.get(field), int):
                        token_totals[field] += usage[field]
        cases[case] = {
            "passed": automatic["passed"] and provenance_ok and review["passed"],
            "automatic": automatic,
            "completion_status": automatic["completion_status"],
            "stage_statuses": automatic["stage_statuses"],
            "legal_qualification_status": automatic["legal_qualification_status"],
            "provenance_ok": provenance_ok,
            "quality": review,
            "pipeline_completed": report["pipeline_completed"],
            "scoped_status": report["scoped_review_status"],
            "coverage_status": report["coverage_review_status"],
            "error": report["error"],
            "findings": len(report["findings"]),
            "pending": len(report["pending_review"]),
            "chat_calls": report["counts_by_provider"],
            "elapsed_s": report["elapsed_s"],
            "jev_requests": len(jev_calls),
            "jev_failed_requests": sum(c["status"] == "failed" for c in jev_calls),
            "routing_packets": len(events),
            "degraded_routing_packets": sum(bool(e["degraded"]) for e in events),
            "routing_fallback_calls": sum(e.get("fallback_calls", 0) for e in events),
            "routing_cache_hits": sum(e.get("cache_hits", 0) for e in events),
            "routing_fallback_cache_hits": sum(e.get("fallback_cache_hits", 0) for e in events),
            "observed_chat_tokens": dict(token_totals),
            "observed_jev_cost_usd": sum(costs) if costs else None,
            "jev_cost_responses": len(costs),
            "total_cost_usd": None,
            "packet_sizes": [
                {
                    "target": e["target"],
                    "input": e["input_count"],
                    "selected": e["selected_count"],
                    "delivered": e.get("delivered_count", e.get("delivered_material_count")),
                }
                for e in events
            ],
            "report": str(report_path.relative_to(ROOT)),
        }
    drift = freeze_drift(frozen)
    result = {
        "suite_id": frozen["suite_id"],
        "run": directory.name,
        "frozen_head": frozen["head"],
        "source_drift": drift,
        "quality_review": "complete" if quality else "awaiting_review",
        "passed": not drift and all(c["passed"] for c in cases.values()),
        "cases": cases,
        "cost_note": "Only observed provider usage.cost for Jev; missing responses and chat billing are not estimated.",
    }
    write_new(directory / output, result)
    return result


def run_suite(label: str, requested_cases: list[str] | None = None) -> None:
    if not label.isalnum():
        raise SystemExit("Run label must contain only letters and numbers")
    suite = read_json(SUITE_PATH)
    try:
        cases = _selected_cases(suite, requested_cases)
        case_workers = _actual_case_workers(suite, cases)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    fixture = ROOT / suite["fixture"]
    manifest = read_json(fixture / "manifest.json")
    for case in cases:
        expected = manifest["cases"][case]
        materials = [
            Material.model_validate(m).model_dump(mode="json")
            for m in read_json(fixture / case / "materials.json")
        ]
        digest = hashlib.sha256(
            json.dumps(materials, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest()
        if (
            digest != expected["input_sha256"]
            or sha256(fixture / case / "expectations.json") != expected["expectations_sha256"]
        ):
            raise SystemExit("Benchmark fixture or expectations changed")
    if not all(config.llm_ready()[role] for role in ("builder", "auditor")) or not os.environ.get(
        "OPENROUTER_API_KEY"
    ):
        raise SystemExit("Real GLM, DeepSeek and Jev credentials are required")
    directory = RESULTS / label
    directory.mkdir(parents=True, exist_ok=False)
    files = {
        *ROOT.glob("app/**/*.py"),
        *ROOT.glob("data/standards/*.*"),
        *fixture.rglob("*"),
        *ROOT.glob("tests/evals/*.py"),
        SUITE_PATH,
    }
    frozen = {
        "suite_id": suite["suite_id"],
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "fixture": suite["fixture"],
        "cases": {case: manifest["cases"][case] for case in cases},
        "selected_cases": cases,
        "runtime_settings": runtime_settings(case_workers),
        "suite": suite,
        "source_sha256": {
            p.relative_to(ROOT).as_posix(): sha256(p) for p in sorted(files) if p.is_file()
        },
    }
    write_new(directory / "freeze.json", frozen)
    outcomes = {}

    def launch(case: str) -> tuple[str, int]:
        command = [
            sys.executable,
            "-X",
            "utf8",
            str(Path(__file__)),
            "case",
            "--directory",
            str(directory),
            "--case",
            case,
        ]
        with (
            (directory / f"{case}.log").open("x", encoding="utf-8") as log,
            subprocess.Popen(
                command,
                cwd=ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ) as process,
        ):
            assert process.stdout is not None
            for line in process.stdout:
                log.write(line)
                log.flush()
                print(f"{case}: {line.rstrip()}", flush=True)
            code = process.wait()
        return case, code

    try:
        with ThreadPoolExecutor(max_workers=case_workers) as pool:
            outcomes = dict(pool.map(launch, cases))
    finally:
        write_new(
            directory / "execution.json",
            {"exit_codes": outcomes, "source_drift": freeze_drift(frozen), "attempts_per_case": 1},
        )
        summary = summarize(directory)
        print(
            json.dumps(
                {
                    "run": label,
                    "exit_codes": outcomes,
                    "source_drift": summary["source_drift"],
                    "quality_review": summary["quality_review"],
                },
                ensure_ascii=False,
            ),
            flush=True,
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("--run", required=True)
    run.add_argument("--case", action="append", dest="single_cases")
    run.add_argument("--cases", nargs="+", dest="multiple_cases")
    case = sub.add_parser("case")
    case.add_argument("--directory", type=Path, required=True)
    case.add_argument("--case", required=True)
    score = sub.add_parser("score")
    score.add_argument("--directory", type=Path, required=True)
    score.add_argument("--review", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "run":
        run_suite(args.run, [*(args.single_cases or []), *(args.multiple_cases or [])])
    elif args.command == "case":
        run_case(args.directory, args.case)
    else:
        result = summarize(args.directory, args.review, output="scored-summary.json")
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
