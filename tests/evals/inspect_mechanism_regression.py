"""Inspect source/input provenance and final results without model calls."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests/evals/fixtures/independent_20260930"


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", required=True)
    parser.add_argument("--source-freeze", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    frozen = read_json(args.source_freeze)
    manifest = read_json(FIXTURE / "manifest.json")
    results = {
        "run": args.run,
        "source_freeze": str(args.source_freeze),
        "current_source_drift": [
            path
            for path, expected in frozen["frozen_sha256"].items()
            if digest(ROOT / path) != expected
        ],
        "cases": {},
    }
    for case, expected in manifest["cases"].items():
        path = ROOT / f"tests/evals/results/independent_20260930_{case}_{args.run}.json"
        if not path.exists():
            results["cases"][case] = {"report_missing": True}
            continue
        report = read_json(path)
        materials = read_json(FIXTURE / case / "materials.json")
        input_hash = hashlib.sha256(
            json.dumps(materials, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest()
        replies = [
            json.loads(line)
            for line in path.with_suffix(".calls.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        complete = [call for call in report["model_calls"] if call["status"] == "complete"]
        results["cases"][case] = {
            "input_matches": input_hash == expected["input_sha256"] == report["input"]["sha256"],
            "expectations_match": digest(FIXTURE / case / "expectations.json")
            == expected["expectations_sha256"],
            "report_source_drift": [
                path
                for path, sha in report["code_sha256"].items()
                if frozen["frozen_sha256"].get(path) != sha
            ],
            "status": {
                key: report[key]
                for key in (
                    "pipeline_completed",
                    "scoped_review_status",
                    "coverage_review_status",
                    "real_review_completed",
                    "dual_live_completed",
                    "error",
                    "elapsed_s",
                )
            },
            "calls": report["counts_by_provider"],
            "reply_inventory_matches": {call["id"] for call in replies}
            == {call["id"] for call in complete},
            "non_real_or_failed_calls": [
                call
                for call in report["model_calls"]
                if call["status"] != "complete" or call.get("mock") or call.get("cached")
            ],
            "findings": report["findings"],
            "pending": [
                {
                    "candidate_id": item["candidate_id"],
                    "type": item.get("proposed_type") or item["original_finding"]["type"],
                    "narrow_issue": item.get("narrow_issue"),
                    "reason": item.get("reason"),
                }
                for item in report["pending_review"]
            ],
            "coverage": report["coverage"],
            "coverage_events": [
                event["payload"]
                for event in report["events"]
                if event["payload"].get("mode") == "coverage_notes"
                or event["payload"].get("slot") == "coverage"
            ],
            "degraded_events": [
                event["payload"]
                for event in report["events"]
                if event["event_type"] == "jev_degraded"
            ],
        }
    output = json.dumps(results, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        if args.output.exists():
            raise SystemExit("Use a new digest path")
        args.output.write_text(output, encoding="utf-8")
    else:
        print(output)


if __name__ == "__main__":
    main()
