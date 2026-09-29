"""Run the preregistered fictional case through the real review pipeline once.

The fixture and expectations were committed before the first model invocation.
This is a diagnostic run, not a contest evaluation score or a legal judgment.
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
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests/evals/fixtures/novel_crime287z2"
EXPECTED_SHA256 = "6578df4bbf4490e779230d8d637fbdf51c9f29811b6da96946c8c5d852965b0a"
PREREGISTRATION_COMMIT = "1de0063"
sys.path.insert(0, str(ROOT))

from app.agents import llm  # noqa: E402
from app.agents.llm import LLMReply  # noqa: E402
from app.config import llm_ready  # noqa: E402
from app.orchestrator import RunOutcome, load_rules, review_iter  # noqa: E402
from app.schemas import Material, PipelineEvent  # noqa: E402


def _load_input() -> tuple[list[dict], str]:
    if subprocess.run(
        [
            "git",
            "diff",
            "--quiet",
            PREREGISTRATION_COMMIT,
            "--",
            "tests/evals/fixtures/novel_crime287z2",
        ],
        cwd=ROOT,
        check=False,
    ).returncode:
        raise SystemExit("Preregistered fixture changed after its frozen commit")
    raw = json.loads((FIXTURE / "materials.json").read_text(encoding="utf-8"))
    materials = [Material.model_validate(item).model_dump(mode="json") for item in raw]
    digest = hashlib.sha256(
        json.dumps(materials, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    if len(materials) != 20 or digest != EXPECTED_SHA256:
        raise SystemExit("Preregistered input differs; refusing to run a changed case")
    by_document: dict[str, list[str]] = {}
    for material in materials:
        by_document.setdefault(Path(material["source_file"]).name, []).append(material["text"])
    if len(by_document) != 10:
        raise SystemExit("Preregistered source-document count differs")
    for name, paragraphs in by_document.items():
        source = (FIXTURE / "documents" / name).read_text(encoding="utf-8").strip()
        if source.split("\n\n") != paragraphs:
            raise SystemExit(f"Readable source text differs from Material input: {name}")
    if not (FIXTURE / "expectations.md").is_file():
        raise SystemExit("Missing preregistered expectations")
    return materials, digest


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    cache = parser.add_mutually_exclusive_group(required=True)
    cache.add_argument("--live-cache", type=Path)
    cache.add_argument("--replay-cache", type=Path)
    parser.add_argument("--replay-builder-from", type=Path)
    parser.add_argument("--skip-jev-advisory", action="store_true")
    parser.add_argument("--scoped-review", action="store_true")
    args = parser.parse_args()

    materials, digest = _load_input()
    if args.live_cache and not all(llm_ready()[role] for role in ("builder", "auditor")):
        raise SystemExit("Real Builder and Auditor models are not configured")
    if args.output.exists():
        raise SystemExit("Output already exists; every diagnostic run needs a new result file")
    if args.live_cache:
        args.live_cache.parent.mkdir(parents=True, exist_ok=True)
        args.live_cache.touch(exist_ok=False)
    saved_calls = (
        [json.loads(line) for line in args.replay_cache.read_text(encoding="utf-8").splitlines()]
        if args.replay_cache
        else []
    )
    saved_iter = iter(saved_calls)
    saved_builder = (
        [
            json.loads(line)
            for line in args.replay_builder_from.read_text(encoding="utf-8").splitlines()
            if json.loads(line).get("role") == "builder"
        ]
        if args.replay_builder_from
        else []
    )
    builder_iter = iter(saved_builder)
    original_chat = llm.chat
    model_calls: list[dict] = []

    def measured_chat(role: str, system: str, user: str, **kwargs) -> LLMReply:
        started = time.monotonic()
        prompt_sha256 = hashlib.sha256((system + "\n" + user).encode()).hexdigest()
        print(f"LLM call {len(model_calls) + 1} ({role}) start", flush=True)
        try:
            cached = False
            if args.replay_cache:
                saved = next(saved_iter)
                if saved["role"] != role or saved["prompt_sha256"] != prompt_sha256:
                    raise ValueError("Cached model prompt differs from this run")
                reply = LLMReply(**saved["reply"])
                cached = True
            elif role == "builder" and args.replay_builder_from:
                saved = next(builder_iter)
                if saved["prompt_sha256"] != prompt_sha256:
                    raise ValueError("Cached Builder prompt differs from this run")
                reply = LLMReply(**saved["reply"])
                cached = True
            else:
                reply = original_chat(role, system, user, **kwargs)
                if reply.mock:
                    raise RuntimeError("Real diagnostic unexpectedly used a Mock model")
            if args.live_cache:
                with args.live_cache.open("a", encoding="utf-8") as handle:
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
        except Exception as exc:
            model_calls.append(
                {
                    "role": role,
                    "prompt_sha256": prompt_sha256,
                    "error": type(exc).__name__,
                    "elapsed_s": round(time.monotonic() - started, 2),
                }
            )
            print(f"LLM call failed: {type(exc).__name__}: {str(exc)[:180]}", flush=True)
            raise
        model_calls.append(
            {
                "role": role,
                "provider": reply.provider,
                "model": reply.model,
                "mock": reply.mock,
                "cached": cached,
                "prompt_sha256": prompt_sha256,
                "elapsed_s": round(time.monotonic() - started, 2),
            }
        )
        print(f"LLM call {len(model_calls)} ({role}) complete", flush=True)
        return reply

    llm.chat = measured_chat
    if args.skip_jev_advisory:
        from app import jev

        class SkippedJev:
            def __init__(self) -> None:
                raise RuntimeError("Jev advisory skipped for bounded diagnostic")

        jev.JevGates = SkippedJev

    rules = load_rules(ROOT / "data/standards/element_rules.yaml")
    events: list[PipelineEvent] = []
    outcome: RunOutcome | None = None
    started = time.monotonic()
    error = ""
    try:
        for item in review_iter(
            materials,
            rules,
            "crime287z2",
            "BLIND",
            mock=False,
            run_id="novel287z2-20260929",
            scoped_review_enabled=args.scoped_review,
        ):
            if isinstance(item, PipelineEvent):
                events.append(item)
                if item.event_type == "stage_completed":
                    print(f"{item.stage}: {item.message}", flush=True)
            else:
                outcome = item
        if outcome is None:
            raise RuntimeError("Review ended without an outcome")
        if args.replay_cache and len(model_calls) != len(saved_calls):
            raise ValueError("Replay cache has unused model calls")
        if args.replay_builder_from and sum(
            call["role"] == "builder" for call in model_calls
        ) != len(saved_builder):
            raise ValueError("Builder replay cache has unused calls")
    except Exception as exc:
        error = f"{type(exc).__name__}: {str(exc)[:300]}"
    finally:
        llm.chat = original_chat

    report = {
        "purpose": "preregistered fictional cross-crime diagnostic; not contest evaluation",
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "preregistration_commit": PREREGISTRATION_COMMIT,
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
                "app/agents/scoped_review.py",
                "app/orchestrator.py",
            )
        },
        "input": {"materials": len(materials), "documents": 10, "sha256": digest},
        "crime_id": "crime287z2",
        "scoped_review_enabled": args.scoped_review,
        "builder_replay_source": str(args.replay_builder_from) if args.replay_builder_from else "",
        "model_calls": model_calls,
        "jev_advisory": "skipped" if args.skip_jev_advisory else "live",
        "elapsed_s": round(time.monotonic() - started, 2),
        "error": error,
        "summary": (
            {
                "released": len(outcome.findings),
                "pending_review": len(outcome.pending_review),
                "intercepted": outcome.record.intercepted,
                "types": dict(Counter(finding.type for finding in outcome.findings)),
                "coverage": {item["element_id"]: item["verdict"] for item in outcome.coverage},
                "corroboration_pairs": len(outcome.corroboration),
                "closure_score": outcome.closure.get("closure_score"),
            }
            if outcome
            else {}
        ),
        "findings": [finding.model_dump(mode="json") for finding in outcome.findings]
        if outcome
        else [],
        "pending_review": outcome.pending_review if outcome else [],
        "coverage": outcome.coverage if outcome else [],
        "audit": outcome.record.model_dump(mode="json") if outcome else {},
        "events": [event.model_dump(mode="json") for event in events],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    print("report:", args.output, flush=True)
    print("summary:", json.dumps(report["summary"], ensure_ascii=False), flush=True)
    if error:
        raise SystemExit(error)


if __name__ == "__main__":
    main()
