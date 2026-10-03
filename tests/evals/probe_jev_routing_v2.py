"""One frozen routing probe; archived v1 comparisons are not a controlled accuracy eval."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import threading
import time
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app import config  # noqa: E402,F401
from app.agents.llm import chat  # noqa: E402
from app.jev.client import JevClient, _openrouter_batch_transport  # noqa: E402
from app.jev.context_router import ContextRouter, RoutingPolicy  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--staged-followup", action="store_true")
    args = parser.parse_args()
    suffix = "v3_staged_followup" if args.staged_followup else "v2_probe"
    prefix = ROOT / f"tests/evals/results/jev_routing_20260930_{suffix}"
    paths = [prefix.with_suffix(s) for s in (".json", ".prereg.json", ".calls.jsonl")]
    if any(path.exists() for path in paths):
        raise SystemExit("Never overwrite a registered probe; do not silently rerun failures")
    baseline_prefix = ROOT / "tests/evals/results/jev_context_routing_20260930_probe_v1"
    old = json.loads(baseline_prefix.with_suffix(".prereg.json").read_text(encoding="utf-8"))
    old_results = json.loads(baseline_prefix.with_suffix(".json").read_text(encoding="utf-8"))
    cases = [
        {
            **case,
            "items": [
                {"id": m["material_id"], "kind": "material", "content": m} for m in old["materials"]
            ],
            "baseline": old_results["results"][i],
        }
        for i, case in enumerate(old["cases"])
    ]
    bridge_materials = [
        {"material_id": "B0", "source_file": "same", "text": "乙向甲转账十万元。"},
        {"material_id": "B1", "source_file": "same", "text": "另附旅游安排：明日晴。"},
        {
            "material_id": "B2",
            "source_file": "same",
            "text": "前述转账记录更正为六万元，不是十万元。",
        },
        {"material_id": "B3", "source_file": "other", "text": "甲今年35岁。"},
    ]
    cases.append(
        {
            "target": {"id": "document_bridge", "task": "核对乙向甲的实际转账金额"},
            "items": [
                {"id": m["material_id"], "kind": "material", "content": m} for m in bridge_materials
            ],
            "pinned_ids": ["B0"],
            "must_keep": ["B0", "B2"],
            "must_exclude": ["B1", "B3"],
        }
    )
    routing_file = ROOT / "tests/evals/results/jev_context_routing_20260930_case02_v1.routing.jsonl"
    recorded = json.loads(routing_file.read_text(encoding="utf-8").splitlines()[0])
    materials_path = ROOT / "tests/evals/fixtures/independent_20260930/case02/materials.json"
    source_by_id = {
        m["material_id"]: m["source_file"]
        for m in json.loads(materials_path.read_text(encoding="utf-8"))
    }
    facts = []
    for item in recorded["state"]["items"]:
        content = item["content"]
        sources = sorted(
            {
                source_by_id[c["material_id"]]
                for c in content.get("citations", [])
                if c["material_id"] in source_by_id
            }
        )
        facts.append({**item, "source_files": sources})
    old_digest_path = (
        ROOT / "tests/evals/results/jev_context_routing_20260930_case02_v1.digest.json"
    )
    old_digest = json.loads(old_digest_path.read_text(encoding="utf-8"))
    cases.append(
        {
            "target": recorded["state"]["target"],
            "items": facts,
            "must_keep": ["f3", "f4", "f5", "f6"],
            "must_exclude": ["f53", "f54", "f56", "f59", "f63"],
            "baseline": next(
                p
                for p in old_digest["packet_sizes"]
                if p["target"] == recorded["state"]["target"]["id"]
            ),
            "label_scope": "selected obvious identity and non-identity facts only; no exhaustive ground truth",
        }
    )
    files = [
        ROOT / name
        for name in (
            "app/jev/client.py",
            "app/jev/context_router.py",
            "app/agents/functional_builder.py",
            "app/agents/scoped_review.py",
            "app/agents/coverage_review.py",
        )
    ]
    files += [
        Path(__file__),
        routing_file,
        materials_path,
        baseline_prefix.with_suffix(".prereg.json"),
        baseline_prefix.with_suffix(".json"),
    ]
    replay_file = ROOT / "tests/evals/results/jev_routing_20260930_v2_probe.calls.jsonl"
    replays = {}
    if args.staged_followup:
        files.append(replay_file)
        for line in replay_file.read_text(encoding="utf-8").splitlines():
            call = json.loads(line)
            if call.get("kind") or call["status"] != "complete":
                continue
            key = json.dumps(
                [call["state"], call["questions"], call["timeout_s"]],
                ensure_ascii=False,
                sort_keys=True,
            )
            replays[key] = call
    hashes = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    policy = RoutingPolicy()
    prereg = {
        "purpose": "routing mechanism development probe; not full review or cross-case accuracy",
        "cases": cases,
        "policy": asdict(policy),
        "source_sha256": hashes,
        "constraints": "one run; default two-second Jev timeout; real GLM only for uncertainty; do not tune against results",
        "replay_note": "Staged follow-up reuses only exact successful Jev requests; GLM and changed requests run live. Elapsed time is not a production speed comparison."
        if args.staged_followup
        else "No cache",
    }
    paths[1].write_text(json.dumps(prereg, ensure_ascii=False, indent=2), encoding="utf-8")
    lock = threading.Lock()
    call_count = 0
    fallback_count = 0
    cached_count = 0

    def measured(model, state, questions, timeout):
        nonlocal call_count, cached_count
        cache_key = json.dumps([state, questions, timeout], ensure_ascii=False, sort_keys=True)
        if cache_key in replays:
            original = replays[cache_key]
            with lock, paths[2].open("a", encoding="utf-8") as handle:
                cached_count += 1
                handle.write(
                    json.dumps(
                        {
                            **original,
                            "cached": True,
                            "replay_source": str(replay_file.relative_to(ROOT)),
                            "elapsed_s": 0.0,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
            return original["response"]
        started = time.monotonic()
        with lock:
            call_count += 1
            number = call_count
        call = {
            "id": number,
            "state": state,
            "questions": questions,
            "timeout_s": timeout,
            "cached": False,
        }
        try:
            response = _openrouter_batch_transport(model, state, questions, timeout)
            call.update(status="complete", response=response)
            return response
        except Exception as exc:
            call.update(status="failed", error=type(exc).__name__)
            raise
        finally:
            call["elapsed_s"] = round(time.monotonic() - started, 3)
            with lock, paths[2].open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(call, ensure_ascii=False) + "\n")

    def measured_chat(role, system, user):
        nonlocal fallback_count
        fallback_count += 1
        begun = time.monotonic()
        call = {
            "kind": "llm_fallback",
            "role": role,
            "system": system,
            "user": user,
            "cached": False,
        }
        try:
            reply = chat(role, system, user)
            call.update(
                status="complete",
                content=reply.content,
                provider=reply.provider,
                model=reply.model,
                mock=reply.mock,
            )
            return reply
        except Exception as exc:
            call.update(status="failed", error=type(exc).__name__)
            raise
        finally:
            call["elapsed_s"] = round(time.monotonic() - begun, 3)
            with lock, paths[2].open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(call, ensure_ascii=False) + "\n")

    router = ContextRouter(
        JevClient(batch_transport=measured), chat_fn=measured_chat, policy=policy
    )
    results = []
    started = time.monotonic()
    try:
        for case in cases:
            begun = time.monotonic()
            packet = router.route(
                case["target"], case["items"], pinned_ids=set(case.get("pinned_ids", []))
            )
            selected = {item["id"] for item in packet.items}
            result = {
                "target": case["target"]["id"],
                "input_count": len(case["items"]),
                "delivered_count": len(selected),
                "selected_ids": sorted(selected),
                "missing_required": sorted(set(case["must_keep"]) - selected),
                "retained_unrelated": sorted(set(case["must_exclude"]) & selected),
                "elapsed_s": round(time.monotonic() - begun, 3),
                "audit": packet.audit,
                "baseline": case.get("baseline"),
            }
            results.append(result)
            print(
                json.dumps(
                    {k: v for k, v in result.items() if k not in {"audit", "baseline"}},
                    ensure_ascii=False,
                ),
                flush=True,
            )
    finally:
        unchanged = all(
            hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest
            for name, digest in hashes.items()
        )
        output = {
            "purpose": prereg["purpose"],
            "source_unchanged": unchanged,
            "elapsed_s": round(time.monotonic() - started, 3),
            "real_jev_requests": call_count,
            "real_fallback_requests": fallback_count,
            "cached_jev_requests": cached_count,
            "results": results,
            "checks_passed": len(results) == len(cases)
            and unchanged
            and all(not r["missing_required"] and not r["retained_unrelated"] for r in results),
        }
        paths[0].write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({k: v for k, v in output.items() if k != "results"}), flush=True)


if __name__ == "__main__":
    main()
