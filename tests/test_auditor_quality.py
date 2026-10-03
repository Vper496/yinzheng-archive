"""回归：审计规则归属门禁与裁决器保守去重。"""

from __future__ import annotations

from app.agents.adjudicator import Adjudicator
from app.agents.auditor import Auditor
from app.schemas import Citation, Finding

RULES = {
    "crime224": {"elements": [{"element_id": "elm1"}, {"element_id": "elm2"}]},
    "crime264": {"elements": [{"element_id": "elm1"}]},
}


def _verified_citation(material_id: str = "MAT-PRICE") -> Citation:
    return Citation(
        state="verified",
        material_id=material_id,
        quoted_text="价格认定书与合同所载价格",
        locator={"path": "exact", "score": 1.0},
    )


def _finding(
    statement: str,
    *,
    rule_ref: str = "R-crime224-elm1",
    material_id: str = "MAT-PRICE",
    finding_type: str = "conflict",
) -> Finding:
    citations = [] if finding_type == "gap" else [_verified_citation(material_id)]
    return Finding(
        type=finding_type,
        severity="medium",
        statement=statement,
        rule_ref=rule_ref,
        citations=citations,
    )


def test_auditor_rejects_non_gap_rule_from_another_crime():
    for finding_type in ("conflict", "procedure"):
        finding = _finding("两份材料的表述存在差异", finding_type=finding_type)
        finding.rule_ref = "R-crime264-elm1"

        passed, intercepted, events = Auditor(RULES, "crime224", []).review([finding])

        assert passed == []
        assert intercepted == 1
        assert "规则引用无效：R-crime264-elm1" in events[0].payload["reasons"]


def test_auditor_accepts_rule_for_crime264_when_element_exists():
    finding = _finding("两份材料的表述存在差异", rule_ref="R-crime264-elm1")

    passed, intercepted, _ = Auditor(RULES, "crime264", []).review([finding])

    assert intercepted == 0
    assert passed == [finding]


def test_auditor_rejects_rule_ref_for_missing_element_on_non_gap():
    finding = _finding("两份材料的表述存在差异", rule_ref="R-crime224-elm9")

    passed, intercepted, _ = Auditor(RULES, "crime224", []).review([finding])

    assert passed == []
    assert intercepted == 1


def test_adjudicator_defers_reworded_same_price_issue_to_semantic_dedup():
    first = _finding("价格认定书确认该批模拟设备价格为7200元，与合同记载的4800元不符，需核实价差")
    reworded = _finding(
        "价格认定书认定该批模拟设备价值7200元，合同约定价格为4800元，"
        "两处价格存在差异，应核对价格依据"
    )

    findings, _, _ = Adjudicator({}, "crime224", []).adjudicate([first, reworded], [])

    assert findings == [first, reworded]


def test_adjudicator_keeps_different_issue_on_same_material():
    price_issue = _finding(
        "价格认定书确认该批模拟设备价格为7200元，与合同记载的4800元不符，需核实价差"
    )
    quantity_issue = _finding("交接清单记载该批模拟设备数量为12件，收货记录仅有8件，需核实交付数量")

    findings, _, _ = Adjudicator({}, "crime224", []).adjudicate([price_issue, quantity_issue], [])

    assert findings == [price_issue, quantity_issue]


def test_adjudicator_keeps_same_issue_when_material_differs():
    first = _finding("价格认定书确认该批模拟设备价格为7200元，与合同记载的4800元不符，需核实价差")
    other_material = _finding(
        "价格认定书确认该批模拟设备价格为7200元，与合同记载的4800元不符，需核实价差",
        material_id="MAT-PRICE-2",
    )

    findings, _, _ = Adjudicator({}, "crime224", []).adjudicate([first, other_material], [])

    assert findings == [first, other_material]
