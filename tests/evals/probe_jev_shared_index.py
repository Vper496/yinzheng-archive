"""Offline request-count replay using saved atomic answers; no provider calls."""

from __future__ import annotations

import argparse
import json
import sys
import threading
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.jev.client import JevClient  # noqa: E402
from app.jev.context_router import ContextRouter  # noqa: E402
from app.orchestrator import load_rules  # noqa: E402


def probe(directory: Path) -> dict:
    manifest = json.loads(
        (ROOT / "tests/evals/fixtures/independent_20260930/manifest.json").read_text(
            encoding="utf-8"
        )
    )
    rules = load_rules(ROOT / "data/standards/element_rules.yaml")
    result = {}
    for case, case_config in manifest["cases"].items():
        rows = sorted(
            [
                json.loads(line)
                for line in (directory / f"{case}.jev.jsonl")
                .read_text(encoding="utf-8")
                .splitlines()
            ],
            key=lambda row: row["id"],
        )
        bank = {}
        passages = {}
        inspector = ContextRouter()
        for row in rows:
            state = row["state"]
            if not isinstance(state, dict) or "passage" not in state:
                continue
            layer = "bridge" if "anchors" in state else "focus"
            if layer == "focus" and state["passage"].get("kind") == "fact":
                passages.setdefault(state["passage"]["id"], state["passage"])
            if row["status"] != "complete":
                continue
            answers = row["response"].get("answers", {})
            for question in row["questions_or_choices"]:
                probability = answers.get(question, {}).get("noul")
                if (
                    isinstance(probability, (float, int))
                    and not isinstance(probability, bool)
                    and 0 <= probability <= 1
                ):
                    bank.setdefault(inspector._index_key(state, question, layer), probability)
        counts = Counter()
        lock = threading.Lock()

        def replay(
            model,
            state,
            questions,
            timeout,
            lock=lock,
            counts=counts,
            inspector=inspector,
            bank=bank,
        ):
            layer = "bridge" if "anchors" in state else "focus"
            with lock:
                counts["offline_transport_requests"] += 1
            answers = {}
            for question in questions:
                key = inspector._index_key(state, question, layer)
                if key not in bank:
                    with lock:
                        counts["requests_with_missing_saved_answer"] += 1
                    raise LookupError("No saved atomic probability; no synthetic substitute")
                answers[question] = {"noul": bank[key]}
            return {"model": "typesafe/jev-1.13", "answers": answers}

        router = ContextRouter(JevClient(batch_transport=replay))
        crime = rules[case_config["crime_id"]]
        prepare = router.prepare(
            [{"element_rule": element} for element in crime["elements"]]
            + [{"procedure_checks": crime.get("procedure_checks", [])}],
            list(passages.values()),
        )
        for row in rows:
            state = row["state"]
            if isinstance(state, dict) and "passage" in state:
                router._evaluate(
                    state, row["questions_or_choices"], "bridge" if "anchors" in state else "focus"
                )
        result[case] = {
            "old_http_requests": len(rows),
            "old_routing_requests": sum(
                isinstance(row["state"], dict) and "passage" in row["state"] for row in rows
            ),
            "prepare_requests": prepare["calls"],
            "atomic_saved_answers": len(bank),
            **dict(counts),
        }
    return {
        "cases": result,
        "scope": "Saved request-input inventory and atomic probability replay, not full model review or a new live run.",
        "limits": "Regrouping saved atomic answers does not demonstrate identical live probabilities, recall, runtime or accuracy. No fallback chat is run. Missing saved answers fail visibly.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = probe(ROOT / "tests/evals/results/benchmark/baseline001")
    with args.output.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
