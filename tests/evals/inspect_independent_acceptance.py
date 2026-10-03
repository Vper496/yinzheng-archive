"""Read-only evidence digest and frozen-file verification for the three-case run."""
from pathlib import Path
import hashlib
import json
from collections import Counter

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests/evals/fixtures/independent_20260930"

def main():
    manifest = json.loads((FIXTURE / "manifest.json").read_text(encoding="utf-8"))
    drift = [p for p, digest in manifest["frozen_files_sha256"].items() if hashlib.sha256((ROOT / p).read_bytes()).hexdigest() != digest]
    if hashlib.sha256((ROOT / "tests/evals/run_dual_live.py").read_bytes()).hexdigest() != manifest["runner_sha256"]:
        drift.append("tests/evals/run_dual_live.py")
    print("frozen_file_drift", drift)
    for case, expected in manifest["cases"].items():
        report = ROOT / f"tests/evals/results/independent_20260930_{case}_run01.json"
        if not report.exists():
            print(case, "report absent")
            continue
        data = json.loads(report.read_text(encoding="utf-8"))
        calls_path = report.with_suffix(".calls.jsonl")
        replies = [json.loads(line) for line in calls_path.read_text(encoding="utf-8").splitlines()]
        material = json.loads((FIXTURE / case / "materials.json").read_text(encoding="utf-8"))
        input_hash = hashlib.sha256(json.dumps(material, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        print(json.dumps({"case":case, "completed":data["dual_live_completed"], "error":data["error"], "seconds":data["elapsed_s"], "input_matches": input_hash == expected["input_sha256"] == data["input"]["sha256"], "expectations_match":hashlib.sha256((FIXTURE / case / "expectations.json").read_bytes()).hexdigest() == expected["expectations_sha256"], "counts":data["counts_by_provider"], "reply_count":len(replies), "invalid_calls":[c["id"] for c in data["model_calls"] if c["status"] != "complete" or c.get("mock") or c.get("cached")], "findings":data["findings"], "pending_review":data["pending_review"], "coverage":data["coverage"], "gate_events":[e for e in data["events"] if e["event_type"] == "jev_degraded" or e["payload"].get("task") == "coverage" or e["stage"] == "jev"], "audit_keys":list(data["audit"])}, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
