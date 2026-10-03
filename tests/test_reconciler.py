"""Regression coverage for scoped, source-bounded deterministic checks."""

from __future__ import annotations

import json
from pathlib import Path

from app.agents import reconciler
from app.schemas import Citation, Finding

BASE = Path("data/cases")


def _mats(case: str) -> list[dict]:
    return json.loads((BASE / case / "materials.json").read_text(encoding="utf-8"))


def _amount_pair(stat_text: str, audit_text: str) -> list[dict]:
    return [
        {
            "material_id": "X-01-001",
            "case_id": "X",
            "doc_type": "其他",
            "title": "涉案数额统计表",
            "source_file": "data/cases/X/01.docx",
            "page": 0,
            "seq": 1,
            "text": stat_text,
        },
        {
            "material_id": "X-02-001",
            "case_id": "X",
            "doc_type": "司法审计报告",
            "title": "司法审计报告",
            "source_file": "data/cases/X/02.docx",
            "page": 0,
            "seq": 1,
            "text": audit_text,
        },
    ]


def test_case_b_integrity_gap_is_detected_but_unscoped_amounts_are_not_compared():
    candidates = reconciler.run(_mats("B"))
    checks = {candidate["check_id"] for candidate in candidates}

    assert "RECON-INTEGRITY" in checks
    # Its displayed totals have different date ranges and no identical scoped core.
    assert "RECON-AMOUNT" not in checks


def test_case_c_checks_integrity_extractor_scope_and_freeze_fields():
    checks = {candidate["check_id"] for candidate in reconciler.run(_mats("C"))}

    assert {"RECON-INTEGRITY", "RECON-EXTRACTOR", "RECON-FREEZE"} <= checks


def test_case_a_has_no_deterministic_false_positive():
    assert reconciler.run(_mats("A")) == []


def test_amount_comparison_requires_same_explicit_object_period_and_basis():
    materials = _amount_pair(
        "甲公司账户于2025年1月1日至2025年1月31日转账涉案金额合计1000元。",
        "甲公司账户于2025年1月1日至2025年1月31日转账涉案金额合计1500元。",
    )

    candidates = reconciler.check_amount_reconciliation(materials)

    assert len(candidates) == 1
    assert candidates[0]["type"] == "conflict"
    assert len(candidates[0]["citations"]) == 2
    assert "500元" in candidates[0]["statement"]


def test_ambiguous_amounts_do_not_use_each_document_maximum():
    materials = _amount_pair(
        "甲账户收款合计100元；乙账户转账合计90000元。",
        "甲账户收款合计120元；乙账户转账合计92000元。",
    )

    assert reconciler.check_amount_reconciliation(materials) == []
    assert reconciler.amount_exemptions(materials) == []


def test_scoped_explanation_is_the_only_amount_exemption():
    period = "2025年1月1日至2025年1月31日"
    materials = _amount_pair(
        f"甲公司账户于{period}转账涉案金额合计1000元。"
        f"甲公司账户于{period}转账差额500元系手续费。",
        f"甲公司账户于{period}转账涉案金额合计1500元。",
    )

    assert reconciler.check_amount_reconciliation(materials) == []
    exemptions = reconciler.amount_exemptions(materials)
    assert len(exemptions) == 1
    assert exemptions[0]["object"] == "甲公司账户"
    assert exemptions[0]["period"] == period
    assert exemptions[0]["basis"] == "转账"
    assert exemptions[0]["amounts_yuan"] == ["1000", "1500"]
    assert exemptions[0]["difference_yuan"] == "500"


def test_integrity_sealing_alternative_is_checked_across_file_paragraphs():
    materials = [
        {
            "material_id": "X-01-001",
            "case_id": "X",
            "doc_type": "提取笔录",
            "title": "提取笔录",
            "source_file": "data/cases/X/extraction.docx",
            "text": "对电脑内电子数据进行提取，导出文件随卷附送。",
        },
        {
            "material_id": "X-01-002",
            "case_id": "X",
            "doc_type": "提取笔录",
            "title": "提取笔录",
            "source_file": "data/cases/X/extraction.docx",
            "text": "电子数据已封存原始存储介质。",
        },
    ]

    assert reconciler.check_evidence_integrity(materials) == []


