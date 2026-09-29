"""Source-to-claim review is exercised with a stub, never a paid model call."""

from __future__ import annotations

import json

from app.agents.llm import LLMReply
from app.agents.semantic_audit import SemanticAuditResult, review
from app.orchestrator import RunOutcome, review_iter
from app.schemas import Citation, Finding

RULES = {"crime264": {"elements": [{"element_id": "elm2", "desc": "盗窃行为"}]}}
MATERIALS = [
    {
        "material_id": "BLIND-a12345-1-1",
        "doc_type": "询问笔录",
        "title": "证人询问",
        "text": "约17时50分看见一人经过。",
    },
    {
        "material_id": "BLIND-a12345-2-1",
        "doc_type": "讯问笔录",
        "title": "嫌疑人讯问",
        "text": "我大约18时取走平板。",
    },
]


def _finding(statement: str, material_id: str) -> Finding:
    return Finding(
        type="conflict",
        statement=statement,
        severity="high",
        rule_ref="R-crime264-elm2",
        citations=[
            Citation(
                state="verified",
                material_id=material_id,
                quoted_text=next(m["text"] for m in MATERIALS if m["material_id"] == material_id),
                locator={"path": "exact", "score": 1.0},
            )
        ],
    )


def test_unsupported_is_removed_and_uncertain_is_retained():
    findings = [
        _finding("两人时间严重冲突", MATERIALS[0]["material_id"]),
        _finding("需要继续核对设备时钟", MATERIALS[1]["material_id"]),
    ]

    def stub(role, system, user):
        assert role == "auditor"
        assert "crime264" in user
        assert "约17时50分" in user
        return LLMReply(
            content=json.dumps(
                {
                    "decisions": [
                        {"id": "q0", "verdict": "unsupported", "reason": "都是大约时间"},
                        {"id": "q1", "verdict": "uncertain", "reason": "没有校时材料"},
                    ]
                }
            ),
            provider="deepseek",
            model="deepseek-flash",
            mock=False,
        )

    result = review(findings, MATERIALS, RULES, "crime264", chat_fn=stub)
    assert result.performed
    assert result.findings == [findings[1]]
    assert result.rejected == [(findings[0], "都是大约时间")]
    assert result.uncertain == [(findings[1], "没有校时材料")]
    assert (result.provider, result.model) == ("deepseek", "deepseek-flash")


def test_unavailable_or_incomplete_review_does_not_pretend_to_audit():
    findings = [_finding("两人时间严重冲突", MATERIALS[0]["material_id"])]

    def mock_stub(role, system, user):
        return LLMReply(content='{"decisions":[]}', provider="mock", model="mock-1", mock=True)

    skipped = review(findings, MATERIALS, RULES, "crime264", chat_fn=mock_stub)
    assert not skipped.performed
    assert skipped.findings == findings
    assert skipped.error

    def incomplete_stub(role, system, user):
        return LLMReply(content='{"decisions":[]}', provider="deepseek", model="flash", mock=False)

    incomplete = review(findings, MATERIALS, RULES, "crime264", chat_fn=incomplete_stub)
    assert not incomplete.performed
    assert incomplete.findings == findings
    assert incomplete.error


def test_fenced_json_review_is_accepted():
    finding = _finding("需要核对两份材料时间", MATERIALS[0]["material_id"])

    def fenced_stub(role, system, user):
        return LLMReply(
            content='```json\n{"decisions":[{"id":"q0","verdict":"uncertain","reason":"需核对时钟"}]}\n```',
            provider="deepseek",
            model="flash",
            mock=False,
        )

    result = review([finding], MATERIALS, RULES, "crime264", chat_fn=fenced_stub)
    assert result.performed
    assert result.uncertain == [(finding, "需核对时钟")]


def test_gap_without_citation_does_not_invoke_semantic_model():
    gap = Finding(
        type="gap",
        statement="在已检索范围内未发现有效价格材料",
        rule_ref="R-crime264-elm2",
        search_log_ids=["L-test-1"],
    )

    def must_not_call(*args, **kwargs):
        raise AssertionError("gap has no cited excerpt")

    result = review([gap], MATERIALS, RULES, "crime264", chat_fn=must_not_call)
    assert result.findings == [gap]
    assert not result.performed


def test_real_pipeline_applies_semantic_rejection_and_records_actual_model(monkeypatch):
    from app import orchestrator

    materials = [
        {
            "material_id": f"T-{i}-1",
            "case_id": "T",
            "doc_type": "询问笔录",
            "title": "证人询问",
            "source_file": f"tests/{i}.docx",
            "page": 0,
            "seq": 1,
            "text": "约17时50分看见一人经过。",
        }
        for i in range(1, 17)
    ]
    finding = Finding(
        type="conflict",
        statement="两人时间严重冲突",
        rule_ref="R-crime264-elm2",
        citations=[Citation(material_id="T-1-1", quoted_text="约17时50分")],
    )

    def fake_build_chunked(*args, **kwargs):
        return (
            [finding],
            [],
            [],
            {
                "provider": "zhipu",
                "model": "glm-5.3-flash",
                "prompt_version": "test-builder",
            },
        )

    def fake_semantic_review(items, mats, rules, crime_id):
        assert items == [finding]
        return SemanticAuditResult(
            findings=[],
            rejected=[(finding, "大约时间并不冲突")],
            provider="deepseek",
            model="deepseek-flash",
            performed=True,
        )

    monkeypatch.setattr(orchestrator.builder, "build_chunked", fake_build_chunked)
    monkeypatch.setattr(orchestrator.reconciler, "run", lambda *args, **kwargs: [])
    monkeypatch.setattr(orchestrator.semantic_audit, "review", fake_semantic_review)
    items = list(review_iter(materials, RULES, "crime264", "T", mock=False, run_id="T-test"))
    outcome = next(item for item in items if isinstance(item, RunOutcome))

    assert outcome.findings == []
    assert outcome.record.intercepted == 1
    assert outcome.record.models["auditor"] == "deepseek/deepseek-flash"
    assert outcome.record.prompt_versions["auditor"] == "semantic-audit-v1"
    assert any(
        item.stage == "auditor"
        and item.event_type == "finding_intercepted"
        and item.payload.get("reason") == "semantic_unsupported"
        for item in items
        if not isinstance(item, RunOutcome)
    )
