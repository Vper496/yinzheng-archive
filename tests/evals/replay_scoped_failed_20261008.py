"""Freeze historical failed candidates read-only, then optionally replay only Scoped.

Freezing never imports the API or RunStore. Execution is opt-in and uses environment
credentials. Candidate IDs in a two-item replay are q0/q1, mapped to historical IDs.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from pathlib import Path


def assess(result: dict) -> dict:
    stages = result.get("stage_status", {})
    candidate_states = list(result.get("candidate_status", {}).values())
    retained = len(result.get("findings", [])) + len(result.get("pending", []))
    eligible_states = sum(
        item.get("status") in {"confirmed", "pending", "duplicate"} for item in candidate_states
    )
    dedup_calls = any(item.get("stage") == "dedup" for item in result.get("call_records", []))
    allowed_skip = (
        stages.get("dedup") == "skipped"
        and retained <= 1
        and eligible_states <= 1
        and not dedup_calls
    )
    passed = (
        not result.get("error")
        and stages.get("source") == "complete"
        and stages.get("semantic") == "complete"
        and (stages.get("dedup") == "complete" or allowed_skip)
    )
    return {
        "technical_pass": passed,
        "dedup_skip_accepted": allowed_skip,
        "retained_objects": retained,
        "eligible_candidate_states": eligible_states,
        "dedup_explanation": "零或一项保留对象，无需比较重复问题"
        if allowed_skip
        else "按实际去重阶段状态验收",
        "legal_review": "仍需人工核定；技术流程通过不代表候选必须被确认",
    }


def freeze(database: Path, run_id: str) -> dict:
    with sqlite3.connect(f"file:{database.resolve().as_posix()}?mode=ro", uri=True) as db:
        row = db.execute(
            "SELECT materials_json, result_json, checkpoint_json FROM runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
    if row is None:
        raise ValueError("historical run missing")
    materials, result, checkpoint = [json.loads(text) for text in row]
    candidates = []
    for candidate_id in ("q7", "q16"):
        matches = [
            p
            for p in result["pending_review"]
            if p.get("candidate_id") == candidate_id and isinstance(p.get("original_finding"), dict)
        ]
        if len(matches) != 1:
            raise ValueError(f"ambiguous historical candidate {candidate_id}")
        candidates.append(
            {"historical_id": candidate_id, "finding": matches[0]["original_finding"]}
        )
    context = result["result_snapshot"]["rule_context"]
    crime_id = context["crime_id"]
    rule = {
        "crime_name": context["crime_name"],
        "law_ref": context["law_ref"],
        "elements": [
            {"element_id": item["element_id"], **item["requirements"]}
            for item in result["coverage"]
        ],
    }
    return {
        "historical_run_id": run_id,
        "materials": materials,
        "candidates": candidates,
        "crime_id": crime_id,
        "rules": {crime_id: rule},
        "rule_source": "historical frozen coverage requirements and rule_context; only Scoped input fields reconstructed",
        "checkpoint_sha256": hashlib.sha256(row[2].encode()).hexdigest(),
        "historical_result_sha256": hashlib.sha256(row[1].encode()).hexdigest(),
        "historical_completion_status": result["completion_status"],
        "historical_stage_statuses": result["stage_statuses"],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path)
    parser.add_argument("--run-id", default="A-843aad54")
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--reassess", action="store_true")
    args = parser.parse_args()
    if args.reassess:
        if not args.input or args.input.resolve() == args.output.resolve():
            parser.error("reassessment requires input and a different output path")
        original = args.input.read_bytes()
        result = json.loads(original)
        report = {
            "source_result_sha256": hashlib.sha256(original).hexdigest(),
            "original_technical_pass": result.get("technical_pass"),
            "historical_run_id": result.get("historical_run_id"),
            "stage_status": result.get("stage_status"),
            "calls": result.get("calls"),
            "replay_id_mapping": result.get("replay_id_mapping"),
            **assess(result),
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=True))
        return
    if args.database:
        data = freeze(args.database, args.run_id)
    elif args.input:
        data = json.loads(args.input.read_text(encoding="utf-8"))
    else:
        parser.error("--database or --input required")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if not args.execute:
        args.output.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        print(
            json.dumps(
                {
                    "frozen": True,
                    "historical_ids": [x["historical_id"] for x in data["candidates"]],
                    "materials": len(data["materials"]),
                }
            )
        )
        return
    roots = [Path.cwd(), *Path(__file__).resolve().parents]
    repository = next(
        (root for root in roots if (root / "app/agents/scoped_review.py").is_file()), None
    )
    if repository is not None:
        sys.path.insert(0, str(repository))
    from app.agents import llm, scoped_review
    from app.schemas import Finding

    findings = [Finding.model_validate(x["finding"]) for x in data["candidates"]]
    events = []
    model_calls = 0

    def bounded_chat(*args, **kwargs):
        nonlocal model_calls
        if model_calls >= 12:
            raise RuntimeError("replay model call budget exhausted")
        model_calls += 1
        return llm.chat(*args, **kwargs)

    outcome = scoped_review.review(
        findings,
        data["materials"],
        data["rules"],
        data["crime_id"],
        deadline_seconds=240,
        chat_fn=bounded_chat,
        progress_callback=events.append,
    )
    result = {
        "historical_run_id": data["historical_run_id"],
        "replay_id_mapping": {
            f"q{i}": item["historical_id"] for i, item in enumerate(data["candidates"])
        },
        "stage_status": outcome.stage_status,
        "candidate_status": outcome.candidate_status,
        "call_records": outcome.call_records,
        "calls": outcome.calls,
        "error": outcome.error,
        "findings": [f.model_dump(mode="json") for f in outcome.findings],
        "pending": outcome.pending,
        "events": events,
    }
    result.update(assess(result))
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {k: result[k] for k in ["technical_pass", "stage_status", "calls", "replay_id_mapping"]}
        )
    )


if __name__ == "__main__":
    main()
