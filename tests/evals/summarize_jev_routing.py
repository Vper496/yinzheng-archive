"""Read recorded probes; counts describe routing, never case-review accuracy."""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    records = []
    for suffix in ("v2_probe", "v3_staged_followup"):
        path = ROOT / f"tests/evals/results/jev_routing_20260930_{suffix}.json"
        run = json.loads(path.read_text(encoding="utf-8"))
        records.append(
            {
                "run": suffix,
                "checks_passed": run["checks_passed"],
                "source_unchanged": run["source_unchanged"],
                "real_jev_requests": run["real_jev_requests"],
                "real_fallback_requests": run["real_fallback_requests"],
                "cached_jev_requests": run.get("cached_jev_requests", 0),
                "packets": [
                    {
                        "target": r["target"],
                        "input": r["input_count"],
                        "delivered": r["delivered_count"],
                        "missing_required": r["missing_required"],
                        "retained_unrelated": r["retained_unrelated"],
                        "fallback_calls": r["audit"]["fallback_calls"],
                        "degraded": r["audit"]["degraded"],
                        "retained_uncertain": sum(
                            d["retained"] and d["choice"] == "uncertain"
                            for d in r["audit"]["decisions"]
                        ),
                    }
                    for r in run["results"]
                ],
            }
        )
    output = ROOT / "tests/evals/results/jev_routing_20260930_v3.summary.json"
    output.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(records, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
