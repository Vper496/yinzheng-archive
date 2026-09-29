"""The second opinion must not promote a suggested narrower issue to a finding."""

import json

from app.agents.llm import LLMReply
from app.agents.scoped_review import _sources, review
from app.schemas import Citation, Finding


def _finding(statement: str) -> Finding:
    return Finding(
        type="procedure",
        statement=statement,
        rule_ref="R-crime264-elm1",
        citations=[Citation(material_id="M-1", quoted_text="设备时间慢6分钟")],
    )


def _reply(data: dict) -> LLMReply:
    return LLMReply(
        content=json.dumps(data, ensure_ascii=False),
        provider="deepseek",
        model="deepseek-flash",
        mock=False,
    )


def test_mixed_claim_moves_to_pending_without_losing_independent_clue():
    finding = _finding("模拟校验标识违法，设备时间慢6分钟且无校时日志")
    materials = [
        {
            "material_id": "M-1",
            "source_file": "提取记录.txt",
            "doc_type": "电子数据",
            "title": "提取记录",
            "text": "模拟校验标识仅供测试字段抽取；设备时间慢6分钟，尚未发现自动校时日志。",
        }
    ]
    responses = iter(
        [
            _reply(
                {
                    "facts": [
                        {
                            "claim": "设备时间慢6分钟，尚未发现自动校时日志",
                            "status": "supported",
                            "source_ids": ["M-1"],
                        }
                    ],
                    "source_limit": "仅核对所选摘录",
                }
            ),
            _reply(
                {
                    "verdict": "unsupported",
                    "reason": "模拟标识仅供测试；原结论过满",
                    "preserve_point": "设备时间慢6分钟，尚未发现自动校时日志",
                    "narrow_issue": "核对设备时间基准",
                }
            ),
            _reply(
                {
                    "keep_pending": True,
                    "issue": "设备时间慢6分钟且无自动校时日志，核对时间基准",
                    "source_ids": ["M-1"],
                    "reason": "材料明确记载时间基准待核",
                }
            ),
        ]
    )

    result = review([finding], materials, {}, "crime264", chat_fn=lambda *_: next(responses))

    assert result.performed and result.error == ""
    assert result.findings == []
    assert len(result.pending) == 1
    assert "设备时间" in result.pending[0]["narrow_issue"]
    assert result.pending[0]["verdict"] == "unsupported"


def test_invalid_model_source_id_does_not_partially_change_findings():
    finding = _finding("设备时间慢6分钟")
    response = _reply(
        {
            "facts": [{"claim": "设备时间慢6分钟", "status": "supported", "source_ids": ["FAKE"]}],
            "source_limit": "仅核对所选摘录",
        }
    )
    result = review(
        [finding],
        [{"material_id": "M-1", "source_file": "提取记录.txt", "text": "设备时间慢6分钟"}],
        {},
        "crime264",
        chat_fn=lambda *_: response,
    )

    assert not result.performed
    assert result.findings == [finding]
    assert result.pending == []
    assert "invalid fact or source" in result.error


def test_rejected_positive_facts_do_not_become_pending_issues():
    finding = _finding("本块未见提取登记，因此程序违法")
    replies = iter(
        [
            _reply(
                {
                    "facts": [
                        {
                            "claim": "同文书已记载提取登记",
                            "status": "contradicted",
                            "source_ids": ["M-1"],
                        }
                    ],
                    "source_limit": "同文书段落已核对",
                }
            ),
            _reply(
                {
                    "verdict": "unsupported",
                    "reason": "提取登记实际存在",
                    "preserve_point": "有提取登记",
                    "narrow_issue": "结合已有登记再核查",
                }
            ),
            _reply(
                {
                    "keep_pending": False,
                    "issue": "",
                    "source_ids": [],
                    "reason": "只有已存在的正常登记，没有具体异常",
                }
            ),
        ]
    )
    result = review(
        [finding],
        [{"material_id": "M-1", "source_file": "同份登记.txt", "text": "提取登记已记载"}],
        {},
        "crime264",
        chat_fn=lambda *_: next(replies),
    )

    assert result.performed and result.findings == []
    assert result.pending == []
    assert len(result.rejected) == 1


def test_retrieval_includes_other_paragraphs_of_the_cited_document():
    finding = _finding("本块未见血样提取登记")
    materials = [
        {
            "material_id": "M-1",
            "source_file": "同份登记.txt",
            "text": "呼气测试结果108mg/100ml",
        },
        {
            "material_id": "M-2",
            "source_file": "同份登记.txt",
            "text": "23时12分提取血样，周某和在场人员签名",
        },
        {"material_id": "M-3", "source_file": "另一文书.txt", "text": "其他事项"},
    ]

    selected = _sources(finding, materials)

    assert {item["material_id"] for item in selected} >= {"M-1", "M-2"}


def test_pending_dedup_uses_narrow_issue_across_original_types():
    first = _finding("原程序候选混入YS041的96mg/100ml和67mg/100ml")
    second = Finding(
        type="conflict",
        statement="原冲突候选也写YS041的96mg/100ml和67mg/100ml",
        rule_ref="R-crime264-elm1",
        citations=[Citation(material_id="M-2", quoted_text="67mg/100ml")],
    )
    materials = [
        {"material_id": "M-1", "source_file": "报告.txt", "text": "YS041为96mg/100ml"},
        {"material_id": "M-2", "source_file": "原始记录.txt", "text": "YS041为67mg/100ml"},
    ]
    source = _reply(
        {
            "facts": [{"claim": "数值不同", "status": "supported", "source_ids": ["M-1", "M-2"]}],
            "source_limit": "仅选中材料",
        }
    )
    reason = _reply(
        {
            "verdict": "unsupported",
            "reason": "原结论混有过度推断",
            "preserve_point": "同一样本两项数值不同",
            "narrow_issue": "核对数值差异",
        }
    )
    triage = _reply(
        {
            "keep_pending": True,
            "issue": "同一样本YS041分别记载96mg/100ml与67mg/100ml，需核对",
            "source_ids": ["M-1", "M-2"],
            "reason": "同一对象数值不同",
        }
    )
    dedup = _reply({"groups": [{"ids": ["q0", "q1"], "reason": "同一数值差异"}]})
    responses = iter([source, reason, triage, source, reason, triage, dedup])

    result = review(
        [first, second],
        materials,
        {},
        "crime264",
        chat_fn=lambda *_: next(responses),
    )

    assert result.performed
    assert len(result.pending) == 1
    assert result.duplicate_groups[0]["ids"] == ["q0", "q1"]
