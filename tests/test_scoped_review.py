"""The second opinion must not promote a suggested narrower issue to a finding."""

import json

import pytest

from app.agents.llm import LLMReply
from app.agents.scoped_review import _sources, review
from app.orchestrator import RunOutcome, review_iter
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


def test_invalid_model_source_id_moves_unverified_candidate_to_pending():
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
    assert result.findings == []
    assert len(result.pending) == 1
    assert result.pending[0]["verdict"] == "unverified"
    assert result.pending[0]["original_finding"] == finding.model_dump(mode="json")
    assert "invalid fact or source" in result.error


@pytest.mark.parametrize("status", ["not_shown", "contradicted"])
def test_conclusion_check_cannot_confirm_a_claim_rejected_by_the_source_check(status):
    finding = _finding("设备时间慢6分钟且全卷没有校时记录")
    replies = iter(
        [
            _reply(
                {
                    "facts": [
                        {"claim": "设备时间慢6分钟", "status": "supported", "source_ids": ["M-1"]},
                        {"claim": "全卷没有校时记录", "status": status, "source_ids": []},
                    ],
                    "source_limit": "仅选中材料",
                }
            ),
            _reply(
                {
                    "verdict": "supported",
                    "reason": "结论层误判全部有据",
                    "preserve_point": "",
                    "narrow_issue": "",
                }
            ),
            _reply(
                {
                    "keep_pending": True,
                    "issue": "设备时间慢6分钟，核查校时情况",
                    "source_ids": ["M-1"],
                    "reason": "仅保留有据异常",
                }
            ),
        ]
    )
    result = review(
        [finding],
        [{"material_id": "M-1", "source_file": "记录.txt", "text": "设备时间慢6分钟"}],
        {},
        "crime264",
        chat_fn=lambda *_: next(replies),
    )
    assert result.performed and result.calls == 3
    assert result.findings == []
    assert len(result.pending) == 1
    assert result.pending[0]["verdict"] == ("uncertain" if status == "not_shown" else "unsupported")
    assert "材料核对未支持全部事实主张" in result.pending[0]["reason"]


def test_payment_error_moves_every_candidate_to_pending():
    findings = [_finding("设备时间慢6分钟"), _finding("缺少校时日志")]

    def payment_error(*_args):
        raise RuntimeError("402 Payment Required")

    result = review(
        findings,
        [{"material_id": "M-1", "source_file": "提取记录.txt", "text": "设备时间慢6分钟"}],
        {},
        "crime264",
        chat_fn=payment_error,
    )

    assert not result.performed
    assert result.findings == []
    assert result.calls == 0
    assert [item["verdict"] for item in result.pending] == ["unverified", "unverified"]
    assert [item["original_finding"] for item in result.pending] == [
        finding.model_dump(mode="json") for finding in findings
    ]
    assert "402 Payment Required" in result.error


def test_pipeline_and_api_do_not_publish_unreviewed_finding(monkeypatch):
    import importlib

    from fastapi.testclient import TestClient

    from app import orchestrator

    api_module = importlib.import_module("app.api.app")

    materials = [
        {
            "material_id": f"T-{index}-1",
            "case_id": "T",
            "doc_type": "询问笔录",
            "title": f"材料{index}",
            "source_file": f"tests/{index}.docx",
            "page": 0,
            "seq": 1,
            "text": "设备时间慢6分钟。",
        }
        for index in range(1, 17)
    ]
    finding = Finding(
        type="conflict",
        statement="设备时间慢6分钟，需要核对时间基准",
        rule_ref="R-crime264-elm2",
        citations=[Citation(material_id="T-1-1", quoted_text="设备时间慢6分钟")],
    )
    monkeypatch.setattr(
        orchestrator.builder,
        "build_chunked",
        lambda *args, **kwargs: (
            [finding],
            [],
            [],
            {"provider": "test", "model": "test", "prompt_version": "test"},
        ),
    )
    monkeypatch.setattr(orchestrator.reconciler, "run", lambda *args, **kwargs: [])

    def payment_error(*_args):
        raise RuntimeError("402 Payment Required")

    monkeypatch.setattr(orchestrator.scoped_review.llm, "chat", payment_error)
    rules = {"crime264": {"elements": [{"element_id": "elm2", "desc": "盗窃行为"}]}}
    items = list(
        review_iter(
            materials,
            rules,
            "crime264",
            "T",
            mock=False,
            run_id="T-scoped-payment",
            scoped_review_enabled=True,
        )
    )
    outcome = next(item for item in items if isinstance(item, RunOutcome))
    assert outcome.findings == []
    assert len(outcome.pending_review) == 1
    assert outcome.pending_review[0]["verdict"] == "unverified"
    assert any(
        item.stage == "auditor"
        and item.event_type == "stage_completed"
        and item.payload.get("mode") == "scoped"
        and item.payload["error"] == "RuntimeError: 402 Payment Required"
        for item in items
        if not isinstance(item, RunOutcome)
    )

    monkeypatch.setattr(api_module, "review_iter", lambda *args, **kwargs: iter(items))
    with TestClient(api_module.create_app()) as client:
        response = client.post("/api/v1/cases/A/runs", json={"mock": False})
        assert response.status_code == 200
        run_id = response.json()["run_id"]
        assert client.get(f"/api/v1/runs/{run_id}/events").status_code == 200
        detail = client.get(f"/api/v1/runs/{run_id}").json()
        listed = client.get(f"/api/v1/runs/{run_id}/findings").json()
        assert detail["pending_review"] == outcome.pending_review
        assert listed["items"] == []
        assert listed["pending_review"] == outcome.pending_review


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


