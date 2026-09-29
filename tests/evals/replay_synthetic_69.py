"""One-off diagnostic replay of the six fully synthetic DOCX files.

This is not the contest detection-rate evaluation: it has no ground-truth
matching or score threshold. It records the actual pipeline output for review.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from itertools import count
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app import jev  # noqa: E402
from app.agents import llm  # noqa: E402
from app.agents.llm import LLMReply  # noqa: E402
from app.config import llm_ready  # noqa: E402
from app.ingest.parser import parse_docx  # noqa: E402
from app.orchestrator import RunOutcome, load_rules, review_iter  # noqa: E402
from app.schemas import PipelineEvent  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", type=Path, required=True)
    parser.add_argument("--session-id", required=True)
    parser.add_argument("--expected-sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--builder-cache", type=Path)
    parser.add_argument("--builder-replay-cache", type=Path)
    parser.add_argument("--auditor-cache", type=Path)
    parser.add_argument("--auditor-replay-cache", type=Path)
    parser.add_argument("--skip-jev-advisory", action="store_true")
    args = parser.parse_args()

    files = sorted(args.input_dir.glob("*.docx"))
    materials = [
        material.model_dump(mode="json")
        for index, file in enumerate(files, 1)
        for material in parse_docx(file, "BLIND", index, session_id=args.session_id)
    ]
    digest = hashlib.sha256(
        json.dumps(materials, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    if len(files) != 6 or len(materials) != 69 or digest != args.expected_sha256:
        raise SystemExit("Input differs from the original 69-material synthetic dossier")
    replay_both = args.builder_replay_cache and args.auditor_replay_cache
    if not replay_both and not all(llm_ready()[role] for role in ("builder", "auditor")):
        raise SystemExit("Real Builder and Auditor keys are both required for this replay")

    calls: list[dict] = []
    call_numbers = count(1)
    original_chat = llm.chat
    cached_builder = (
        [
            json.loads(line)
            for line in args.builder_replay_cache.read_text(encoding="utf-8").splitlines()
        ]
        if args.builder_replay_cache
        else []
    )
    cached_builder_iter = iter(cached_builder)
    cached_auditor: list[dict] = []
    if args.auditor_replay_cache:
        saved_text = args.auditor_replay_cache.read_text(encoding="utf-8")
        try:
            saved = json.loads(saved_text)
            cached_auditor = saved if isinstance(saved, list) else [saved]
        except json.JSONDecodeError:
            cached_auditor = [json.loads(line) for line in saved_text.splitlines()]
    cached_auditor_iter = iter(cached_auditor)
    if args.builder_cache:
        args.builder_cache.parent.mkdir(parents=True, exist_ok=True)
        args.builder_cache.touch(exist_ok=False)
    if args.auditor_cache:
        args.auditor_cache.parent.mkdir(parents=True, exist_ok=True)
        args.auditor_cache.touch(exist_ok=False)

    def timed_chat(role: str, system: str, user: str, **kwargs):
        call_index = next(call_numbers)
        print(f"LLM call {call_index} ({role}) start", flush=True)
        started = time.monotonic()
        prompt_sha256 = hashlib.sha256((system + "\n" + user).encode()).hexdigest()
        from_cache = False
        try:
            if role == "builder" and args.builder_replay_cache:
                saved = next(cached_builder_iter)
                if saved["prompt_sha256"] != prompt_sha256:
                    raise ValueError("Cached Builder prompt differs from this replay")
                reply = LLMReply(
                    content=saved["content"],
                    provider=saved["provider"],
                    model=saved["model"],
                    mock=saved["mock"],
                )
                from_cache = True
            elif role == "auditor" and args.auditor_replay_cache:
                saved = next(cached_auditor_iter)
                if saved["prompt_sha256"] != prompt_sha256:
                    raise ValueError("Cached Auditor prompt differs from this replay")
                reply = LLMReply(
                    content=saved["content"],
                    provider="deepseek",
                    model="deepseek-flash",
                    mock=False,
                )
                from_cache = True
            else:
                reply = original_chat(role, system, user, **kwargs)
        except Exception as exc:
            calls.append(
                {
                    "role": role,
                    "prompt_chars": len(system) + len(user),
                    "prompt_sha256": prompt_sha256,
                    "elapsed_s": round(time.monotonic() - started, 2),
                    "error": type(exc).__name__,
                }
            )
            print(
                f"LLM call {call_index} ({role}) failed: {type(exc).__name__}: {str(exc)[:220]}",
                flush=True,
            )
            raise
        if role == "builder" and args.builder_cache:
            saved = {
                "prompt_sha256": prompt_sha256,
                "content": reply.content,
                "provider": reply.provider,
                "model": reply.model,
                "mock": reply.mock,
            }
            with args.builder_cache.open("a", encoding="utf-8") as cache:
                cache.write(json.dumps(saved, ensure_ascii=False) + "\n")
        if role == "auditor" and args.auditor_cache and not from_cache:
            with args.auditor_cache.open("a", encoding="utf-8") as cache:
                cache.write(
                    json.dumps(
                        {"prompt_sha256": prompt_sha256, "content": reply.content},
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
                "cached": from_cache,
                "prompt_chars": len(system) + len(user),
                "prompt_sha256": prompt_sha256,
                "elapsed_s": round(time.monotonic() - started, 2),
            }
        )
        print(f"LLM call {call_index} ({role}) done in {calls[-1]['elapsed_s']}s", flush=True)
        return reply

    llm.chat = timed_chat
    if args.skip_jev_advisory:

        class SkippedJev:
            def __init__(self):
                raise RuntimeError("Jev advisory omitted from bounded diagnostic replay")

        jev.JevGates = SkippedJev
    rules = load_rules(ROOT / "data/standards/element_rules.yaml")
    events: list[PipelineEvent] = []
    outcome: RunOutcome | None = None
    started = time.monotonic()
    for item in review_iter(
        materials, rules, "crime264", "BLIND", mock=False, run_id="replay69-20260929"
    ):
        if isinstance(item, PipelineEvent):
            events.append(item)
            if item.event_type == "stage_completed":
                print(f"{item.stage}: {item.message}", flush=True)
        else:
            outcome = item
    if outcome is None:
        raise RuntimeError("Review ended without an outcome")

    report = {
        "purpose": "diagnostic replay only; not contest evaluation score",
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "code_sha256": {
            path: hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
            for path in (
                "app/agents/builder.py",
                "app/agents/auditor.py",
                "app/agents/adjudicator.py",
                "app/agents/semantic_audit.py",
                "app/ingest/parser.py",
                "app/orchestrator.py",
            )
        },
        "input": {
            "files": [file.name for file in files],
            "materials": len(materials),
            "sha256": digest,
        },
        "crime_id": "crime264",
        "jev_advisory": "skipped" if args.skip_jev_advisory else "live",
        "elapsed_s": round(time.monotonic() - started, 2),
        "model_calls": calls,
        "summary": {
            "released": len(outcome.findings),
            "intercepted": outcome.record.intercepted,
            "types": dict(Counter(finding.type for finding in outcome.findings)),
            "coverage": {item["element_id"]: item["verdict"] for item in outcome.coverage},
            "corroboration_pairs": len(outcome.corroboration),
            "closure_score": outcome.closure.get("closure_score"),
        },
        "findings": [finding.model_dump(mode="json") for finding in outcome.findings],
        "coverage": outcome.coverage,
        "audit": outcome.record.model_dump(mode="json"),
        "events": [event.model_dump(mode="json") for event in events],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("report:", args.output, flush=True)
    print("summary:", json.dumps(report["summary"], ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
