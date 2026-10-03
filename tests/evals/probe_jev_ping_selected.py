"""Bounded real Jev connectivity check, preserving production configuration."""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.jev.client import JevClient  # noqa: E402


def safe_error(error: Exception) -> dict:
    chain = []
    statuses = []
    seen = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        chain.append(type(current).__name__)
        response = getattr(current, "response", None)
        if response is not None:
            statuses.append(response.status_code)
        current = current.__cause__ or current.__context__
    return {"exception_chain": chain, "http_statuses": statuses}


def main() -> None:
    load_dotenv(ROOT / ".env", override=True)
    checked_at = datetime.now(UTC)
    record = {
        "checked_at_utc": checked_at.isoformat(),
        "configuration_changed": False,
        "purpose": "User-requested ping; at most two minimal Jev logical calls",
        "calls": [],
    }
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        raise SystemExit("Configured OpenRouter credential is missing")
    try:
        response = requests.get(
            "https://openrouter.ai/api/v1/credits",
            headers={"Authorization": f"Bearer {key}"},
            timeout=15,
        )
        record["credits_http_status"] = response.status_code
        if response.ok:
            data = response.json().get("data", {})
            record["credits"] = {name: data.get(name) for name in ("total_credits", "total_usage")}
    except Exception as error:
        record["credits_error"] = safe_error(error)

    state = {"passage": "The transfer amount is 100 yuan."}
    questions = {
        "ping": {
            "type": "noul",
            "instructions": "Does passage explicitly state the transfer amount?",
            "criteria": {
                "true": "The passage explicitly specifies a transfer amount.",
                "false": "The passage does not specify a transfer amount.",
            },
        }
    }
    for name, timeout_s in (("production_default", None), ("diagnostic_only_20s", 20.0)):
        attempts = []
        client = (
            JevClient(observer=attempts.append)
            if timeout_s is None
            else JevClient(timeout_s=timeout_s, observer=attempts.append)
        )
        call = {"name": name, "model": client.model, "timeout_s": client.timeout_s}
        started = time.monotonic()
        try:
            answer = client.evaluate_many(state, questions)["ping"]
            call.update(status="success", engine=answer.engine, noul=answer.noul)
        except Exception as error:
            call.update(status="failed", **safe_error(error))
            observation = getattr(error, "transport_observation", None)
            if isinstance(observation, dict):
                call["transport_observation"] = observation
        call["elapsed_s"] = round(time.monotonic() - started, 3)
        call["http_attempts"] = attempts
        record["calls"].append(call)
        print(json.dumps(call, ensure_ascii=False), flush=True)
        if call["status"] == "success":
            break
        # An explicit provider rejection needs investigation, not a timeout probe.
        if call["http_statuses"]:
            break
    target = (
        ROOT
        / "tests/evals/results"
        / ("jev_ping_" + checked_at.strftime("%Y%m%dT%H%M%S%f") + ".json")
    )
    target.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(record, ensure_ascii=False), flush=True)
    print(f"Saved: {target}", flush=True)


if __name__ == "__main__":
    main()
