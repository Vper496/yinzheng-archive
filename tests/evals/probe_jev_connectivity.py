"""Check configured account credits and one real Jev answer without storing secrets."""

from __future__ import annotations

import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.jev.client import JevClient  # noqa: E402


def main() -> None:
    load_dotenv(ROOT / ".env", override=True)
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        raise SystemExit("Configured OpenRouter credential is missing")
    checked_at = datetime.now(UTC)
    record = {"checked_at_utc": checked_at.isoformat(), "configuration_changed": False}
    response = requests.get(
        "https://openrouter.ai/api/v1/credits",
        headers={"Authorization": f"Bearer {key}"},
        timeout=15,
    )
    record["credits_http_status"] = response.status_code
    if response.ok:
        data = response.json().get("data", {})
        record["credits"] = {k: data.get(k) for k in ("total_credits", "total_usage")}
    client = JevClient()
    record["model"] = client.model
    try:
        answer = client.evaluate_many(
            {"passage": "The transfer amount is 100 yuan."},
            {
                "ping": {
                    "type": "noul",
                    "instructions": "Does passage explicitly state the transfer amount?",
                    "criteria": {
                        "true": "The passage explicitly specifies a transfer amount.",
                        "false": "The passage does not specify a transfer amount.",
                    },
                }
            },
        )["ping"]
        record.update(status="success", engine=answer.engine, answer=answer.raw)
    except Exception as error:
        record.update(status="failed", error=type(error).__name__)
        failure = getattr(error, "response", None)
        if failure is not None:
            record["http_status"] = failure.status_code
            try:
                data = failure.json().get("error", {})
                record["error_message"] = data.get("message")
                metadata = data.get("metadata", {})
                record["metadata"] = {
                    k: metadata[k]
                    for k in ("limit_source", "reason", "remedy_hint")
                    if k in metadata
                }
            except (ValueError, TypeError, AttributeError):
                pass
    path = (
        ROOT
        / "tests/evals/results"
        / ("jev_connectivity_" + checked_at.strftime("%Y%m%dT%H%M%S%f") + ".json")
    )
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(record, ensure_ascii=False))
    print(f"Saved: {path}")


if __name__ == "__main__":
    main()
