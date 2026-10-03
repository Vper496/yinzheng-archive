"""Preregister and exercise the actual sorter on synthetic evidence, once."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app import config  # noqa: E402,F401
from app.jev.context_router import ContextRouter  # noqa: E402


def main() -> None:
    prefix = ROOT / "tests/evals/results/jev_context_routing_20260930_probe_v1"
    materials = [
        {"material_id": "M0", "source_file": "pay.txt", "text": "乙向甲转账十万元。"},
        {"material_id": "M1", "source_file": "refund.txt", "text": "甲向乙退回四万元。"},
        {
            "material_id": "M2",
            "source_file": "correction.txt",
            "text": "甲实际收款记录更正为六万元。",
        },
        {"material_id": "M3", "source_file": "identity.txt", "text": "户籍信息证明甲今年35岁。"},
        {
            "material_id": "M4",
            "source_file": "weather.txt",
            "text": "另行归档的旅游天气预报：明日晴。",
        },
    ]
    cases = [
        {
            "target": {"id": "payment", "task": "核对甲实际收付款金额及退款、更正、差异解释。"},
            "must_keep": ["M0", "M1", "M2"],
            "must_exclude": ["M3", "M4"],
        },
        {
            "target": {"id": "age", "task": "只核对甲的年龄是否达到刑事责任年龄。"},
            "must_keep": ["M3"],
            "must_exclude": ["M4"],
        },
    ]
    prereg = {
        "purpose": "synthetic routing mechanism probe, not cross-case accuracy",
        "materials": materials,
        "cases": cases,
        "source_sha256": {
            name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
            for name in [
                "app/jev/client.py",
                "app/jev/context_router.py",
                "tests/evals/probe_jev_context_routing.py",
            ]
        },
    }
    prereg_path = prefix.with_suffix(".prereg.json")
    output_path = prefix.with_suffix(".json")
    if prereg_path.exists() or output_path.exists():
        raise SystemExit("Probe already exists; results must not be overwritten")
    prereg_path.write_text(json.dumps(prereg, ensure_ascii=False, indent=2), encoding="utf-8")
    router = ContextRouter()
    results = []
    for case in cases:
        packet = router.materials(case["target"], materials)
        actual = {m["material_id"] for m in packet.items}
        results.append(
            {
                "target": case["target"]["id"],
                "selected_ids": sorted(actual),
                "missing_required": sorted(set(case["must_keep"]) - actual),
                "retained_unrelated": sorted(set(case["must_exclude"]) & actual),
                "audit": packet.audit,
            }
        )
    unchanged = all(
        hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest
        for name, digest in prereg["source_sha256"].items()
    )
    output = {
        "purpose": prereg["purpose"],
        "source_unchanged": unchanged,
        "results": results,
        "passed": unchanged
        and all(
            not r["missing_required"] and not r["retained_unrelated"] and not r["audit"]["degraded"]
            for r in results
        ),
    }
    output_path.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "passed": output["passed"],
                "results": [
                    {key: value for key, value in result.items() if key != "audit"}
                    for result in results
                ],
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
