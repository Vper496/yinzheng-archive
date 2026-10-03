"""Regression coverage for Functional Builder element-draft boundaries."""

from __future__ import annotations

from app import orchestrator
from app.agents.scoped_review import ScopedReviewResult
from app.orchestrator import RunOutcome


ELEMENTS = [
    {"element_id": "elm1", "desc": "第一项", "law_basis": "规则一", "required_evidence": [], "checks": []},
    {"element_id": "elm2", "desc": "第二项", "law_basis": "规则二", "required_evidence": [], "checks": []},
]


def _valid_draft(element_id: str, search_log_ids: list[str]) -> dict:
    element = next(item for item in ELEMENTS if item["element_id"] == element_id)
    return {
        "element_id": element_id,
        "review_status": "draft",
        "requirements": {
            "desc": element["desc"],
            "law_basis": element["law_basis"],
            "required_evidence": [],
            "checks": [],
        },
        "fact_ids": [],
        "candidate_ids": [],
        "applicability_draft": {
            "scope": "whole_element",
            "status": "uncertain",
            "branches_complete": False,
            "branches": [],
            "basis_fact_ids": [],
            "reason": "待核。",
            "authority": "unverified/incomplete",
        },
        "linked_material_ids": [],
        "search_log_ids": search_log_ids,
        "note": "Builder 草稿，未经覆盖审核。",
    }


def test_builder_draft_validation_distinguishes_empty_and_partial_sets():
    empty = orchestrator._builder_coverage_draft_errors([], ELEMENTS)
    assert empty["missing_element_ids"] == ["elm1", "elm2"]

    partial = orchestrator._builder_coverage_draft_errors(
        [_valid_draft("elm1", ["L-test-1"])],
        ELEMENTS,
    )
    assert partial["missing_element_ids"] == ["elm2"]
    normalized = orchestrator._builder_coverage_drafts_with_placeholders(
        [_valid_draft("elm1", ["L-test-1"])],
        ELEMENTS,
        {"elm1": "L-test-1", "elm2": "L-test-2"},
    )
    assert [item["element_id"] for item in normalized] == ["elm1", "elm2"]
    assert normalized[0]["review_status"] == "draft"
    assert normalized[1]["review_status"] == "incomplete"
    assert normalized[1]["fact_ids"] == []
    assert normalized[1]["candidate_ids"] == []


def test_builder_draft_validation_handles_duplicates_unknown_bad_shapes_and_unhashable_ids():
    raw = [
        _valid_draft("elm1", ["L-test-1"]),
        _valid_draft("elm1", ["L-test-1"]),
        {"element_id": "unknown"},
        {"element_id": []},
        {"element_id": {}},
        {"element_id": "elm2"},
    ]

    errors = orchestrator._builder_coverage_draft_errors(raw, ELEMENTS)

    assert errors["missing_element_ids"] == ["elm2"]
    assert errors["duplicate_element_ids"] == ["elm1"]
    assert errors["unknown_element_ids"] == ["unknown"]
    assert errors["invalid_draft_count"] == 3
    normalized = orchestrator._builder_coverage_drafts_with_placeholders(
        raw,
        ELEMENTS,
        {"elm1": "L-test-1", "elm2": "L-test-2"},
    )
    assert [item["element_id"] for item in normalized] == ["elm1", "elm2"]
    assert normalized[1]["review_status"] == "incomplete"


def test_invalid_builder_drafts_block_coverage_and_preserve_raw_checkpoint(monkeypatch):
    materials = [
        {
            "material_id": "M-1",
            "case_id": "T",
            "doc_type": "其他",
            "title": "材料",
            "source_file": "record.txt",
            "page": 0,
            "seq": 1,
            "text": "仅用于结构回归的测试材料。",
        }
    ]
    rules = {
        "crimeT": {
            "crime_name": "本轮规则名称",
            "law_ref": "本轮规则来源",
            "elements": ELEMENTS,
        }
    }
    raw_drafts = [
        _valid_draft("elm1", ["placeholder-log"]),
        _valid_draft("elm1", ["placeholder-log"]),
        {"element_id": "unknown"},
        {"element_id": []},
        {"element_id": {}},
        {"element_id": "elm2"},
    ]

    def fake_builder(*args, **kwargs):
        # The fixture also exercises the checkpoint sanitizer before the result
        # arrives, as a complete status with an incomplete draft set is invalid.
        kwargs["checkpoint_callback"](
            {
                "status": "complete",
                "builder_status": {"state": "complete", "phase": "coverage_drafts"},
                "coverage_drafts": raw_drafts,
                "candidate_drafts": [],
                "facts": [],
                "fact_registry": None,
                "metadata": {"builder_status": {"state": "complete"}},
            }
        )
        return [], raw_drafts, [], {
            "provider": "test",
            "model": "fixture",
            "builder_status": {"state": "complete"},
            "fact_registry": None,
        }

    def unexpected_coverage(*args, **kwargs):
        raise AssertionError("coverage review must be skipped for incomplete Builder drafts")

    monkeypatch.setattr(orchestrator.functional_builder, "build", fake_builder)
    monkeypatch.setattr(orchestrator.reconciler, "run", lambda *args, **kwargs: [])
    monkeypatch.setattr(
        orchestrator.scoped_review,
        "review",
        lambda *args, **kwargs: ScopedReviewResult(findings=[]),
    )
    monkeypatch.setattr(orchestrator.coverage_review, "review", unexpected_coverage)
    checkpoints = []

    def save_checkpoint(value):
        checkpoints.append(value)
        return True

    items = list(
        orchestrator.review_iter(
            materials,
            rules,
            "crimeT",
            "T",
            mock=False,
            run_id="T-builder-draft-boundary",
            checkpoint_callback=save_checkpoint,
        )
    )
    outcome = next(item for item in items if isinstance(item, RunOutcome))

    assert outcome.findings == []
    assert outcome.fact_registry is None
    assert [item["element_id"] for item in outcome.coverage] == ["elm1", "elm2"]
    assert all(item["verdict"] is None for item in outcome.coverage)
    assert all(item["coverage_state"] == "unverified" for item in outcome.coverage)
    assert outcome.result_snapshot["stage_statuses"]["coverage_review"] == "incomplete"
    assert outcome.result_snapshot["rule_context"] == {
        "crime_id": "crimeT",
        "crime_name": "本轮规则名称",
        "law_ref": "本轮规则来源",
        "source": "run_input_rules",
        "legal_review": "unverified",
    }

    diagnostics = outcome.result_snapshot["draft_diagnostics"]["builder_coverage"]
    assert diagnostics["raw_coverage_drafts_by_source"]["checkpoint"] == raw_drafts
    assert diagnostics["raw_coverage_drafts_by_source"]["result"] == raw_drafts
    assert len(checkpoints) == 1
    assert checkpoints[0]["builder_coverage_drafts_raw"] == raw_drafts
    assert checkpoints[0]["coverage_drafts"][1]["review_status"] == "incomplete"
    assert checkpoints[0]["payload"]["builder"]["builder_coverage_drafts_raw"] == raw_drafts
