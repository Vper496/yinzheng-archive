"""Run each preregistered case in its own process, preserving every outcome."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests/evals/fixtures/independent_20260930"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", required=True)
    parser.add_argument("--prereg-commit", required=True)
    args = parser.parse_args()
    if not args.run.isalnum():
        raise SystemExit("Run label must be alphanumeric")
    cases = json.loads((FIXTURE / "manifest.json").read_text(encoding="utf-8"))["cases"]

    def run_case(case: str) -> tuple[str, int]:
        expected = cases[case]
        # The runner receives only the crime and frozen material hash, never expected issues.
        command = [
            sys.executable,
            "-X",
            "utf8",
            str(ROOT / "tests/evals/run_dual_live.py"),
            "--fixture",
            str(FIXTURE / case),
            "--crime-id",
            expected["crime_id"],
            "--prereg-commit",
            args.prereg_commit,
            "--input-sha256",
            expected["input_sha256"],
            "--output",
            str(ROOT / f"tests/evals/results/independent_20260930_{case}_{args.run}.json"),
            "--responses",
            str(ROOT / f"tests/evals/results/independent_20260930_{case}_{args.run}.calls.jsonl"),
        ]
        with subprocess.Popen(
            command,
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as process:
            assert process.stdout is not None
            for line in process.stdout:
                print(f"{case}: {line.rstrip()}", flush=True)
            code = process.wait()
        print(f"{case}: process exit {code}", flush=True)
        return case, code

    with ThreadPoolExecutor(max_workers=len(cases)) as pool:
        outcomes = list(pool.map(run_case, cases))
    print(json.dumps({"run": args.run, "exit_codes": dict(outcomes)}), flush=True)
    if any(code for _, code in outcomes):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
