"""Check the production scoped-review module against one frozen finding."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.agents import llm, scoped_review  # noqa: E402
from app.config import llm_ready  # noqa: E402
from app.orchestrator import load_rules  # noqa: E402
from tests.evals.issue_scoped_review_pilot import _load_case  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", choices=("theft", "novel"), required=True)
    parser.add_argument("--finding-id", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    args = parser.parse_args()
    _, materials, findings, config = _load_case(args.case)
    selected = [finding for finding in findings if finding.finding_id == args.finding_id]
    if len(selected) != 1:
        raise SystemExit("Finding ID is outside the fixed candidate set")
    if args.output.exists() or args.cache.exists():
        raise SystemExit("Use new report and cache paths")
    if not llm_ready()["auditor"]:
        raise SystemExit("Real Auditor model is required")
    args.cache.parent.mkdir(parents=True, exist_ok=True)
    args.cache.touch(exist_ok=False)
    rules = load_rules(ROOT / "data/standards/element_rules.yaml")
    calls: list[dict] = []
    original_chat = llm.chat

    def measured_chat(role: str, system: str, user: str):
        begun = time.monotonic()
        prompt_sha256 = hashlib.sha256((system + "\n" + user).encode()).hexdigest()
        reply = original_chat(role, system, user)
        if reply.mock:
            raise RuntimeError("Real regression unexpectedly used a Mock response")
        with args.cache.open("a", encoding="utf-8") as handle:
            handle.write(
                json.dumps(
                    {
                        "role": role,
                        "prompt_sha256": prompt_sha256,
                        "reply": {
                            "content": reply.content,
                            "provider": reply.provider,
                            "model": reply.model,
                            "mock": reply.mock,
                        },
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
        calls.append(
            {
                "role": role,
                "provider": reply.provider,
                "model": reply.model,
                "mock": reply.mock,
                "prompt_chars": len(system) + len(user),
                "prompt_sha256": prompt_sha256,
                "elapsed_s": round(time.monotonic() - begun, 2),
            }
        )
        print(f"call {len(calls)} complete", flush=True)
        return reply

    llm.chat = measured_chat
    try:
        result = scoped_review.review(selected, materials, rules, config["crime_id"])
    finally:
        llm.chat = original_chat
    report = {
        "purpose": "frozen finding regression of production scoped review",
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "code_sha256": hashlib.sha256(
            (ROOT / "app/agents/scoped_review.py").read_bytes()
        ).hexdigest(),
        "case": args.case,
        "finding_id": args.finding_id,
        "input_sha256": config["input_sha256"],
        "source_report_sha256": config["report_sha256"],
        "calls": calls,
        "performed": result.performed,
        "error": result.error,
        "confirmed": [finding.model_dump(mode="json") for finding in result.findings],
        "pending_review": result.pending,
        "rejected": [
            {"finding_id": finding.finding_id, "reason": reason}
            for finding, reason in result.rejected
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    print("report:", args.output, "error:", result.error, flush=True)
    if result.error:
        raise SystemExit(result.error)


if __name__ == "__main__":
    main()
