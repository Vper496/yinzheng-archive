"""Run both functional model paths live; no replay or Mock options exist."""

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

from app.agents import llm, scoped_review  # noqa: E402
from app.config import MODEL_ROUTES, llm_ready  # noqa: E402
from app.orchestrator import RunOutcome, load_rules, review_iter  # noqa: E402
from app.schemas import Material  # noqa: E402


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
        task_match = re.search(r"\[functional:([^]]+)\]", system)
        task = (
            task_match.group(1)
            if task_match
            else {
                scoped_review.SOURCE_SYSTEM: "source_check",
                scoped_review.REASON_SYSTEM: "reason_check",
                scoped_review.TRIAGE_SYSTEM: "triage",
                scoped_review.DEDUP_SYSTEM: "dedup",
            }.get(system, "review_or_gate")
        )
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
                )
                with args.responses.open("a", encoding="utf-8") as handle:
                    handle.write(
                        json.dumps({**call, "reply": reply.__dict__}, ensure_ascii=False) + "\n"
                    )
            print(f"call {call['id']} complete", flush=True)
            return reply
        except Exception as exc:
            with lock:
                call.update(status="failed", error=f"{type(exc).__name__}: {str(exc)[:180]}")
            raise

    llm.chat = measured
    events = []
    outcome = None
    error = ""
    begun = time.monotonic()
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
        ):
            if isinstance(item, RunOutcome):
                outcome = item
            else:
                events.append(item.model_dump(mode="json"))
        if outcome is None:
            raise RuntimeError("Pipeline did not finish")
        completed = [
            e
            for e in events
            if e["stage"] == "auditor"
            and e["event_type"] == "stage_completed"
            and e["payload"].get("mode") == "scoped"
        ]
        if not completed or not completed[-1]["payload"].get("performed"):
            raise RuntimeError("Real scoped review did not complete")
        expected_tasks = Counter(
            {
                "extract": len({m["source_file"] for m in materials}),
                "conflicts": 1,
                "procedure": 1,
                "assemble": 1,
                "rule_assignment": 1,
                "element": len(
                    load_rules(ROOT / "data/standards/element_rules.yaml")[args.crime_id][
                        "elements"
                    ]
                ),
            }
        )
        actual_tasks = Counter(call["task"] for call in calls if call["role"] == "builder")
        if any(actual_tasks[task] < count for task, count in expected_tasks.items()):
            raise RuntimeError("Not all real GLM functional tasks ran")
        if not any(call.get("provider") == "deepseek" for call in calls):
            raise RuntimeError("No real DeepSeek calls ran")
        if any(call["status"] != "complete" for call in calls):
            raise RuntimeError("A model call did not complete")
    except Exception as exc:
        error = f"{type(exc).__name__}: {str(exc)[:300]}"
    finally:
        llm.chat = original_chat
    paths = [
        "app/agents/functional_builder.py",
        "app/agents/scoped_review.py",
        "app/agents/llm.py",
        "app/orchestrator.py",
        "app/api/app.py",
        "app/jev/gates.py",
    ]
    report = {
        "purpose": "preregistered dual-live synthetic diagnostic, not contest evaluation",
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "preregistration_commit": args.prereg_commit,
        "commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "code_sha256": {p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest() for p in paths},
        "input": {
            "crime_id": args.crime_id,
            "sha256": digest,
            "materials": len(materials),
            "documents": len({m["source_file"] for m in materials}),
        },
        "dual_live_completed": not error and outcome is not None,
        "error": error,
        "elapsed_s": round(time.monotonic() - begun, 2),
        "model_calls": calls,
        "counts_by_provider": dict(Counter(c.get("provider", "failed") for c in calls)),
        "findings": [f.model_dump(mode="json") for f in outcome.findings] if outcome else [],
        "pending_review": outcome.pending_review if outcome else [],
        "coverage": outcome.coverage if outcome else [],
        "audit": outcome.record.model_dump(mode="json") if outcome else {},
        "events": events,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print("dual_live_completed", report["dual_live_completed"], "error", error, flush=True)
    if error:
        raise SystemExit(error)


if __name__ == "__main__":
    main()
