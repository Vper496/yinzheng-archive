"""Run the current functional review pipeline with real model providers only."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import threading
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.agents import coverage_review, llm, scoped_review  # noqa: E402
from app.config import MODEL_ROUTES, llm_ready  # noqa: E402
from app.orchestrator import RunOutcome, load_rules, review_iter  # noqa: E402
from app.schemas import Material  # noqa: E402

_BUILDER_TASKS = {"extract", "conflicts", "procedure", "element_relation"}
_AUDITOR_TASKS = {
    "source_check",
    "reason_check",
    "triage",
    "dedup",
    "coverage_semantic_review",
}
_REQUIRED_STAGES = (
    "builder",
    "structural_auditor",
    "reconciler",
    "scoped_review",
    "adjudicator",
    "coverage_review",
    "corroboration",
    "checkpoint_persistence",
    "run",
)


def _task_name(role: str, system: str) -> str:
    match = re.search(r"\[functional:([^]]+)\]", system)
    if match:
        return match.group(1)
    known_systems = {
        scoped_review.SOURCE_SYSTEM: "source_check",
        scoped_review.REASON_SYSTEM: "reason_check",
        scoped_review.TRIAGE_SYSTEM: "triage",
        scoped_review.DEDUP_SYSTEM: "dedup",
    }
    if role == "auditor" and system == coverage_review.SYSTEM:
        return "coverage_semantic_review"
    return known_systems.get(
        system, "jev_fallback" if role in {"builder", "auditor"} else "unknown"
    )


def _has_real_http_attempt(call: dict) -> bool:
    attempts = call.get("stream_attempts")
    return isinstance(attempts, list) and any(
        isinstance(attempt, dict) and attempt.get("http_attempted") is True for attempt in attempts
    )


def _is_real_call(call: dict, role: str) -> bool:
    if role not in MODEL_ROUTES:
        return False
    return (
        call.get("role") == role
        and call.get("status") == "complete"
        and call.get("provider") == MODEL_ROUTES[role].provider
        and call.get("mock") is False
        and call.get("cached") is False
        and _has_real_http_attempt(call)
    )


def _role_evidence(role: str, calls: list[dict], stage_statuses: dict) -> dict:
    required_stages = (
        ("builder",)
        if role == "builder"
        else ("structural_auditor", "scoped_review", "coverage_review")
    )
    allowed_tasks = _BUILDER_TASKS if role == "builder" else _AUDITOR_TASKS
    role_calls = [call for call in calls if call.get("role") == role]
    live_calls = [call for call in role_calls if _is_real_call(call, role)]
    task_calls = [call for call in live_calls if call.get("task") in allowed_tasks]
    stage_evidence = {name: stage_statuses.get(name, "missing") for name in required_stages}
    stages_complete = all(value == "complete" for value in stage_evidence.values())
    return {
        "status": "complete" if stages_complete and task_calls else "incomplete",
        "stages": stage_evidence,
        "observed_calls": len(role_calls),
        "real_http_calls": len(live_calls),
        "legal_task_calls": len(task_calls),
        "observed_tasks": sorted({str(call.get("task", "unknown")) for call in role_calls}),
    }


def _lifecycle_complete(stage_statuses: dict) -> bool:
    return all(stage_statuses.get(name) == "complete" for name in _REQUIRED_STAGES)


def _outcome_fields(
    outcome: RunOutcome | None, checkpoint: dict | None, checkpoint_count: int
) -> dict:
    if outcome is None:
        saved_checkpoint = checkpoint or {}
        partial = {
            "findings": [],
            "pending_review": [],
            "coverage": [],
            "search_logs": [],
            "fact_registry": saved_checkpoint.get("fact_registry"),
            "candidate_drafts": saved_checkpoint.get("candidate_drafts", []),
            "coverage_drafts": saved_checkpoint.get("coverage_drafts", []),
        }
        return {
            "completion_status": "incomplete",
            "stage_statuses": saved_checkpoint.get("stage_statuses", {}),
            "snapshot": {},
            "checkpoint": saved_checkpoint,
            "checkpoint_count": checkpoint_count,
            "partial_results": partial,
            "audit": {},
        }

    def dump(value):
        if hasattr(value, "model_dump"):
            return value.model_dump(mode="json")
        if isinstance(value, list):
            return [dump(item) for item in value]
        if isinstance(value, dict):
            return {key: dump(item) for key, item in value.items()}
        return value

    partial = {
        "findings": dump(outcome.findings),
        "pending_review": dump(outcome.pending_review),
        "coverage": dump(outcome.coverage),
        "search_logs": dump(outcome.search_logs),
        "fact_registry": dump(outcome.fact_registry),
        "candidate_drafts": [],
        "coverage_drafts": [],
    }
    return {
        "completion_status": outcome.completion_status,
        "stage_statuses": dump(outcome.stage_statuses),
        "snapshot": dump(outcome.result_snapshot),
        "checkpoint": checkpoint or {},
        "checkpoint_count": checkpoint_count,
        "partial_results": partial,
        "audit": dump(outcome.record),
    }


def _real_review_completed(
    error: str,
    outcome: RunOutcome | None,
    calls: list[dict],
    role_evidence: dict,
) -> bool:
    statuses = outcome.stage_statuses if outcome is not None else {}
    return (
        not error
        and outcome is not None
        and outcome.completion_status == "complete"
        and _lifecycle_complete(statuses)
        and all(evidence["status"] == "complete" for evidence in role_evidence.values())
        and all(_is_real_call(call, call.get("role", "")) for call in calls)
    )


def _dual_live_completed(
    error: str,
    outcome: RunOutcome | None,
    calls: list[dict],
    role_evidence: dict,
) -> bool:
    return _real_review_completed(error, outcome, calls, role_evidence)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--crime-id", required=True)
    parser.add_argument("--prereg-commit", required=True)
    parser.add_argument("--input-sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--responses", type=Path, required=True)
    args = parser.parse_args()
    fixture = args.fixture.resolve()
    if subprocess.run(
        ["git", "diff", "--quiet", args.prereg_commit, "--", str(fixture)], cwd=ROOT, check=False
    ).returncode:
        raise SystemExit("Fixture differs from preregistration")
    materials = [
        Material.model_validate(item).model_dump(mode="json")
        for item in json.loads((fixture / "materials.json").read_text(encoding="utf-8"))
    ]
    digest = hashlib.sha256(
        json.dumps(materials, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    if digest != args.input_sha256:
        raise SystemExit("Input SHA-256 differs")
    if not all(llm_ready()[role] for role in ("builder", "auditor")):
        raise SystemExit("Both real providers are required")
    if args.output.exists() or args.responses.exists():
        raise SystemExit("Use new report paths")
    args.responses.parent.mkdir(parents=True, exist_ok=True)
    args.responses.touch(exist_ok=False)
    original_chat = llm.chat
    lock = threading.Lock()
    calls = []

    def measured(role, system, user, **kwargs):
        if kwargs.get("force_mock") or kwargs.get("fixture"):
            raise RuntimeError("Dual-live run cannot use fixtures or Mock")
        task = _task_name(role, system)
        begun = time.monotonic()
        with lock:
            call = {
                "id": len(calls) + 1,
                "role": role,
                "task": task,
                "cached": False,
                "status": "started",
                "prompt_sha256": hashlib.sha256((system + "\n" + user).encode()).hexdigest(),
                "prompt_chars": len(system) + len(user),
            }
            calls.append(call)
        print(f"call {call['id']} {role}/{task} start", flush=True)
        try:
            reply = original_chat(role, system, user, **kwargs)
            if reply.mock or reply.provider != MODEL_ROUTES[role].provider:
                raise RuntimeError("Dual-live model route was not real")
            with lock:
                call.update(
                    status="complete",
                    provider=reply.provider,
                    model=reply.model,
                    mock=reply.mock,
                    elapsed_s=round(time.monotonic() - begun, 2),
                    stream_attempts=getattr(reply, "stream_attempts", []),
                )
                with args.responses.open("a", encoding="utf-8") as handle:
                    handle.write(
                        json.dumps({**call, "reply": reply.__dict__}, ensure_ascii=False) + "\n"
                    )
            print(f"call {call['id']} complete", flush=True)
            return reply
        except Exception as exc:
            with lock:
                call.update(
                    status="failed",
                    error=f"{type(exc).__name__}: {str(exc)[:180]}",
                    elapsed_s=round(time.monotonic() - begun, 2),
                    stream_attempts=getattr(exc, "stream_attempts", []),
                )
            raise

    llm.chat = measured
    events = []
    outcome = None
    error = ""
    checkpoints = {"latest": None, "count": 0}
    begun = time.monotonic()

    def persist_checkpoint(value: dict) -> bool:
        checkpoints["latest"] = value
        checkpoints["count"] += 1
        return True

    try:
        for item in review_iter(
            materials,
            load_rules(ROOT / "data/standards/element_rules.yaml"),
            args.crime_id,
            "BLIND",
            mock=False,
            run_id="dual-live-" + datetime.now(UTC).strftime("%Y%m%d%H%M%S"),
            scoped_review_enabled=True,
            functional_builder_enabled=True,
            checkpoint_callback=persist_checkpoint,
        ):
            if isinstance(item, RunOutcome):
                outcome = item
            else:
                events.append(item.model_dump(mode="json"))
    except Exception as exc:
        error = f"{type(exc).__name__}: {str(exc)[:300]}"
    finally:
        llm.chat = original_chat

    outcome_fields = _outcome_fields(outcome, checkpoints["latest"], checkpoints["count"])
    stage_statuses = outcome_fields["stage_statuses"]
    role_evidence = {
        role: _role_evidence(role, calls, stage_statuses) for role in ("builder", "auditor")
    }
    pipeline_completed = outcome is not None
    real_review_completed = _real_review_completed(error, outcome, calls, role_evidence)
    report = {
        "purpose": "preregistered dual-live synthetic diagnostic, not contest evaluation",
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "preregistration_commit": args.prereg_commit,
        "commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "code_sha256": {
            p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest()
            for p in (
                "app/agents/functional_builder.py",
                "app/agents/scoped_review.py",
                "app/agents/coverage_review.py",
                "app/agents/llm.py",
                "app/orchestrator.py",
                "app/api/app.py",
                "app/jev/gates.py",
            )
        },
        "input": {
            "crime_id": args.crime_id,
            "sha256": digest,
            "materials": len(materials),
            "documents": len({m["source_file"] for m in materials}),
        },
        "pipeline_completed": pipeline_completed,
        "completion_status": outcome_fields["completion_status"],
        "stage_statuses": stage_statuses,
        "role_evidence": role_evidence,
        "scoped_review_status": stage_statuses.get("scoped_review", "missing"),
        "coverage_review_status": stage_statuses.get("coverage_review", "missing"),
        "real_review_completed": real_review_completed,
        "dual_live_completed": _dual_live_completed(error, outcome, calls, role_evidence),
        "snapshot": outcome_fields["snapshot"],
        "checkpoint": outcome_fields["checkpoint"],
        "checkpoint_count": outcome_fields["checkpoint_count"],
        "partial_results": outcome_fields["partial_results"],
        "error": error,
        "elapsed_s": round(time.monotonic() - begun, 2),
        "model_calls": calls,
        "counts_by_provider": dict(Counter(c.get("provider", "failed") for c in calls)),
        "findings": outcome_fields["partial_results"]["findings"],
        "pending_review": outcome_fields["partial_results"]["pending_review"],
        "coverage": outcome_fields["partial_results"]["coverage"],
        "audit": outcome_fields["audit"],
        "events": events,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        "pipeline_completed",
        report["pipeline_completed"],
        "completion_status",
        report["completion_status"],
        "role_evidence",
        json.dumps(role_evidence, ensure_ascii=False),
        "real_review_completed",
        real_review_completed,
        "dual_live_completed",
        report["dual_live_completed"],
        "error",
        error,
        flush=True,
    )
    if error:
        raise SystemExit(error)


if __name__ == "__main__":
    main()