@pytest.mark.parametrize(
    "second_verdict,different_value",
    [("supported", False), ("uncertain", False), ("supported", True)],
)
def test_confirmed_cross_type_duplicates_require_the_same_grounded_core(
    second_verdict, different_value
):
    first = Finding(
        type="conflict",
        statement="同一样本YS041的报告记载96mg/100ml，原始记录记载67mg/100ml，数值差异尚无解释",
        rule_ref="R-crime133-elm2",
        citations=[Citation(material_id="M-1", quoted_text="96mg/100ml")],
    )
    second = Finding(
        type="gap",
        statement=(
            "在已检索范围内未发现同一样本的报告96mg/100ml与原始记录"
            + ("60" if different_value else "67")
            + "mg/100ml数值差异的解释"
        ),
        rule_ref=first.rule_ref,
    )
    materials = [
        {"material_id": "M-1", "source_file": "报告.txt", "text": "YS041为96mg/100ml"},
        {"material_id": "M-2", "source_file": "记录.txt", "text": "YS041为67mg/100ml及60mg/100ml"},
    ]
    source = _reply(
        {
            "facts": [
                {"claim": "两项数值有据", "status": "supported", "source_ids": ["M-1", "M-2"]}
            ],
            "source_limit": "选中原文",
        }
    )
    supported = _reply(
        {"verdict": "supported", "reason": "数值差异有据", "preserve_point": "", "narrow_issue": ""}
    )
    responses = [source, supported, source]
    responses.append(
        _reply(
            {
                "verdict": second_verdict,
                "reason": "只保留有据差异",
                "preserve_point": "数值差异",
                "narrow_issue": "数值差异",
            }
        )
    )
    if second_verdict != "supported":
        responses.append(
            _reply(
                {
                    "keep_pending": True,
                    "issue": first.statement,
                    "source_ids": ["M-1", "M-2"],
                    "reason": "差异有据",
                }
            )
        )
    responses.append(_reply({"groups": [{"ids": ["q0", "q1"], "reason": "模型提议同一问题"}]}))
    replies = iter(responses)

    def chat(role, system, user):
        from app.agents.scoped_review import DEDUP_SYSTEM

        if system == DEDUP_SYSTEM:
            issues = json.loads(user)["issues"]
            assert issues[0]["effective_issue"] == first.statement
            assert issues[1]["effective_issue"] == (
                first.statement if second_verdict == "uncertain" else second.statement
            )
            assert set(issues[0]["checked_source_ids"]) == {"M-1"}
        return next(replies)

    result = review([first, second], materials, {}, "crime133", chat_fn=chat)
    assert result.performed and not result.error
    assert result.pending == []
    assert result.findings == ([first, second] if different_value else [first])
    if not different_value:
        assert result.rejected[0][1] == "duplicate of q0"


@pytest.mark.parametrize("different_topic", [False, True])
def test_same_sources_allow_paraphrases_but_preserve_independent_topics(different_topic):
    from app.agents.scoped_review import _same_reviewed_problem

    statements = (
        ["A041合同价格1000元与B041登记价格2000元矛盾", "A041合同数量10件与B041登记数量12件矛盾"]
        if different_topic
        else [
            "A041合同价格1000元与B041登记价格2000元矛盾",
            "依据A041和B041，交易单据显示2000元，相较1000元约定存在价款差额，应核对",
        ]
    )
    items = [
        {
            "finding": Finding(
                type="conflict",
                statement=statement,
                rule_ref="R-X",
                citations=[Citation(material_id=mid, quoted_text="原文") for mid in ("M1", "M2")],
            ),
            "source_check": {"facts": [{"status": "supported", "source_ids": ["M1", "M2"]}]},
            "reason_check": {"verdict": "supported"},
            "triage": None,
        }
        for statement in statements
    ]
    assert _same_reviewed_problem(*items) is not different_topic
