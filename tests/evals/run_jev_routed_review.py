"""One frozen development regression; additionally preserve real Jev routing calls."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.jev.client import JevClient  # noqa: E402
from tests.evals import run_dual_live  # noqa: E402


def main() -> None:
    fixture = ROOT / "tests/evals/fixtures/independent_20260930/case02"
    prefix = ROOT / "tests/evals/results/jev_context_routing_20260930_case02_v2"
    output = prefix.with_suffix(".json")
    routing_path = prefix.with_suffix(".routing.jsonl")
    responses = prefix.with_suffix(".calls.jsonl")
    prereg_path = prefix.with_suffix(".prereg.json")
    if any(path.exists() for path in [output, routing_path, responses, prereg_path]):
        raise SystemExit("Regression already exists; never overwrite evidence")
    manifest = json.loads((fixture.parent / "manifest.json").read_text(encoding="utf-8"))
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    files = sorted(
        [
            *ROOT.glob("app/**/*.py"),
            *ROOT.glob("data/standards/*.*"),
            *fixture.glob("*"),
            ROOT / "tests/evals/run_dual_live.py",
            Path(__file__),
        ]
    )
    hashes = {
        str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in files
        if path.is_file()
    }
    prereg = {
        "purpose": "one fixed-case development regression, not blind validation",
        "head": head,
        "case": "case02",
        "input": manifest["cases"]["case02"],
        "source_sha256": hashes,
        "checks": [
            "quantity and price conflicts remain independent",
            "no new optional-path gaps or duplicate issues",
            "both model roles and coverage review complete",
            "Jev routing choices, exclusions and degradations are visible",
        ],
    }
    prereg_path.write_text(json.dumps(prereg, ensure_ascii=False, indent=2), encoding="utf-8")
    original = JevClient.evaluate_many
    calls = []

    def measured(self, state, questions):
        begun = time.monotonic()
        call = {
            "id": len(calls) + 1,
            "state": json.loads(state) if isinstance(state, str) else state,
            "questions": questions,
            "cached": False,
            "status": "started",
        }
        calls.append(call)
        try:
            results = original(self, state, questions)
            call.update(
                status="complete",
                results={
                    key: {
                        "choice": getattr(result, "choice", None),
                        "noul": getattr(result, "noul", None),
                        "confidence": getattr(result, "confidence", None),
                        "engine": result.engine,
                        "raw": result.raw,
                    }
                    for key, result in results.items()
                },
            )
            return results
        except Exception as exc:
            call.update(status="failed", error=type(exc).__name__)
            raise
        finally:
            call["elapsed_s"] = round(time.monotonic() - begun, 3)
            with routing_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(call, ensure_ascii=False) + "\n")
            print(
                f"routing {call['id']} {call['state']['target']['id']} {call['status']}", flush=True
            )

    JevClient.evaluate_many = measured
    sys.argv = [
        "run_dual_live",
        "--fixture",
        str(fixture),
        "--crime-id",
        "crime312",
        "--prereg-commit",
        head,
        "--input-sha256",
        manifest["cases"]["case02"]["input_sha256"],
        "--output",
        str(output),
        "--responses",
        str(responses),
    ]
    try:
        run_dual_live.main()
    finally:
        JevClient.evaluate_many = original
        summary = {
            "source_unchanged": all(
                hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest
                for name, digest in hashes.items()
            ),
            "routing_calls": len(calls),
            "routing_failed": sum(call["status"] == "failed" for call in calls),
        }
        prefix.with_suffix(".routing-summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    main()
