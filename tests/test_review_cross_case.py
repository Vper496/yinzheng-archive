"""Offline counterexamples from the existing reconstructed case dossiers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.agents.adjudicator import Adjudicator
from app.agents.builder import build_chunked
from app.orchestrator import load_rules
from app.schemas import Citation, Finding

ROOT = Path(__file__).resolve().parents[1]


def _case(case_id: str) -> tuple[dict, list[dict]]:
    folder = ROOT / "data" / "cases" / case_id
    return (
        json.loads((folder / "ground_truth.json").read_text(encoding="utf-8")),
        json.loads((folder / "materials.json").read_text(encoding="utf-8")),
    )


@pytest.mark.parametrize("case_id", ["A", "B", "C"])
def test_other_cases_keep_their_documented_gap_in_chunked_review(case_id: str):
    ground_truth, materials = _case(case_id)
    rules = load_rules(ROOT / "data" / "standards" / "element_rules.yaml")
    crime_id = ground_truth["crime_id"]
    defect = next(item for item in ground_truth["defects"] if item["type"] == "gap")
    element_id = defect["element"]
    assert any(item["element_id"] == element_id for item in rules[crime_id]["elements"]), (
        "The documented gap must still refer to an active rule element"
    )

    coverage = {
        "element_id": element_id,
        "verdict": "partial",
        "search_log_ids": ["L-offline"],
        "linked_material_ids": [materials[0]["material_id"]],
        "note": "现有材料不足，保留原案标注的待查缺口。",
    }
    chunks = [materials[start : start + 7] for start in range(0, len(materials), 7)]
    fixture = {
        "chunks": [
            {
                "findings": [],
                "key_facts": [
                    {"material_id": chunk[0]["material_id"], "quoted_text": chunk[0]["text"][:100]}
                ],
                "coverage": [coverage],
            }
            for chunk in chunks
        ],
        "reduce": {
            "findings": [
                {
                    "type": "gap",
                    "statement": defect["desc"],
                    "rule_ref": f"R-{crime_id}-{element_id}",
                    "search_log_ids": ["L-offline"],
                }
            ],
            "coverage": [coverage],
        },
    }

    findings, merged_coverage, _, _ = build_chunked(
        materials,
        rules,
        crime_id,
        case_id,
        ["L-offline"],
        chunk_size=7,
        fixture=fixture,
        mock=True,
    )

    assert [finding.statement for finding in findings if finding.type == "gap"] == [defect["desc"]]
    assert (
        next(item for item in merged_coverage if item["element_id"] == element_id)["verdict"]
        == "partial"
    )


@pytest.mark.parametrize(
    ("case_id", "shared_material_id"),
    [("A", "A-07-001"), ("B", "B-12-001"), ("C", "C-10-001")],
)
def test_other_cases_keep_distinct_conflicts_even_with_a_shared_audit_source(
    case_id: str, shared_material_id: str
):
    ground_truth, materials = _case(case_id)
    crime_id = ground_truth["crime_id"]
    audit_source = next(m for m in materials if m["material_id"] == shared_material_id)
    conflicts = [item for item in ground_truth["defects"] if item["type"] == "conflict"][:2]
    findings = [
        Finding(
            type="conflict",
            statement=item["desc"],
            rule_ref=f"R-{crime_id}-elm4",
            citations=[
                Citation(
                    state="verified",
                    material_id=shared_material_id,
                    quoted_text=audit_source["text"][:80],
                    locator={"path": "exact", "score": 1.0},
                )
            ],
        )
        for item in conflicts
    ]

    # This stresses deduplication only: the shared source is not a validity judgment.
    deduped, _, _ = Adjudicator({}, crime_id, []).adjudicate(findings, [])
    assert [finding.statement for finding in deduped] == [item["desc"] for item in conflicts]
