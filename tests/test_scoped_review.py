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
