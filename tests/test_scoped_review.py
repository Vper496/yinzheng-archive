"""The second opinion must not promote a suggested narrower issue to a finding."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from app.agents.llm import LLMReply
from app.agents.scoped_review import (
    DEDUP_SYSTEM,
    REASON_SYSTEM,
    SOURCE_SYSTEM,
    _rule_brief,
    _sources,
    review,
)
from app.orchestrator import RunOutcome, review_iter
from app.schemas import Citation, Finding

pytestmark = pytest.mark.usefixtures("retain_context_routes")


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


def _with_source_witnesses(chat_fn):
    """Make scripted source replies select exact text already present in the request."""

    def wrapped(role, system, user, *args, **kwargs):
        reply = chat_fn(role, system, user)
        if system != SOURCE_SYSTEM:
            return reply
        payload = json.loads(user)
        texts = {item["material_id"]: item["text"] for item in payload["selected_excerpts"]}
        data = json.loads(reply.content)
        for fact in data.get("facts", []):
            if fact.get("status") not in {"supported", "contradicted"} or fact.get("quotes"):
                continue
            fact["quotes"] = [
                {"material_id": material_id, "quote": texts[material_id]}
                for material_id in fact.get("source_ids", [])
                if material_id in texts
            ]
        return LLMReply(
            content=json.dumps(data, ensure_ascii=False),
            provider=reply.provider,
            model=reply.model,
            mock=reply.mock,
        )

    return wrapped


def test_rule_brief_passes_full_element_and_crime_law_ref():
    element = {
        "element_id": "elm4",
        "desc": "入罪与情节严重认定",
        "law_basis": "两高2025新解释第三条、第五条" + "长规则依据" * 100,
        "required_evidence": [{"type": "数额认定", "desc": "流水与统计；价格认定书"}],
        "checks": ["逐项核对情节严重双限" * 100, "另一个核查项"],
        "extension": {"branch": ["同一要件的完整分支"]},
    }
    finding = Finding(
        type="gap",
        statement="缺少数额依据",
        rule_ref="R-crime312-elm4",
    )
    rules = {
        "crime312": {
            "law_ref": "刑法第312条；两高2025新解释",
            "elements": [element],
        }
    }

    assert _rule_brief(rules, "crime312", finding) == {
        "crime_law_ref": "刑法第312条；两高2025新解释",
        "element": element,
    }


def test_source_claim_requires_an_exact_quote_and_nonempty_allowed_source():
    from app.agents.scoped_review import _source_check

    source_texts = {"M-1": "设备时间慢6分钟，尚未发现自动校时日志。"}
    missing_quote = {
        "facts": [{"claim": "设备时间慢6分钟", "status": "supported", "source_ids": ["M-1"]}],
        "source_limit": "只核对所选材料",
    }
    with pytest.raises(ValueError, match="exact quote witness"):
        _source_check(json.dumps(missing_quote, ensure_ascii=False), source_texts)

    empty_source = {
        "facts": [
            {
                "claim": "设备时间慢6分钟",
                "status": "contradicted",
                "source_ids": [],
                "quotes": [],
            }
        ],
        "source_limit": "只核对所选材料",
    }
    with pytest.raises(ValueError, match="exact quote witness"):
        _source_check(json.dumps(empty_source, ensure_ascii=False), source_texts)

    one_source_witness = {
        **missing_quote,
        "facts": [
            {
                **missing_quote["facts"][0],
                "source_ids": ["M-1", "M-2"],
                "quotes": [{"material_id": "M-1", "quote": source_texts["M-1"]}],
            }
        ],
    }
    with pytest.raises(ValueError, match="every supported source id"):
        _source_check(
            json.dumps(one_source_witness, ensure_ascii=False),
            {**source_texts, "M-2": "另一段来源原文"},
        )

    paraphrased_quote = {
        **missing_quote,
        "facts": [
            {
                **missing_quote["facts"][0],
                "quotes": [{"material_id": "M-1", "quote": "设备时间落后6分钟"}],
            }
        ],
    }
    with pytest.raises(ValueError, match="verbatim excerpt"):
        _source_check(json.dumps(paraphrased_quote, ensure_ascii=False), source_texts)

    exact_quote = {
        **missing_quote,
        "facts": [
            {
                **missing_quote["facts"][0],
                "quotes": [
                    {"material_id": "M-1", "quote": "设备时间慢6分钟，尚未发现自动校时日志。"}
                ],
            }
        ],
    }
    checked = _source_check(json.dumps(exact_quote, ensure_ascii=False), source_texts)
    assert checked["facts"][0]["quotes"][0]["quote"] == source_texts["M-1"]
    assert checked["facts"][0]["quotes"][0]["quote_ids"]


def test_reconciliation_check_reference_is_not_a_reviewed_crime_rule():
    from app.agents.scoped_review import _corrected_finding

    finding = Finding(
        type="conflict",
        statement="金额统计存在差异",
        rule_ref="C-RECON-AMOUNT",
        citations=[Citation(material_id="M-1", quoted_text="金额统计32000元")],
    )
    brief = _rule_brief({}, "crime264", finding)
    assert brief["check_reference"]["legal_review"] == "unreviewed_reference"
    assert "不是已审核法律规则" in brief["check_reference"]["interpretation"]
    correction = {
        "corrected_type": "gap",
        "corrected_statement": "在已检索范围内未发现金额依据",
    }
    assert _corrected_finding(finding, correction, {}, "crime264") is None


def test_candidate_failure_is_isolated_and_successful_candidate_is_preserved():
    first = _finding("第一项设备时间慢6分钟")
    second = _finding("第二项设备时间慢6分钟")
    source_text = "设备时间慢6分钟，尚未发现自动校时日志。"
    materials = [{"material_id": "M-1", "source_file": "记录.txt", "text": source_text}]

    def chat(role, system, user):
        payload = json.loads(user)
        if system == SOURCE_SYSTEM:
            candidate = payload["candidate"]
            return _reply(
                {
                    "facts": [
                        {
                            "claim": candidate["statement"],
                            "status": "supported",
                            "source_ids": ["M-1"],
                            "quotes": [{"material_id": "M-1", "quote": source_text}],
                        }
                    ],
                    "source_limit": "只核对所选材料",
                }
            )
        if system == REASON_SYSTEM:
            candidate = payload["candidate"]
            if candidate["statement"].startswith("第一项"):
                raise RuntimeError("provider unavailable")
            return _reply(
                {
                    "verdict": "supported",
                    "reason": "原文支持该候选事实",
                    "preserve_point": "",
                    "narrow_issue": "",
                    "type_verdict": "supported",
                    "corrected_type": None,
                    "corrected_statement": "",
                }
            )
        raise AssertionError("unexpected semantic call")

    result = review([first, second], materials, {}, "crime264", chat_fn=chat)
    assert result.findings == [second]
    assert [item["candidate_id"] for item in result.pending] == ["q0"]
    assert result.pending[0]["verdict"] == "unverified"
    assert result.candidate_status["q0"]["semantic"] == "incomplete"
    assert result.candidate_status["q1"]["status"] == "confirmed"
    assert result.stage_status["semantic"] == "incomplete"


def test_failure_metadata_never_persists_raw_exception_text():
    finding = _finding("设备时间慢6分钟")
    sensitive_detail = "Authorization: Bearer secret-token PRIVATE-EXCERPT"

    def failing_chat(*_args, **_kwargs):
        raise RuntimeError(sensitive_detail)

    result = review(
        [finding],
        [{"material_id": "M-1", "source_file": "记录.txt", "text": "设备时间慢6分钟"}],
        {},
        "crime264",
        chat_fn=failing_chat,
    )

    persisted = json.dumps(
        {
            "error": result.error,
            "pending": result.pending,
            "call_records": result.call_records,
        },
        ensure_ascii=False,
    )
    assert "RuntimeError" in persisted
    assert "secret-token" not in persisted
    assert "PRIVATE-EXCERPT" not in persisted
    assert result.call_records[0]["error_detail"] == ""


def test_optional_deadline_is_forwarded_to_compatible_chat_functions():
    finding = _finding("设备时间慢6分钟")
    source_text = "设备时间慢6分钟。"
    deadlines = []

    def chat(role, system, user, *, deadline_seconds=None):
        deadlines.append(deadline_seconds)
        if system == SOURCE_SYSTEM:
            return _reply(
                {
                    "facts": [
                        {
                            "claim": "设备时间慢6分钟",
                            "status": "supported",
                            "source_ids": ["M-1"],
                            "quotes": [{"material_id": "M-1", "quote": source_text}],
                        }
                    ],
                    "source_limit": "只核对所选材料",
                }
            )
        return _reply(
            {
                "verdict": "supported",
                "reason": "材料明确记载设备时间差",
                "preserve_point": "",
                "narrow_issue": "",
                "type_verdict": "supported",
                "corrected_type": None,
                "corrected_statement": "",
            }
        )

    result = review(
        [finding],
        [{"material_id": "M-1", "source_file": "记录.txt", "text": source_text}],
        {},
        "crime264",
        chat_fn=chat,
        deadline_seconds=12,
    )
    assert result.findings == [finding]
    direct_calls = [
        record for record in result.call_records if record["stage"] in {"source", "semantic"}
    ]
    assert len(direct_calls) == 2
    assert deadlines and all(value is not None and value > 0 for value in deadlines)
    assert all(record["status"] == "returned" for record in direct_calls)


def test_dedup_failure_keeps_confirmed_findings_and_marks_stage_incomplete():
    findings = [
        _finding("A041合同价格1000元与登记价格2000元不一致"),
        _finding("A041的合同价1000元、登记价2000元存在差额"),
    ]
    source_text = "A041合同价格1000元，登记价格2000元。"
    source = _reply(
        {
            "facts": [
                {
                    "claim": "A041两处价格记载不同",
                    "status": "supported",
                    "source_ids": ["M-1"],
                    "quotes": [{"material_id": "M-1", "quote": source_text}],
                }
            ],
            "source_limit": "只核对所选材料",
        }
    )
    reason = _reply(
        {
            "verdict": "supported",
            "reason": "原文支持价格差异",
            "preserve_point": "",
            "narrow_issue": "",
            "type_verdict": "supported",
            "corrected_type": None,
            "corrected_statement": "",
        }
    )

    def chat(role, system, user):
        if system == DEDUP_SYSTEM:
            raise RuntimeError("dedup provider unavailable")
        return source if system == SOURCE_SYSTEM else reason

    result = review(
        findings,
        [{"material_id": "M-1", "source_file": "价格记录.txt", "text": source_text}],
        {},
        "crime264",
        chat_fn=chat,
    )
    assert result.findings == findings
    assert result.pending == []
    assert result.stage_status["dedup"] == "incomplete"
    assert result.dedup_decisions[0]["accepted"] is False


def test_dedup_splits_a_mixed_proposal_and_keeps_amount_variants_separate():
    findings = [
        _finding("A041合同价格1000元与登记价格2000元不一致"),
        _finding("A041合同价1000元、登记价2000元存在差额"),
        _finding("A041合同价格1000元与登记价格3000元不一致"),
    ]
    source_text = "A041合同价格1000元，登记价格2000元；另有一笔登记价格3000元。"
    cores = [
        "A041合同价格1000元与登记价格2000元存在差异",
        "A041合同价格1000元与登记价格2000元存在差异",
        "A041合同价格1000元与登记价格3000元存在差异",
    ]
    responses = []
    for core in cores:
        responses.extend(
            [
                _reply(
                    {
                        "facts": [
                            {
                                "claim": core,
                                "status": "supported",
                                "source_ids": ["M-1"],
                                "quotes": [{"material_id": "M-1", "quote": source_text}],
                            }
                        ],
                        "source_limit": "只核对所选材料",
                    }
                ),
                _reply(
                    {
                        "verdict": "supported",
                        "reason": "候选指向材料中的价格差异",
                        "preserve_point": "",
                        "narrow_issue": "",
                        "supported_cores": [core],
                        "type_verdict": "supported",
                        "corrected_type": None,
                        "corrected_statement": "",
                    }
                ),
            ]
        )
    dedup = _reply({"groups": [{"ids": ["q0", "q1", "q2"], "reason": "同一对象的价格差异"}]})
    replies = iter(responses + [dedup])

    result = review(
        findings,
        [{"material_id": "M-1", "source_file": "价格记录.txt", "text": source_text}],
        {},
        "crime264",
        chat_fn=_with_source_witnesses(lambda *_: next(replies)),
    )
    assert result.duplicate_groups[0]["ids"] == ["q0", "q1"]
    assert result.findings == [findings[0], findings[2]]
    assert result.dedup_decisions[0]["valid_subgroups"] == [["q0", "q1"]]


def test_dedup_keeps_quantity_price_and_money_directions_independent():
    from app.agents.scoped_review import _same_issue

    assert not _same_issue("Q22数量记录8台与9台不一致", "Q22价格记载32000元与36000元不一致")
    assert not _same_issue("P01收到1000元", "P01向P02支付1000元")


def test_dedup_reads_quote_witnesses_from_the_review_result_field():
    from app.agents.scoped_review import _same_reviewed_problem

    def reviewed(issue: str, quote_id: str, quote: str) -> dict:
        claim = issue
        return {
            "id": quote_id,
            "finding": Finding(
                type="conflict",
                statement=issue,
                rule_ref="R-crime312-elm4",
                citations=[Citation(material_id="M-1", quoted_text=quote)],
            ),
            "source_check": {
                "facts": [
                    {
                        "claim": claim,
                        "status": "supported",
                        "source_ids": ["M-1"],
                        "quotes": [{"material_id": "M-1", "quote": quote, "quote_ids": [quote_id]}],
                    }
                ]
            },
            "reason_check": {"verdict": "supported", "supported_cores": [claim]},
            "triage": None,
            "witnesses": [{"quote_id": quote_id, "material_id": "M-1", "quoted_text": quote}],
        }

    left = reviewed(
        "Q22扣押八台、入库九台数量差异需要核对",
        "q-left",
        "Q22同批入库登记九台电脑",
    )
    right = reviewed(
        "Q22同批扣押清单八台，入库记录九台，数量不一致",
        "q-right",
        "同批入库登记九台电脑",
    )
    assert _same_reviewed_problem(left, right)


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
                    "supported_cores": ["设备时间慢6分钟，尚未发现自动校时日志"],
                    "verification_requests": ["核对设备时间基准"],
                    "type_verdict": "supported",
                    "corrected_type": None,
                    "corrected_statement": "",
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

    result = review(
        [finding],
        materials,
        {},
        "crime264",
        chat_fn=_with_source_witnesses(lambda *_: next(responses)),
    )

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

    assert result.performed  # A returned but invalid model reply still counts as performed.
    assert result.findings == []
    assert len(result.pending) == 1
    assert result.pending[0]["verdict"] == "unverified"
    assert result.pending[0]["original_finding"] == finding.model_dump(mode="json")
    assert "ValueError" in result.error


@pytest.mark.parametrize("status", ["not_shown", "contradicted"])
def test_conclusion_check_cannot_confirm_a_claim_rejected_by_the_source_check(status):
    finding = _finding("设备时间慢6分钟且全卷没有校时记录")
    source_text = (
        "设备时间慢6分钟；校时日志存在。" if status == "contradicted" else "设备时间慢6分钟"
    )
    replies = iter(
        [
            _reply(
                {
                    "facts": [
                        {"claim": "设备时间慢6分钟", "status": "supported", "source_ids": ["M-1"]},
                        {
                            "claim": "全卷没有校时记录",
                            "status": status,
                            "source_ids": ["M-1"] if status == "contradicted" else [],
                        },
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
                    "supported_cores": ["设备时间慢6分钟"],
                    "type_verdict": "supported",
                    "corrected_type": None,
                    "corrected_statement": "",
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
        [{"material_id": "M-1", "source_file": "记录.txt", "text": source_text}],
        {},
        "crime264",
        chat_fn=_with_source_witnesses(lambda *_: next(replies)),
    )
    assert result.performed and result.calls == 3
    assert result.findings == []
    assert len(result.pending) == 1
    assert result.pending[0]["verdict"] == ("uncertain" if status == "not_shown" else "unsupported")
    assert "材料核对未支持全部原子事实主张" in result.pending[0]["reason"]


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
    assert result.calls == 2
    assert [item["verdict"] for item in result.pending] == ["unverified", "unverified"]
    assert [item["original_finding"] for item in result.pending] == [
        finding.model_dump(mode="json") for finding in findings
    ]
    assert "RuntimeError" in result.error
    assert "402 Payment Required" not in result.error


def test_pipeline_and_api_do_not_publish_unreviewed_finding(monkeypatch):
    import importlib

    from fastapi.testclient import TestClient

    from app import orchestrator
    from app.agents.coverage_review import CoverageReviewResult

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

    def functional_build(*args, **kwargs):
        return (
            [finding],
            [
                {
                    "element_id": "elm2",
                    "review_status": "draft",
                    "requirements": {
                        "desc": "盗窃行为",
                        "law_basis": "",
                        "required_evidence": [],
                        "checks": [],
                    },
                    "fact_ids": [],
                    "candidate_ids": ["c0"],
                    "applicability_draft": {
                        "scope": "whole_element",
                        "status": "uncertain",
                        "branches_complete": False,
                        "branches": [],
                        "basis_fact_ids": [],
                        "reason": "待复核。",
                        "authority": "code_conservative_default",
                    },
                    "linked_material_ids": [],
                    "search_log_ids": list(args[4]),
                    "note": "覆盖草稿待复核。",
                }
            ],
            [],
            {"provider": "test", "model": "builder", "prompt_version": "test-builder"},
        )

    monkeypatch.setattr(orchestrator.functional_builder, "build", functional_build)
    monkeypatch.setattr(orchestrator.reconciler, "run", lambda *args, **kwargs: [])

    def complete_coverage(drafts, *args, **kwargs):
        return CoverageReviewResult(
            coverage=[
                {
                    **drafts[0],
                    "verdict": "partial",
                    "coverage_state": "aggregated",
                    "review_rule_status": "reviewable",
                }
            ],
            reviews=[],
            performed=False,
            state="complete",
        )

    monkeypatch.setattr(orchestrator.coverage_review, "review", complete_coverage)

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
        and item.payload["status"] == "incomplete"
        and any(
            record.get("error_type") == "RuntimeError" and not record.get("error_detail")
            for record in item.payload["call_records"]
        )
        for item in items
        if not isinstance(item, RunOutcome)
    )

    def api_review_iter(*args, **kwargs):
        api_run_id = kwargs["run_id"]
        api_crime_id, api_case_id = args[2], args[3]
        snapshot = dict(outcome.result_snapshot)
        snapshot.update(run_id=api_run_id, case_id=api_case_id, crime_id=api_crime_id)
        snapshot.pop("snapshot_sha256", None)
        snapshot["snapshot_sha256"] = orchestrator._snapshot_digest(snapshot)
        record = outcome.record.model_copy(
            update={
                "run_id": api_run_id,
                "case_id": api_case_id,
                "crime_id": api_crime_id,
                "result_snapshot": snapshot,
            }
        )
        api_outcome = replace(
            outcome,
            run_id=api_run_id,
            case_id=api_case_id,
            crime_id=api_crime_id,
            record=record,
            result_snapshot=snapshot,
        )
        return iter(api_outcome if item is outcome else item for item in items)

    monkeypatch.setattr(api_module, "review_iter", api_review_iter)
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
                    "type_verdict": "supported",
                    "corrected_type": None,
                    "corrected_statement": "",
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
        chat_fn=_with_source_witnesses(lambda *_: next(replies)),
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
    core = "同一样本YS041报告记载96mg/100ml，原始记录记载67mg/100ml，数值不同"
    source = _reply(
        {
            "facts": [
                {
                    "claim": core,
                    "status": "supported",
                    "source_ids": ["M-1", "M-2"],
                }
            ],
            "source_limit": "仅选中材料",
        }
    )
    reason = _reply(
        {
            "verdict": "unsupported",
            "reason": "原结论混有过度推断",
            "preserve_point": "同一样本两项数值不同",
            "narrow_issue": "核对数值差异",
            "supported_cores": [core],
            "type_verdict": "supported",
            "corrected_type": None,
            "corrected_statement": "",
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
        chat_fn=_with_source_witnesses(lambda *_: next(responses)),
    )

    assert result.performed
    assert len(result.pending) == 1
    assert result.duplicate_groups[0]["ids"] == ["q0", "q1"]


def test_explicit_dedup_merges_the_same_grounded_issue_across_rule_refs():
    source_core = "同批扣押和入库登记分别记载八台与九台"
    issue = "同批扣押清单Q22载八台，入库登记写九台，数量差异尚无解释"
    first = Finding(
        type="conflict",
        statement=issue,
        rule_ref="R-crime312-elm4",
        citations=[
            Citation(material_id="M-1", quoted_text="扣押清单载八台"),
            Citation(material_id="M-2", quoted_text="入库登记写九台"),
        ],
    )
    second = Finding(
        type="procedure",
        statement="核查同批电脑的扣押与保管登记",
        rule_ref="R-crime312-elm3",
        citations=[Citation(material_id="M-2", quoted_text="入库登记写九台")],
    )
    materials = [
        {"material_id": "M-1", "source_file": "扣押清单.txt", "text": "Q22扣押八台电脑"},
        {"material_id": "M-2", "source_file": "保管登记.txt", "text": "Q22同批入库登记九台电脑"},
    ]
    source = _reply(
        {
            "facts": [
                {
                    "claim": source_core,
                    "status": "supported",
                    "source_ids": ["M-1", "M-2"],
                }
            ],
            "source_limit": "仅核对列明摘录",
        }
    )
    supported = _reply(
        {
            "verdict": "supported",
            "reason": "两份登记数量差异有据",
            "preserve_point": "",
            "narrow_issue": "",
            "supported_cores": [source_core],
            "type_verdict": "supported",
            "corrected_type": None,
            "corrected_statement": "",
        }
    )
    uncertain = _reply(
        {
            "verdict": "uncertain",
            "reason": "程序描述过宽，但同一登记数量差异有据",
            "preserve_point": issue,
            "narrow_issue": issue,
            "supported_cores": [source_core],
            "type_verdict": "supported",
            "corrected_type": None,
            "corrected_statement": "",
        }
    )
    triage = _reply(
        {
            "keep_pending": True,
            "issue": issue,
            "source_ids": ["M-1", "M-2"],
            "reason": "数量差异待核",
        }
    )
    dedup = _reply({"groups": [{"ids": ["q0", "q1"], "reason": "两项指向同一批八台/九台登记差异"}]})
    replies = iter([source, supported, source, uncertain, triage, dedup])

    result = review(
        [first, second],
        materials,
        {},
        "crime312",
        chat_fn=_with_source_witnesses(lambda *_: next(replies)),
    )

    assert result.performed and not result.error
    assert result.findings == [first]
    assert result.pending == []
    assert result.duplicate_groups[0]["ids"] == ["q0", "q1"]
    assert result.rejected[-1][1] == "duplicate of q0"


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
    first_core = "同一样本YS041报告记载96mg/100ml、原始记录记载67mg/100ml，数值不同"
    second_value = "60" if different_value else "67"
    second_core = f"同一样本YS041报告记载96mg/100ml、原始记录记载{second_value}mg/100ml，数值不同"

    def source_reply(core: str) -> LLMReply:
        return _reply(
            {
                "facts": [{"claim": core, "status": "supported", "source_ids": ["M-1", "M-2"]}],
                "source_limit": "选中原文",
            }
        )

    def reason_reply(core: str, verdict: str) -> LLMReply:
        return _reply(
            {
                "verdict": verdict,
                "reason": "数值差异有据",
                "preserve_point": "",
                "narrow_issue": "",
                "supported_cores": [core],
                "type_verdict": "supported",
                "corrected_type": None,
                "corrected_statement": "",
            }
        )

    responses = [
        source_reply(first_core),
        reason_reply(first_core, "supported"),
        source_reply(second_core),
    ]
    responses.append(reason_reply(second_core, second_verdict))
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
            assert issues[0]["effective_issue"] == first_core
            assert issues[1]["effective_issue"] == second_core
            assert set(issues[0]["checked_source_ids"]) == {"M-1"}
        return next(replies)

    result = review(
        [first, second], materials, {}, "crime133", chat_fn=_with_source_witnesses(chat)
    )
    assert result.performed and not result.error
    assert result.pending == []
    assert result.findings == ([first, second] if different_value else [first])
    if not different_value:
        assert result.rejected[0][1] == "duplicate of q0"
        assert result.duplicate_groups[0]["ids"] == ["q0", "q1"]
    else:
        assert result.duplicate_groups == []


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
                rule_ref="R-X" if index == 0 else "R-Y",
                citations=[Citation(material_id=mid, quoted_text="原文") for mid in ("M1", "M2")],
            ),
            "source_check": {"facts": [{"status": "supported", "source_ids": ["M1", "M2"]}]},
            "reason_check": {"verdict": "supported"},
            "triage": None,
        }
        for index, statement in enumerate(statements)
    ]
    assert _same_reviewed_problem(*items) is not different_topic


@pytest.mark.parametrize(
    "left_issue,right_issue,same_core",
    [
        (
            "P22价格认定明细八台每台4000元、合计32000元，结论页总价36000元，差额4000元",
            "P22价格认定对应N01至N08八台，明细合计32000元而结论总价值36000元",
            True,
        ),
        (
            "YS041样本记载96mg/100ml与67mg/100ml，数值不一致",
            "YS041样本记载96mg/100ml与60mg/100ml，数值不一致",
            False,
        ),
        (
            "A041合同价格1000元与登记价格2000元不一致",
            "A041合同价格1000元与登记价格3000元不一致",
            False,
        ),
        ("Q22清单记载8台，数量待核", "Q22清单记载9台，数量待核", False),
        ("CAM22监控时间为17:55", "CAM22监控时间为18:01", False),
    ],
)
def test_dedup_guard_separates_object_and_numeric_kinds(left_issue, right_issue, same_core):
    from app.agents.scoped_review import _same_reviewed_problem

    def reviewed(issue: str) -> dict:
        return {
            "finding": Finding(
                type="conflict",
                statement=issue,
                rule_ref="R-crime264-elm1",
                citations=[
                    Citation(material_id="M-1", quoted_text="共同记录"),
                    Citation(material_id="M-2", quoted_text="共同记录"),
                ],
            ),
            "source_check": {"facts": [{"status": "supported", "source_ids": ["M-1", "M-2"]}]},
            "reason_check": {"verdict": "supported"},
            "triage": None,
        }

    # review() calls this guard only after the Auditor explicitly groups a pair with a reason.
    assert _same_reviewed_problem(reviewed(left_issue), reviewed(right_issue)) is same_core


@pytest.mark.parametrize(
    "left_issue,right_issue",
    [
        ("YS041样本记载96mg/100ml，浓度待核", "YS041样本值待核"),
        ("YS041样本值待核", "YS041样本记载96mg/100ml，浓度待核"),
    ],
)
def test_dedup_guard_handles_one_sided_concentration_anchors(left_issue, right_issue):
    from app.agents.scoped_review import _same_issue

    assert _same_issue(left_issue, right_issue)


def test_dedup_guard_separates_conflicting_concentration_anchors():
    from app.agents.scoped_review import _same_issue

    assert not _same_issue(
        "YS041样本记载96mg/100ml，浓度不一致",
        "YS041样本记载67mg/100ml，浓度不一致",
    )


def test_dedup_prompt_preserves_same_fact_core_across_legal_uses():
    from app.agents.scoped_review import DEDUP_SYSTEM

    assert "同一具体待调取材料/勾稽环节" in DEDUP_SYSTEM
    assert "即使关联不同要件或法律评价" in DEDUP_SYSTEM
    assert "不同收付方向、期间/对象" in DEDUP_SYSTEM
    assert "彼此独立的证明环节仍须分开" in DEDUP_SYSTEM
    assert "supported_cores" in DEDUP_SYSTEM
    assert "verification_requests" in DEDUP_SYSTEM
    assert "不能凭not_shown推定缺陷" in DEDUP_SYSTEM


def test_case02_recorded_scoped_run_replays_core_link_and_keeps_follow_up_offline():
    from app.agents import scoped_review

    result_dir = (
        Path(__file__).parent / "evals" / "results" / "benchmark" / "remediationcase0220261003a"
    )
    starts = [
        json.loads(line)
        for line in (result_dir / "case02.call-starts.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ]
    calls = {
        row["id"]: row
        for row in map(
            json.loads,
            (result_dir / "case02.calls.jsonl").read_text(encoding="utf-8").splitlines(),
        )
    }

    stages = {}
    candidate_inputs = {}
    rule_inputs = {}
    dedup_reply = None
    for start in starts:
        payload = json.loads(start["user"])
        system = start["system"]
        candidate = payload.get("candidate", {})
        candidate_id = candidate.get("id")
        if candidate_id and candidate_id.startswith("q"):
            if system.startswith("你只负责核对卷内事实"):
                stage = "source"
                candidate_inputs.setdefault(candidate_id, candidate)
                if candidate_id == "q7":
                    excerpts = payload["selected_excerpts"]
            elif system.startswith("你只负责审查这一条候选结论"):
                stage = "reason"
                rule_inputs[candidate_id] = payload["rule"]
                candidate_inputs[candidate_id]["remediation"] = candidate.get("remediation", "")
            elif system.startswith("你只判断上一层收窄建议"):
                stage = "triage"
            else:
                continue
            reply = calls[start["id"]]["reply"]
            stages.setdefault((stage, candidate_id), []).append(
                LLMReply(
                    content=reply["content"],
                    provider=reply["provider"],
                    model=reply["model"],
                    mock=reply["mock"],
                )
            )
        elif "issues" in payload:
            reply = calls[start["id"]]["reply"]
            dedup_reply = LLMReply(
                content=reply["content"],
                provider=reply["provider"],
                model=reply["model"],
                mock=reply["mock"],
            )

    assert dedup_reply is not None
    materials = [
        {
            "material_id": excerpt["material_id"],
            "source_file": excerpt["source_file"],
            "text": excerpt["text"],
        }
        for excerpt in excerpts
    ]
    rules = {"crime312": {"law_ref": "刑法第312条", "elements": []}}
    findings = []
    for candidate_id in sorted(candidate_inputs, key=lambda value: int(value[1:])):
        candidate = candidate_inputs[candidate_id]
        rule = rule_inputs[candidate_id]["element"]
        rules["crime312"]["elements"].append(rule)
        findings.append(
            Finding(
                type=candidate["type"],
                statement=candidate["statement"],
                rule_ref=f"R-crime312-{rule['element_id']}",
                remediation=candidate.get("remediation", ""),
            )
        )

    def replay_chat(_role, system, user, **_kwargs):
        payload = json.loads(user)
        if system == scoped_review.SOURCE_SYSTEM:
            stage, candidate_id = "source", payload["candidate"]["id"]
        elif system == scoped_review.REASON_SYSTEM:
            stage, candidate_id = "reason", payload["candidate"]["id"]
        elif system == scoped_review.TRIAGE_SYSTEM:
            stage, candidate_id = "triage", payload["candidate"]["id"]
        elif system == scoped_review.DEDUP_SYSTEM:
            return dedup_reply
        else:
            raise AssertionError("offline replay attempted an unrecorded model call")
        return stages[(stage, candidate_id)].pop(0)

    expected_call_count = sum(len(replies) for replies in stages.values()) + 1
    result = review(findings, materials, rules, "crime312", chat_fn=replay_chat)

    assert result.performed and not result.error
    assert result.calls == expected_call_count
    assert len(result.findings) == 2
    assert result.pending == []
    assert result.candidate_status["q7"]["status"] == "duplicate"
    assert result.candidate_status["q7"]["duplicate_of"] == "q1"
    quantity_group = next(group for group in result.duplicate_groups if "q1" in group["ids"])
    assert quantity_group["ids"] == ["q1", "q2", "q4", "q6", "q7"]
    assert next(group for group in result.duplicate_groups if "q0" in group["ids"])["ids"] == [
        "q0",
        "q3",
        "q5",
    ]
    q7_link = next(
        member
        for link in result.issue_links
        if link["winner_id"] == "q1"
        for member in link["members"]
        if member["candidate_id"] == "q7"
    )
    assert q7_link["original_finding"]["statement"] == candidate_inputs["q7"]["statement"]
    assert q7_link["triage_issue"]
    assert q7_link["verification_requests"]
    assert q7_link["not_shown_claims"]


def test_not_shown_only_request_cannot_create_an_independent_pending_core():
    finding = _finding("核查返还时以何份登记为准、入库与出库是否闭环")
    replies = iter(
        [
            _reply(
                {
                    "facts": [
                        {
                            "claim": "返还登记以何份材料为准尚未显示",
                            "status": "not_shown",
                            "source_ids": [],
                            "quotes": [],
                        }
                    ],
                    "source_limit": "摘录未显示，不能确认缺项或必要性",
                }
            ),
            _reply(
                {
                    "verdict": "uncertain",
                    "reason": "必要性未审核，且没有来源支持独立异常核心",
                    "preserve_point": "",
                    "narrow_issue": "核查返还登记依据",
                    "type_verdict": "uncertain",
                    "corrected_type": None,
                    "corrected_statement": "",
                }
            ),
            _reply(
                {
                    "keep_pending": True,
                    "issue": "核查返还登记依据及出入库闭环",
                    "source_ids": [],
                    "reason": "仅凭未展示内容提出核验请求",
                }
            ),
        ]
    )

    result = review(
        [finding],
        [{"material_id": "M-1", "source_file": "处置说明.txt", "text": "八台电脑已返还并有签收。"}],
        {},
        "crime264",
        chat_fn=_with_source_witnesses(lambda *_: next(replies)),
    )

    assert result.pending == []
    assert result.candidate_status["q0"]["status"] == "rejected"
    assert result.candidate_status["q0"]["pending_block_reason"] == "no_source_supported_issue_core"


@pytest.mark.parametrize(
    "left_issue,right_issue,expected",
    [
        ("Q22数量记载八台与九台相矛盾", "Q22扣押八台、入库九台数量不一致", True),
        ("Q22数量记载八台与九台相矛盾", "Q22数量记载八台与十台相矛盾", False),
        ("Q22清单记载八台与九台不一致", "Q23清单记载八台与九台不一致", False),
        ("P22明细合计32000元，结论为36000元", "P22明细合计32000元，结论为37000元", False),
        ("A账户收到1000元", "A账户向B账户支付1000元", False),
        ("Q22扣押数量八台与入库九台不一致", "Q22八台电脑已返还并由丁某签收", False),
        ("Q22扣押八台、入库九台数量不一致", "Q22返还八台、实际出库九台数量不一致", False),
    ],
)
def test_supported_core_link_requires_same_fact_and_preserves_independent_evidence(
    left_issue, right_issue, expected
):
    from app.agents.scoped_review import _same_supported_core

    def item(issue: str) -> dict:
        return {
            "source_check": {
                "facts": [
                    {
                        "claim": issue,
                        "status": "supported",
                        "source_ids": ["M-1"],
                        "quotes": [
                            {
                                "material_id": "M-1",
                                "quote": "同一段广义记录同时列有相关材料信息",
                                "quote_ids": ["shared-quote"],
                            }
                        ],
                    }
                ]
            },
            "reason_check": {"supported_cores": [issue], "verdict": "uncertain"},
        }

    assert _same_supported_core(item(left_issue), item(right_issue)) is expected


def test_supported_core_must_bind_to_an_exact_source_claim_not_a_nearby_issue():
    from app.agents.scoped_review import _same_supported_core, _source_supported_cores

    signature = "M-1讯问笔录缺少嫌疑人签名"
    recording = "M-1讯问同步录音录像缺失"

    def item(source_claim: str, proposed_core: str) -> dict:
        return {
            "source_check": {
                "facts": [
                    {
                        "claim": source_claim,
                        "status": "supported",
                        "source_ids": ["M-1"],
                        "quotes": [
                            {
                                "material_id": "M-1",
                                "quote": "同一段宽泛讯问记录",
                                "quote_ids": ["shared-quote"],
                            }
                        ],
                    }
                ]
            },
            "reason_check": {"supported_cores": [proposed_core], "verdict": "uncertain"},
        }

    unrelated_recording = item(recording, signature)
    signature_finding = item(signature, signature)
    recording_finding = item(recording, recording)
    assert _source_supported_cores(unrelated_recording) == []
    assert not _same_supported_core(signature_finding, recording_finding)


def test_automatic_core_link_needs_one_shared_object_and_two_shared_values():
    from app.agents.scoped_review import _same_source_core

    witnesses = [
        {"quote_id": "M1-Q", "material_id": "M-1", "quoted_text": "checked source one"},
        {"quote_id": "M2-Q", "material_id": "M-2", "quoted_text": "checked source two"},
    ]

    def core(issue, identity="q22"):
        return {
            "issue": issue,
            "source_ids": ["M-1", "M-2"],
            "witnesses": witnesses,
            "identity_object_anchors": [identity],
        }

    candidate = core(
        "\u6e05\u5355Q22\u8f7dN01\u81f3N08\u516b\u53f0\uff0c"
        "\u5165\u5e93\u767b\u8bb0\u4e5d\u53f0\uff0c\u9644\u9875N01\u81f3N08\u516b\u9879"
    )
    confirmed = core(
        "\u540c\u6279\u6e05\u5355Q22\u8f7d\u660e\u516b\u53f0\uff0c"
        "\u5165\u5e93\u767b\u8bb0\u6536\u5230\u4e5d\u53f0"
    )
    assert _same_source_core(candidate, confirmed, require_two_sided_numeric=True)

    unrelated = core(
        "\u6e05\u5355A41\u8f7d\u516b\u53f0\uff0c\u5165\u5e93\u767b\u8bb0\u4e5d\u53f0",
        "a41",
    )
    assert not _same_source_core(candidate, unrelated, require_two_sided_numeric=True)

    independent_unit_pair = core(
        "\u540c\u6279\u6e05\u5355Q22\u8f7d\u516b\u53f0\uff0c"
        "\u5165\u5e93\u767b\u8bb0\u4e5d\u53f0；"
        "\u53e6\u4e00\u7edf\u8ba1\u53e3\u5f84\u8bb0\u8f7d\u516b\u9879"
        "\u548c\u4e5d\u9879"
    )
    assert not _same_source_core(independent_unit_pair, confirmed, require_two_sided_numeric=True)

    independent_value = core(
        "\u540c\u6279\u6e05\u5355Q22\u8f7d\u516b\u53f0\uff0c"
        "\u5165\u5e93\u767b\u8bb0\u4e5d\u53f0\u548c\u53e6\u670910\u53f0"
    )
    assert not _same_source_core(independent_value, confirmed, require_two_sided_numeric=True)


def test_legacy_scalar_core_fallback_requires_explicit_same_period_conflict():
    from app.agents.scoped_review import _period_anchors, _source_supported_cores

    assert _period_anchors("Q22 Q123 YS2024 BOX22") == set()
    assert _period_anchors("2024\u5e74\u5ea6Q1") == {"year:2024", "quarter:1"}

    first = "\u540c\u4e00\u6837\u672cYS041\u62a5\u544a96mg/100ml"
    second = "\u540c\u4e00\u6837\u672cYS041\u539f\u59cb\u8bb0\u5f5567mg/100ml"

    def item(statement, claims, *, supported_cores_missing=True):
        facts = [
            {
                "claim": claim,
                "status": "supported",
                "source_ids": [f"M-{index}"],
                "quotes": [
                    {
                        "material_id": f"M-{index}",
                        "quote": claim,
                        "quote_ids": [f"quote-{index}"],
                    }
                ],
            }
            for index, claim in enumerate(claims, start=1)
        ]
        reason = {"verdict": "uncertain"}
        if not supported_cores_missing:
            reason["supported_cores"] = []
        return {
            "original_finding": Finding(
                type="conflict", statement=statement, rule_ref="R-crime264-elm1"
            ),
            "source_check": {"facts": facts},
            "reason_check": reason,
        }

    candidate = "\u540c\u4e00\u6837\u672cYS041\u62a5\u544a96mg/100ml\u3001\u539f\u59cb\u8bb0\u5f5567mg/100ml\uff0c\u6570\u503c\u5b58\u5728\u5dee\u5f02"
    legacy_item = item(candidate, [first, second])
    assert len(_source_supported_cores(legacy_item)) == 1
    assert (
        _source_supported_cores(item(candidate, [first, second], supported_cores_missing=False))
        == []
    )
    explicit_null = item(candidate, [first, second])
    explicit_null["reason_check"]["supported_cores"] = None
    assert _source_supported_cores(explicit_null) == []

    cross_period = (
        "YS041\u57282024\u5e74\u5ea6\u68c0\u6d4b96mg/100ml\uff0c"
        "2025\u5e74\u5ea6\u590d\u68c067mg/100ml\uff0c\u6570\u503c\u5b58\u5728\u5dee\u5f02"
    )
    cross_period_claims = [
        "YS041\u57282024\u5e74\u5ea6\u68c0\u6d4b96mg/100ml",
        "YS041\u57282025\u5e74\u5ea6\u590d\u68c067mg/100ml",
    ]
    assert _source_supported_cores(item(cross_period, cross_period_claims)) == []

    coexisting = (
        "\u540c\u4e00\u6837\u672cYS041\u62a5\u544a\u4e0e\u8bb0\u5f55\u5747\u8bb0\u8f7d"
        "96mg/100ml\u548c67mg/100ml\uff0c\u6570\u503c\u5b58\u5728\u5dee\u5f02"
    )
    both_values_first = (
        "\u540c\u4e00\u6837\u672cYS041\u62a5\u544a\u540c\u65f6\u8bb0\u8f7d"
        "96mg/100ml\u548c67mg/100ml"
    )
    both_values_second = (
        "\u540c\u4e00\u6837\u672cYS041\u539f\u59cb\u8bb0\u5f55\u540c\u65f6\u8bb0\u8f7d"
        "96mg/100ml\u548c67mg/100ml"
    )
    assert _source_supported_cores(item(coexisting, [both_values_first, both_values_second])) == []


def test_legacy_reply_keeps_grounded_unresolved_gaps_and_partial_procedure_clues():
    from app.agents.scoped_review import _source_supported_cores

    cases = [
        (
            "资金流水尚未调取",
            "资金流水尚未调取，尚需核实回款范围",
            {
                "facts": [
                    {
                        "claim": "资金流水尚未调取",
                        "status": "supported",
                        "source_ids": ["M-1"],
                        "quotes": [
                            {
                                "material_id": "M-1",
                                "quote": "尚未调取资金流水",
                                "quote_ids": ["quote-1"],
                            }
                        ],
                    }
                ]
            },
        ),
        (
            "设备校时日志尚未发现",
            "设备时间慢6分钟，校时日志尚未发现",
            {
                "facts": [
                    {
                        "claim": "设备校时日志尚未发现",
                        "status": "supported",
                        "source_ids": ["M-1"],
                        "quotes": [
                            {
                                "material_id": "M-1",
                                "quote": "尚未发现设备校时日志",
                                "quote_ids": ["quote-2"],
                            }
                        ],
                    }
                ]
            },
        ),
    ]
    for claim, statement, source_check in cases:
        item = {
            "original_finding": _finding(statement),
            "source_check": source_check,
            "reason_check": {
                "verdict": "uncertain",
                "preserve_point": claim,
                "narrow_issue": claim,
            },
            "triage": {"issue": claim},
        }
        assert [core["issue"] for core in _source_supported_cores(item)] == [claim]


@pytest.mark.parametrize("model_group", [False, True])
def test_composite_pending_core_is_not_swallowed_by_one_shared_core(model_group):
    quantity = "Q22扣押八台与入库九台数量不一致"
    signature = "讯问笔录缺少嫌疑人签名"
    source_text = f"{quantity}；{signature}。"
    confirmed = Finding(
        type="conflict",
        statement=quantity,
        rule_ref="R-crime264-elm1",
        citations=[Citation(material_id="M-1", quoted_text=quantity)],
    )
    composite = Finding(
        type="procedure",
        statement=f"{quantity}；{signature}，并核查同步录音录像是否存在",
        rule_ref="R-crime264-elm1",
        citations=[Citation(material_id="M-1", quoted_text=signature)],
    )
    source_confirmed = _reply(
        {
            "facts": [{"claim": quantity, "status": "supported", "source_ids": ["M-1"]}],
            "source_limit": "仅核对所选材料",
        }
    )
    reason_confirmed = _reply(
        {
            "verdict": "supported",
            "reason": "数量记载有据",
            "preserve_point": "",
            "narrow_issue": "",
            "supported_cores": [quantity],
            "type_verdict": "supported",
            "corrected_type": None,
            "corrected_statement": "",
        }
    )
    source_composite = _reply(
        {
            "facts": [
                {"claim": quantity, "status": "supported", "source_ids": ["M-1"]},
                {"claim": signature, "status": "supported", "source_ids": ["M-1"]},
                {
                    "claim": "同步录音录像是否存在尚未显示",
                    "status": "not_shown",
                    "source_ids": [],
                },
            ],
            "source_limit": "仅核对所选材料",
        }
    )
    reason_composite = _reply(
        {
            "verdict": "uncertain",
            "reason": "数量和签名问题有据，录音录像请求仍未核实",
            "preserve_point": f"{quantity}；{signature}",
            "narrow_issue": "核对同步录音录像是否存在",
            "supported_cores": [quantity, signature],
            "verification_requests": ["核对同步录音录像是否存在"],
            "type_verdict": "supported",
            "corrected_type": None,
            "corrected_statement": "",
        }
    )
    triage = _reply(
        {
            "keep_pending": True,
            "issue": f"{quantity}；{signature}；核对同步录音录像是否存在",
            "source_ids": ["M-1"],
            "reason": "两项来源支持的问题需分别核查",
        }
    )
    dedup = (
        _reply({"groups": [{"ids": ["q0", "q1"], "reason": "共享数量与签名问题"}]})
        if model_group
        else _reply({"groups": []})
    )
    replies = iter(
        [source_confirmed, reason_confirmed, source_composite, reason_composite, triage, dedup]
    )
    result = review(
        [confirmed, composite],
        [{"material_id": "M-1", "source_file": "讯问与物证记录.txt", "text": source_text}],
        {},
        "crime264",
        chat_fn=_with_source_witnesses(lambda *_: next(replies)),
    )

    assert result.findings == [confirmed]
    assert len(result.pending) == 1
    assert result.candidate_status["q1"]["status"] == "pending"
    assert result.duplicate_groups == []
    pending = result.pending[0]
    assert pending["narrow_issue"] == f"{quantity}；{signature}"
    assert "同步录音录像是否存在" not in pending["narrow_issue"]
    assert pending["triage_issue"] != pending["narrow_issue"]
    assert pending["verification_requests"] == ["核对同步录音录像是否存在"]


def test_optional_rule_paths_require_supported_triggers_and_keep_real_gaps():
    from app.agents.scoped_review import REASON_SYSTEM, TRIAGE_SYSTEM

    assert "候选只是审核对象" in REASON_SYSTEM
    assert "候选只是审核对象" in TRIAGE_SYSTEM
    assert "触发事实是否有材料支持" in REASON_SYSTEM
    assert "前提未获支持且路径未被主张或采用" in REASON_SYSTEM
    assert "不要求同时证明互斥的替代条件" in REASON_SYSTEM
    assert "仍须核对并保留其具体条件中真实、相关的材料缺口" in REASON_SYSTEM
    assert "触发前提是否有材料支持" in TRIAGE_SYSTEM
    assert "前提未支持且路径未主张或采用" in TRIAGE_SYSTEM
    assert "不要求一并证明互斥的替代条件" in TRIAGE_SYSTEM
    assert "仍可保留具体且相关的条件缺口" in TRIAGE_SYSTEM


def test_supported_missing_material_can_be_corrected_from_procedure_to_grounded_gap():
    finding = Finding(
        type="procedure",
        statement="资金流水尚未调取，程序违法",
        rule_ref="R-crime264-elm1",
        citations=[
            Citation(
                state="verified",
                material_id="M-1",
                quoted_text="尚未调取资金流水",
                locator={"path": "exact", "page": 1, "span": [0, 1], "score": 1.0},
            )
        ],
        search_log_ids=["L-live-1"],
    )
    replies = iter(
        [
            _reply(
                {
                    "facts": [
                        {
                            "claim": "资金流水尚未调取",
                            "status": "supported",
                            "source_ids": ["M-1"],
                        }
                    ],
                    "source_limit": "所选摘录明确记载尚未调取",
                }
            ),
            _reply(
                {
                    "verdict": "supported",
                    "reason": "更正为材料缺口后，事实与要件相关",
                    "preserve_point": "资金流水尚未调取",
                    "narrow_issue": "",
                    "type_verdict": "incorrect",
                    "corrected_type": "gap",
                    "corrected_statement": "在已检索范围内未发现资金流水及账户关联材料",
                }
            ),
            _reply(
                {
                    "facts": [
                        {
                            "claim": "资金流水及账户关联材料未见",
                            "status": "supported",
                            "source_ids": ["M-1"],
                        }
                    ],
                    "source_limit": "仅核对更正后的缺口表述",
                }
            ),
        ]
    )

    result = review(
        [finding],
        [{"material_id": "M-1", "source_file": "侦查说明.txt", "text": "尚未调取资金流水"}],
        {"crime264": {"elements": [{"element_id": "elm1"}]}},
        "crime264",
        chat_fn=_with_source_witnesses(lambda *_: next(replies)),
    )

    assert result.performed and result.calls == 3
    assert result.pending == []
    assert len(result.findings) == 1
    corrected = result.findings[0]
    assert corrected.type == "gap"
    assert corrected.rule_ref == finding.rule_ref
    assert corrected.search_log_ids == finding.search_log_ids
    assert corrected.citations == []
    assert corrected.grounded
    assert corrected.dimension == "relevance"


def test_gap_type_correction_without_locator_log_is_only_a_follow_up_request():
    finding = Finding(
        type="procedure",
        statement="资金流水尚未调取，程序违法",
        rule_ref="R-crime264-elm1",
        citations=[Citation(material_id="M-1", quoted_text="尚未调取资金流水")],
        search_log_ids=["L:elm1"],
    )
    replies = iter(
        [
            _reply(
                {
                    "facts": [
                        {
                            "claim": "资金流水尚未调取",
                            "status": "supported",
                            "source_ids": ["M-1"],
                        }
                    ],
                    "source_limit": "仅核对所选摘录",
                }
            ),
            _reply(
                {
                    "verdict": "supported",
                    "reason": "建议改为要件材料缺口",
                    "preserve_point": "资金流水尚未调取",
                    "narrow_issue": "",
                    "type_verdict": "incorrect",
                    "corrected_type": "gap",
                    "corrected_statement": "在已检索范围内未发现资金流水及账户关联材料",
                }
            ),
            _reply(
                {
                    "keep_pending": True,
                    "issue": "核验资金流水缺口是否有对应检索记录",
                    "source_ids": ["M-1"],
                    "reason": "候选缺少真实检索日志引用，不能发布为gap",
                }
            ),
        ]
    )

    result = review(
        [finding],
        [{"material_id": "M-1", "source_file": "侦查说明.txt", "text": "尚未调取资金流水"}],
        {"crime264": {"elements": [{"element_id": "elm1"}]}},
        "crime264",
        chat_fn=_with_source_witnesses(lambda *_: next(replies)),
    )

    assert result.performed and result.calls == 3
    assert result.findings == []
    assert len(result.pending) == 1
    pending = result.pending[0]
    assert pending["narrow_issue"] == "资金流水尚未调取"
    assert pending["triage_issue"] == "核验资金流水缺口是否有对应检索记录"
    assert pending["supported_cores"] == [pending["narrow_issue"]]
    assert result.candidate_status["q0"]["status"] == "pending"


def test_uncorroborated_facts_in_corrected_statement_are_not_published():
    finding = Finding(
        type="procedure",
        statement="资金流水尚未调取，程序违法",
        rule_ref="R-crime264-elm1",
        citations=[Citation(material_id="M-1", quoted_text="尚未调取资金流水")],
        search_log_ids=["L-live-2"],
    )
    replies = iter(
        [
            _reply(
                {
                    "facts": [
                        {
                            "claim": "资金流水尚未调取",
                            "status": "supported",
                            "source_ids": ["M-1"],
                        }
                    ],
                    "source_limit": "原候选的事实受支持",
                }
            ),
            _reply(
                {
                    "verdict": "supported",
                    "reason": "建议改为资金流水缺口",
                    "preserve_point": "资金流水尚未调取",
                    "narrow_issue": "",
                    "type_verdict": "incorrect",
                    "corrected_type": "gap",
                    "corrected_statement": (
                        "在已检索范围内未发现资金流水，且参与人已收到全部平台回款"
                    ),
                }
            ),
            _reply(
                {
                    "facts": [
                        {
                            "claim": "资金流水尚未调取",
                            "status": "supported",
                            "source_ids": ["M-1"],
                        },
                        {
                            "claim": "参与人已收到全部平台回款",
                            "status": "not_shown",
                            "source_ids": [],
                        },
                    ],
                    "source_limit": "更正陈述中的回款主张未见于所选材料",
                }
            ),
            _reply(
                {
                    "keep_pending": True,
                    "issue": "核验资金流水缺口；平台回款范围仍未见材料支持",
                    "source_ids": ["M-1"],
                    "reason": "更正statement含有未获材料支持的回款主张",
                }
            ),
        ]
    )

    result = review(
        [finding],
        [{"material_id": "M-1", "source_file": "侦查说明.txt", "text": "尚未调取资金流水"}],
        {"crime264": {"elements": [{"element_id": "elm1"}]}},
        "crime264",
        chat_fn=_with_source_witnesses(lambda *_: next(replies)),
    )

    assert result.performed and result.calls == 4
    assert result.findings == []
    assert len(result.pending) == 1
    pending = result.pending[0]
    assert pending["narrow_issue"] == "资金流水尚未调取"
    assert pending["triage_issue"] == "核验资金流水缺口；平台回款范围仍未见材料支持"
    assert pending["supported_cores"] == [pending["narrow_issue"]]
    assert pending["not_shown_claims"] == ["参与人已收到全部平台回款"]
    assert result.candidate_status["q0"]["status"] == "pending"


def test_no_freeze_does_not_create_a_freeze_procedure_defect():
    finding = Finding(
        type="procedure",
        statement="没有冻结，缺少冻结审批手续",
        rule_ref="R-crime264-elm1",
        citations=[Citation(material_id="M-1", quoted_text="未采取冻结措施")],
    )
    replies = iter(
        [
            _reply(
                {
                    "facts": [
                        {
                            "claim": "未采取冻结措施",
                            "status": "supported",
                            "source_ids": ["M-1"],
                        }
                    ],
                    "source_limit": "材料明确记载未实施冻结",
                }
            ),
            _reply(
                {
                    "verdict": "unsupported",
                    "reason": "没有实施冻结行为，因而没有该次冻结手续缺失",
                    "preserve_point": "",
                    "narrow_issue": "",
                    "type_verdict": "incorrect",
                    "corrected_type": None,
                    "corrected_statement": "",
                }
            ),
            _reply(
                {
                    "keep_pending": False,
                    "issue": "",
                    "source_ids": [],
                    "reason": "没有已实施行为或具体手续异常",
                }
            ),
        ]
    )

    result = review(
        [finding],
        [{"material_id": "M-1", "source_file": "措施说明.txt", "text": "未采取冻结措施"}],
        {},
        "crime264",
        chat_fn=_with_source_witnesses(lambda *_: next(replies)),
    )

    assert result.performed
    assert result.findings == []
    assert result.pending == []
    assert len(result.rejected) == 1


def test_synthetic_label_does_not_erase_an_internal_material_conflict():
    finding = Finding(
        type="conflict",
        statement="同一模拟设备的扣押清单和入库记录编号不同",
        rule_ref="R-crime264-elm1",
        citations=[Citation(material_id="M-1", quoted_text="设备编号A-17")],
    )
    replies = iter(
        [
            _reply(
                {
                    "facts": [
                        {
                            "claim": "两份材料对同一设备记载不同编号",
                            "status": "supported",
                            "source_ids": ["M-1", "M-2"],
                        }
                    ],
                    "source_limit": "均为模拟材料，仅支持内部核对",
                }
            ),
            _reply(
                {
                    "verdict": "supported",
                    "reason": "材料内部的编号差异有据，不外推真实案件违法",
                    "preserve_point": "",
                    "narrow_issue": "",
                    "type_verdict": "supported",
                    "corrected_type": None,
                    "corrected_statement": "",
                }
            ),
        ]
    )

    result = review(
        [finding],
        [
            {
                "material_id": "M-1",
                "source_file": "模拟材料A.txt",
                "text": "材料重建，仅供模拟；扣押清单编号A-17",
            },
            {
                "material_id": "M-2",
                "source_file": "模拟材料B.txt",
                "text": "材料重建，仅供模拟；入库记录编号A-71",
            },
        ],
        {},
        "crime264",
        chat_fn=_with_source_witnesses(lambda *_: next(replies)),
    )

    assert result.performed
    assert result.findings == [finding]
    assert result.pending == []
