"""Auditor must keep parser document labels separate from legal categories."""

from __future__ import annotations

from app.agents.auditor import Auditor
from app.schemas import Citation, Finding

MATERIALS = [
    {"material_id": "T-01-001", "doc_type": "讯问笔录", "text": "供述原文。"},
    {"material_id": "T-02-001", "doc_type": "司法审计报告", "text": "审计原文。"},
    {"material_id": "T-03-001", "doc_type": "电子数据导出件", "text": "电子记录原文。"},
]
RULES = {"crime224": {"elements": [{"element_id": "elm1"}]}}


def _auditor() -> Auditor:
    return Auditor(RULES, "crime224", [], materials=MATERIALS)


def test_parser_doc_types_are_not_forced_into_legal_evidence_categories():
    auditor = _auditor()

    assert auditor.evidence_types(MATERIALS) == []
    assert auditor.source_document_types(MATERIALS) == [
        "讯问笔录",
        "司法审计报告",
        "电子数据导出件",
    ]
    assert auditor.review_context == ""


def test_available_review_points_are_never_labelled_as_applied_checks():
    audit = _auditor()
    reference = audit.review_points_for(["T-01-001", "T-02-001"])

    assert reference["evidence_types"] == []
    assert reference["review_points"] == []
    assert reference["review_reference_status"] in {
        "available_not_applied",
        "unavailable",
    }


def test_auditor_events_distinguish_raw_doc_types_from_unapplied_references():
    finding = Finding(
        type="conflict",
        severity="medium",
        statement="两份材料记载的金额存在差异，需核实。",
        rule_ref="R-crime224-elm1",
        citations=[
            Citation(
                state="verified",
                material_id="T-01-001",
                quoted_text="供述原文。",
                locator={"path": "exact", "span": [0, 5], "score": 1.0},
            )
        ],
    )
    _, intercepted, events = _auditor().review([finding])

    assert intercepted == 0
    released = next(event for event in events if event.event_type == "finding_released")
    assert released.payload["evidence_types"] == []
    assert released.payload["review_points"] == []
    assert released.payload["review_reference_status"] in {
        "available_not_applied",
        "unavailable",
    }

    summary = next(event for event in events if event.event_type == "stage_completed")
    basis = summary.payload["review_basis"]
    assert basis["evidence_types"] == []
    assert basis["source_doc_types"] == [
        "讯问笔录",
        "司法审计报告",
        "电子数据导出件",
    ]
    assert basis["context_chars"] == 0
    assert basis["review_reference_status"] in {
        "available_not_applied",
        "unavailable",
    }


def test_independent_checks_are_not_bound_to_crime_elements_or_arbitrary_law_text():
    citation = Citation(
        state="verified", material_id="T-01-001", quoted_text="供述原文。",
        locator={"path": "exact", "span": [0, 5], "score": 1.0},
    )
    check = Finding(type="procedure", statement="提取人字段明确列出一名人员",
                    rule_ref="C-RECON-EXTRACTOR", citations=[citation])
    passed, intercepted, events = _auditor().review([check])
    assert passed == [check] and intercepted == 0
    released = next(event for event in events if event.event_type == "finding_released")
    assert released.payload["check_reference"]["legal_review"] == "unreviewed_reference"
    assert _auditor().review([check.model_copy(update={"rule_ref": "自报法条"})])[1] == 1
    assert _auditor().review([check.model_copy(update={"type": "conflict"})])[1] == 1
