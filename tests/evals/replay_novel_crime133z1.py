"""Run the preregistered fictional dangerous-driving dossier through the backend."""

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
FIXTURE = ROOT / "tests/evals/fixtures/novel_crime133z1"
EXPECTED_SHA256 = "1b64a3e5d21c210b108dd65ded780d77b9615c25b8a0ef7442ab84051e8dbcce"
sys.path.insert(0, str(ROOT))

from app.agents import llm  # noqa: E402
from app.agents.llm import LLMReply  # noqa: E402
from app.config import llm_ready  # noqa: E402
from app.orchestrator import RunOutcome, load_rules, review_iter  # noqa: E402
from app.schemas import Material, PipelineEvent  # noqa: E402


def _load_input(prereg_commit: str) -> tuple[list[dict], str]:
    if subprocess.run(
        ["git", "diff", "--quiet", prereg_commit, "--", str(FIXTURE.relative_to(ROOT))],
        cwd=ROOT,
        check=False,
    ).returncode:
        raise SystemExit("Fixture changed since preregistration commit")
    raw = json.loads((FIXTURE / "materials.json").read_text(encoding="utf-8"))
    materials = [Material.model_validate(item).model_dump(mode="json") for item in raw]
    digest = hashlib.sha256(
        json.dumps(materials, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    if len(materials) != 24 or digest != EXPECTED_SHA256:
        raise SystemExit("Preregistered input differs")
    by_document: dict[str, list[str]] = {}
    for material in materials:
        by_document.setdefault(Path(material["source_file"]).name, []).append(material["text"])
    if len(by_document) != 8:
        raise SystemExit("Document count differs")
    for name, paragraphs in by_document.items():
        if (FIXTURE / "documents" / name).read_text(encoding="utf-8").strip().split(
            "\n\n"
        ) != paragraphs:
            raise SystemExit(f"Readable source differs: {name}")
    return materials, digest


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--prereg-commit", required=True)
    parser.add_argument("--replay-builder-from", type=Path)
    parser.add_argument("--replay-all-from", type=Path)
    parser.add_argument("--skip-jev-advisory", action="store_true")
    args = parser.parse_args()
    materials, digest = _load_input(args.prereg_commit)
    if args.output.exists() or args.cache.exists():
        raise SystemExit("Use new report and cache paths")
    if not all(llm_ready()[role] for role in ("builder", "auditor")):
        raise SystemExit("Real Builder and Auditor keys are required")
    args.cache.parent.mkdir(parents=True, exist_ok=True)
    args.cache.touch(exist_ok=False)

    calls: list[dict] = []
    original_chat = llm.chat
    saved_builder = (
        [
            entry
            for line in args.replay_builder_from.read_text(encoding="utf-8").splitlines()
            if (entry := json.loads(line))["role"] == "builder"
        ]
        if args.replay_builder_from
        else []
    )
    builder_iter = iter(saved_builder)
    saved_all = (
        [json.loads(line) for line in args.replay_all_from.read_text(encoding="utf-8").splitlines()]
        if args.replay_all_from
        else []
    )
    all_iter = iter(saved_all)

    def measured_chat(role: str, system: str, user: str, **kwargs):
        print(f"LLM call {len(calls) + 1} ({role}) start", flush=True)
        started = time.monotonic()
        prompt_sha256 = hashlib.sha256((system + "\n" + user).encode()).hexdigest()
        cached = False
        if args.replay_all_from:
            saved = next(all_iter)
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
                "cached": cached,
                "prompt_sha256": prompt_sha256,
                "prompt_chars": len(system) + len(user),
                "elapsed_s": round(time.monotonic() - started, 2),
            }
        )
        print(f"LLM call {len(calls)} ({role}) complete", flush=True)
        return reply

    llm.chat = measured_chat
    if args.skip_jev_advisory:
        from app import jev

        class SkippedJev:
            def __init__(self) -> None:
                raise RuntimeError("Jev advisory skipped for this diagnostic")

        jev.JevGates = SkippedJev

    rules = load_rules(ROOT / "data/standards/element_rules.yaml")
    events: list[PipelineEvent] = []
    outcome: RunOutcome | None = None
    error = ""
    started = time.monotonic()
    try:
        for item in review_iter(
            materials,
            rules,
            "crime133z1",
            "BLIND",
            mock=False,
            run_id="novel133z1-20260929",
            scoped_review_enabled=True,
        ):
            if isinstance(item, PipelineEvent):
                events.append(item)
                if item.event_type == "stage_completed":
                    print(f"{item.stage}: {item.message}", flush=True)
            else:
                outcome = item
        if outcome is None:
            raise RuntimeError("Review ended without an outcome")
        if args.replay_builder_from and sum(call["role"] == "builder" for call in calls) != len(
            saved_builder
        ):
            raise ValueError("Builder replay cache has unused calls")
        if args.replay_all_from and len(calls) != len(saved_all):
            raise ValueError("Full replay cache has unused calls")
    except Exception as exc:
        error = f"{type(exc).__name__}: {str(exc)[:300]}"
    finally:
        llm.chat = original_chat

    report = {
        "purpose": "preregistered fictional new-crime diagnostic; not contest evaluation",
        "timestamp_utc": datetime.now(UTC).isoformat(),
        "preregistration_commit": args.prereg_commit,
        "commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "code_sha256": {
            path: hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
            for path in (
                "app/agents/builder.py",
                "app/agents/scoped_review.py",
                "app/orchestrator.py",
            )
        },
        "input": {"materials": 24, "documents": 8, "sha256": digest},
        "crime_id": "crime133z1",
        "builder_replay_source": str(args.replay_builder_from) if args.replay_builder_from else "",
        "full_replay_source": str(args.replay_all_from) if args.replay_all_from else "",
        "model_calls": calls,
        "jev_advisory": "skipped" if args.skip_jev_advisory else "live",
        "elapsed_s": round(time.monotonic() - started, 2),
        "error": error,
        "summary": (
            {
                "released": len(outcome.findings),
                "pending_review": len(outcome.pending_review),
                "intercepted": outcome.record.intercepted,
                "types": dict(Counter(item.type for item in outcome.findings)),
                "coverage": {item["element_id"]: item["verdict"] for item in outcome.coverage},
            }
            if outcome
            else {}
        ),
        "findings": [item.model_dump(mode="json") for item in outcome.findings] if outcome else [],
        "pending_review": outcome.pending_review if outcome else [],
        "coverage": outcome.coverage if outcome else [],
        "audit": outcome.record.model_dump(mode="json") if outcome else {},
        "events": [event.model_dump(mode="json") for event in events],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    print("report:", args.output, "error:", error, flush=True)
    print("summary:", json.dumps(report["summary"], ensure_ascii=False), flush=True)
    if error:
        raise SystemExit(error)


if __name__ == "__main__":
    main()