def test_extractor_count_requires_electronic_data_and_an_unambiguous_named_field():
    paper_record = {
        "material_id": "X-01-001",
        "doc_type": "提取笔录",
        "title": "提取笔录",
        "source_file": "data/cases/X/paper.docx",
        "text": "提取人：张某。现场提取纸质合同。",
    }
    electronic_record = {
        **paper_record,
        "material_id": "X-02-001",
        "source_file": "data/cases/X/electronic.docx",
        "text": "对手机微信电子数据进行提取。提取人：张某等人。",
    }

    assert reconciler.check_extractor_count([paper_record]) == []
    assert reconciler.check_extractor_count([electronic_record]) == []


def test_freeze_notice_missing_period_does_not_claim_amount_missing():
    notice = {
        "material_id": "X-03-001",
        "doc_type": "文书",
        "title": "协助冻结财产通知书",
        "source_file": "data/cases/X/freeze.docx",
        "text": "协助冻结财产通知书：冻结数额为1000元。",
    }

    candidates = reconciler.check_freeze_notice([notice])

    assert len(candidates) == 1
    assert "明确冻结期限" in candidates[0]["statement"]
    assert "明确冻结数额" not in candidates[0]["statement"]


def test_unrelated_date_range_does_not_satisfy_freeze_period():
    notice = {
        "material_id": "X-03-001",
        "doc_type": "文书",
        "title": "协助冻结财产通知书",
        "source_file": "data/cases/X/freeze.docx",
        "text": (
            "协助冻结财产通知书：冻结甲账户。"
            "办案期限为2025年1月1日至2025年1月31日。冻结金额为1000元。"
        ),
    }

    candidates = reconciler.check_freeze_notice([notice])

    assert len(candidates) == 1
    assert "明确冻结期限" in candidates[0]["statement"]
    assert "明确冻结数额" not in candidates[0]["statement"]


def test_explicit_freeze_date_range_satisfies_freeze_period():
    notice = {
        "material_id": "X-03-001",
        "doc_type": "文书",
        "title": "协助冻结财产通知书",
        "source_file": "data/cases/X/freeze.docx",
        "text": (
            "协助冻结财产通知书：冻结甲账户。"
            "冻结期间为2025年1月1日至2025年1月31日。冻结金额为1000元。"
        ),
    }

    assert reconciler.check_freeze_notice([notice]) == []


def test_detect_keyword_miss_never_becomes_a_definite_gap():
    rules = {
        "crime224": {
            "elements": [
                {
                    "element_id": "elm1",
                    "required_evidence": [{"type": "身份材料", "detect": ["户籍证明"]}],
                }
            ]
        }
    }
    materials = [{"material_id": "X-01-001", "text": "张某，男，二十五岁，身份已核实。"}]

    assert reconciler.check_required_evidence_detect(materials, rules, "crime224") == []


def test_retrieval_hints_keep_keyword_hits_and_misses_separate_from_findings():
    materials = [
        {"material_id": "X-01-001", "text": "张某，身份已核实。"},
        {"material_id": "X-02-001", "text": "身份证复印件在卷。"},
    ]
    rules = {
        "crime224": {
            "elements": [
                {
                    "element_id": "elm1",
                    "required_evidence": [
                        {"type": "身份材料", "detect": ["户籍证明", "身份证"]},
                    ],
                }
            ]
        }
    }

    hints = reconciler.retrieval_hints(materials, rules, "crime224")

    assert hints == [
        {
            "element_id": "elm1",
            "evidence_type": "身份材料",
            "terms": [
                {
                    "term": "户籍证明",
                    "material_ids": [],
                    "status": "not_found_in_parsed_materials",
                },
                {
                    "term": "身份证",
                    "material_ids": ["X-02-001"],
                    "status": "located",
                },
            ],
        }
    ]


def test_existing_finding_on_same_material_does_not_suppress_an_independent_check():
    material = {
        "material_id": "X-01-001",
        "doc_type": "提取笔录",
        "title": "提取笔录",
        "source_file": "data/cases/X/extraction.docx",
        "text": "对手机微信电子数据进行提取。提取人：张某。",
    }
    existing = [
        Finding(
            type="procedure",
            severity="medium",
            statement="同一来源文件的电子数据提取记载中未检索到完整性校验值。",
            rule_ref="R-crime224-elm1",
            citations=[Citation(material_id="X-01-001", quoted_text=material["text"])],
        )
    ]

    candidates = reconciler.run([material], existing=existing)

    assert {candidate["check_id"] for candidate in candidates} == {
        "RECON-INTEGRITY",
        "RECON-EXTRACTOR",
    }
