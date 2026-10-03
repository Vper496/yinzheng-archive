"""Immutable-source, one-case live diagnostic recorder; no production repairs."""
from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
import sys
import threading
import time
import traceback
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[4]
sys.path.insert(0, str(ROOT))
LOCK = threading.RLock()
SECRETS: list[str] = []
CALLS: list[dict] = []
JEV_CALLS: list[dict] = []
EVENTS: list[dict] = []


def serial(value):
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if dataclasses.is_dataclass(value):
        return dataclasses.asdict(value)
    raise TypeError(type(value).__name__)


def encoded(value, pretty=False):
    text = json.dumps(value, ensure_ascii=False, default=serial, indent=2 if pretty else None)
    for secret in SECRETS:
        text = text.replace(secret, "[REDACTED]")
    return text


def append(name, value):
    with LOCK, (OUT / name).open("a", encoding="utf-8") as handle:
        handle.write(encoded(value) + "\n")


def write(name, value):
    with (OUT / name).open("x", encoding="utf-8") as handle:
        handle.write(encoded(value, True) + "\n")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def drift(frozen):
    return [name for name, sha in frozen["source_sha256"].items()
            if not (ROOT / name).is_file() or digest(ROOT / name) != sha]


def main():
    frozen = json.loads((OUT / "freeze.json").read_text(encoding="utf-8"))
    if (OUT / "case02.json").exists() or (OUT / "runtime.json").exists():
        raise SystemExit("One attempt only; existing output cannot be reused")
    assert not drift(frozen), "Source changed since freeze"
    begun = time.monotonic()
    outcome = None
    error = None
    originals = None
    try:
        from app import config
        from app.agents import llm, functional_builder
        from app.jev import transport, client
        from app.jev.context_router import RoutingPolicy
        from app.orchestrator import RunOutcome, load_rules, review_iter
        from app.schemas import Material

        SECRETS.extend(value for key, value in os.environ.items()
                       if ("KEY" in key.upper() or "TOKEN" in key.upper()) and len(value) > 8)
        runtime = {
            "timestamp_utc": datetime.now(UTC).isoformat(),
            "model_routes": {key: dataclasses.asdict(route) for key, route in config.MODEL_ROUTES.items()},
            "credentials_configured": {**config.llm_ready(), "jev": bool(os.environ.get("OPENROUTER_API_KEY"))},
            "jev_model": os.environ.get("JEV_MODEL", client.DEFAULT_MODEL),
            "routing_policy": dataclasses.asdict(RoutingPolicy()),
            "builder_budget": dataclasses.asdict(functional_builder.BuilderBudget()),
            "transport_settings": transport.settings(),
            "checkpoint_sink": "append-only diagnostic JSONL, not API SQLite persistence",
            "force_mock": False,
        }
        write("runtime.json", runtime)
        if not all(config.llm_ready()[role] for role in ("builder", "auditor")):
            raise RuntimeError("Required real model credentials missing")
        fixture = ROOT / "tests/evals/fixtures/independent_20260930/case02"
        assert digest(fixture / "expectations.json") == frozen["prior_manifest"]["expectations_sha256"]
        materials = [Material.model_validate(item).model_dump(mode="json")
                     for item in json.loads((fixture / "materials.json").read_text(encoding="utf-8-sig"))]
        input_hash = hashlib.sha256(json.dumps(materials, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        assert input_hash == frozen["prior_manifest"]["input_sha256"], "Frozen input mismatch"
        rules = load_rules(ROOT / "data/standards/element_rules.yaml")
        original_chat, original_http = llm.chat, transport.perform_http
        originals = (llm, transport, original_chat, original_http)

        def measured_chat(role, system, user, **kwargs):
            if kwargs.get("force_mock") or kwargs.get("fixture"):
                raise RuntimeError("Mock/fixture call forbidden in live diagnostic")
            match = re.search(r"\[functional:([^]]+)\]", system)
            task = match.group(1) if match else "semantic_review"
            with LOCK:
                entry = {"id": len(CALLS) + 1, "role": role, "task": task,
                         "provider": config.MODEL_ROUTES[role].provider,
                         "model": config.MODEL_ROUTES[role].model, "status": "started",
                         "cached": False, "prompt_chars": len(system) + len(user),
                         "prompt_sha256": hashlib.sha256((system + "\n" + user).encode()).hexdigest()}
                CALLS.append(entry)
            append("case02.call-starts.jsonl", {**entry, "system": system, "user": user})
            started = time.monotonic()
            print(f"call {entry['id']} {role}/{task} start", flush=True)
            try:
                reply = original_chat(role, system, user, **kwargs)
                entry.update(status="complete", provider=reply.provider, model=reply.model,
                             mock=reply.mock, stream_attempts=reply.stream_attempts, usage=reply.usage)
                append("case02.calls.jsonl", {**entry, "reply": dataclasses.asdict(reply)})
                if reply.mock:
                    raise RuntimeError("Unexpected Mock response")
                return reply
            except Exception as exc:
                entry.update(status="failed", error_type=type(exc).__name__, error=str(exc),
                             stream_attempts=getattr(exc, "stream_attempts", []))
                append("case02.call-errors.jsonl", entry)
                raise
            finally:
                entry["elapsed_s"] = round(time.monotonic() - started, 3)
                append("case02.call-ends.jsonl", entry)
                print(f"call {entry['id']} {entry['status']} {entry['elapsed_s']}s", flush=True)

        def measured_http(body, timeout_s):
            with LOCK:
                entry = {"id": len(JEV_CALLS) + 1, "model": body.get("model"), "status": "started",
                         "timeout_s": timeout_s, "request": body}
                JEV_CALLS.append(entry)
            started = time.monotonic()
            try:
                reply = original_http(body, timeout_s)
                entry.update(status="complete", http_status=reply.status_code,
                             response=reply.payload, usage=reply.usage)
                return reply
            except Exception as exc:
                entry.update(status="failed", error_type=type(exc).__name__, error=str(exc),
                             http_status=getattr(getattr(exc, "response", None), "status_code", None))
                raise
            finally:
                entry["elapsed_s"] = round(time.monotonic() - started, 3)
                append("case02.jev.jsonl", entry)

        def checkpoint(item):
            append("case02.checkpoints.jsonl", item)

        llm.chat, transport.perform_http = measured_chat, measured_http
        for item in review_iter(materials, rules, "crime312", "BLIND", mock=False,
                                run_id="remediationcase0220261003a", checkpoint_callback=checkpoint):
            if isinstance(item, RunOutcome):
                outcome = item
            else:
                event = item.model_dump(mode="json")
                EVENTS.append(event)
                append("case02.events.jsonl", event)
                print(f"event {event.get('seq')} {event['stage']}/{event['event_type']} {event.get('message', '')}", flush=True)
        if outcome is None:
            raise RuntimeError("Production pipeline yielded no final outcome")
    except Exception as exc:
        error = {"type": type(exc).__name__, "message": str(exc), "traceback": traceback.format_exc()}
    finally:
        if originals:
            originals[0].chat, originals[1].perform_http = originals[2], originals[3]
        report = {"timestamp_utc": datetime.now(UTC).isoformat(), "case": "case02", "crime_id": "crime312",
                  "pipeline_returned": outcome is not None, "elapsed_s": round(time.monotonic() - begun, 3),
                  "error": error, "outcome": dataclasses.asdict(outcome) if outcome else None,
                  "model_calls": CALLS, "jev_attempts": len(JEV_CALLS),
                  "jev_failed_attempts": sum(item['status'] == 'failed' for item in JEV_CALLS),
                  "events": EVENTS, "source_drift": drift(frozen),
                  "quality_review": "awaiting_manual_review", "automatic_pass": None,
                  "counts_by_provider_status": dict(Counter(f"{item['provider']}:{item['status']}" for item in CALLS))}
        write("case02.json", report)
        print(encoded({key: report[key] for key in ("pipeline_returned", "elapsed_s", "error", "counts_by_provider_status", "jev_attempts", "source_drift")}), flush=True)
        if outcome:
            print(encoded({"completion_status":outcome.completion_status, "stage_statuses":outcome.stage_statuses,
                           "findings":len(outcome.findings), "pending":len(outcome.pending_review)}), flush=True)


if __name__ == "__main__":
    main()
