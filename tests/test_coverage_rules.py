"""Regression coverage for source-reviewed obligations and advisory-only paths."""

import copy
import json
from dataclasses import dataclass

from app.agents.coverage_review import review
from app.review_context import checked_coverage_choice
from app.rules.coverage import compile_coverage_rule


@dataclass
class Reply:
    content: str
    mock: bool = False
    provider: str = "test-auditor"
    model: str = "test-model"


def _element(*, alternatives: bool = False) -> dict:
    rule_quote = "核心路径；核心必要事实；从宽参考条件；选择路径甲；选择路径乙"
    branch = {
        "id": "core",
        "trigger": {
            "id": "trigger-core",
            "statement": "核心路径适用于本案",
            "source_quote": "核心路径",
        },
        "requirements": [
            {
                "id": "required-fact",
                "kind": "fact",
                "statement": "核心必要事实",
                "source_quote": "核心必要事实",
            }
        ],
        "alternatives": [],
    }
    if alternatives:
        branch["requirements"] = []
        branch["alternatives"] = [
            {
                "id": "any-path",
                "mode": "any",
                "options": [
                    {
                        "id": "option-a",
                        "statement": "选择路径甲",
                        "source_quote": "选择路径甲",
                        "requirements": [
                            {
                                "id": "option-a-fact",
                                "kind": "fact",
                                "statement": "甲事实",
                                "source_quote": "选择路径甲",
                            }
                        ],
                    },
                    {
                        "id": "option-b",
                        "statement": "选择路径乙",
                        "source_quote": "选择路径乙",
                        "requirements": [
                            {
                                "id": "option-b-fact",
                                "kind": "fact",
                                "statement": "乙事实",
                                "source_quote": "选择路径乙",
                            }
                        ],
                    },
                ],
            }
        ]
    return {
        "element_id": "e1",
        "desc": rule_quote,
        "law_basis": "测试法源",
        "required_evidence": [{"type": "旧目录提示", "desc": "只作检索线索"}],
        "checks": ["旧版检查项只作线索"],
        "coverage_review": {
            "schema_version": "coverage_rule.v1",
            "law_version": "测试版本-1",
            "source_refs": ["测试法源第1条"],
            "branches_exhaustive": True,
            "review": {
                "status": "human_approved",
                "reviewer": "测试审核人",
                "reviewed_at": "2026-10-01",
            },
            "common_requirements": [],
            "branches": [branch],
            "advisory_branches": [
                {
                    "id": "leniency-reference",
                    "advisory_kind": "leniency",
                    "trigger": {
                        "id": "trigger-leniency",
                        "statement": "从宽参考条件是否触发",
                        "source_quote": "从宽参考条件",
                    },
                    "requirements": [],
                    "alternatives": [],
                }
            ],
        },
    }


def _registry() -> dict:
    citation = {
        "quote_id": "Q1",
        "material_id": "M1",
        "quoted_text": "原文确认核心事实。",
        "source_match_status": "verbatim",
    }
    return {
        "schema_version": "builder.fact_registry.v1",
        "quotes": [citation],
        "facts": [
            {
                "fact_id": "F1",
                "claim": "核心事实已确认",
                "citations": [citation],
            }
        ],
    }


def _response(
    *,
    trigger_status: str = "triggered",
    requirement_status: str = "supported",
    alternatives: bool = False,
) -> dict:
    core_state = {
        "branch_id": "core",
        "trigger_status": trigger_status,
        "fact_ids": ["F1"] if trigger_status != "unknown" else [],
        "quote_ids": ["Q1"] if trigger_status != "unknown" else [],
    }
    requirement_states = (
        [
            {
                "requirement_id": "option-a-fact",
                "status": "supported",
                "fact_ids": ["F1"],
                "quote_ids": ["Q1"],
            },
            {
                "requirement_id": "option-b-fact",
                "status": "missing",
                "fact_ids": ["F1"],
                "quote_ids": ["Q1"],
            },
        ]
        if alternatives
        else [
            {
                "requirement_id": "required-fact",
                "status": requirement_status,
                "fact_ids": ["F1"] if requirement_status != "unknown" else [],
                "quote_ids": ["Q1"] if requirement_status != "unknown" else [],
            }
        ]
    )
    return {
        "element_id": "e1",
        "fact_links": [],
        "branch_states": [core_state],
        "requirement_states": requirement_states,
    }


def _review(
    response: dict,
    *,
    alternatives: bool = False,
    final_findings: list | None = None,
) -> tuple:
    element = _element(alternatives=alternatives)
    rules = {"crime-test": {"elements": [element]}}
    materials = [{"material_id": "M1", "text": "原文确认核心事实。"}]
    coverage = [{"element_id": "e1", "verdict": "partial", "note": "草稿", "fact_ids": ["F1"]}]
    calls = []

    def fake_chat(_role, _system, user, **_kwargs):
        calls.append(user)
        return Reply(json.dumps(response, ensure_ascii=False))

    result = review(
        coverage,
        materials,
        rules,
        "crime-test",
        final_findings or [],
        [],
        chat_fn=fake_chat,
        fact_registry=_registry(),
    )
    return result, element, calls


def test_legacy_evidence_and_checks_remain_unreviewed_hints():
    compiled = compile_coverage_rule(
        "crime-test",
        {
            "element_id": "e1",
            "required_evidence": [{"type": "身份材料", "desc": "核验身份"}],
            "checks": ["确认主体"],
        },
    )

    assert compiled["status"] == "legacy_unreviewed"
    assert compiled["branches"] == []
    assert compiled["advisory_branches"] == []
    assert all(item["necessity_status"] == "unreviewed" for item in compiled["evidence_catalog"])


def test_unknown_advisory_branch_does_not_lower_core_coverage():
    result, element, calls = _review(_response())
    advice = result.reviews[0].applicability_advice
    aggregation = result.aggregation["e1"]

    assert result.reviews[0].status == "success"
    assert result.coverage[0]["verdict"] == "covered"
    assert aggregation["verdict"] == "covered"
    assert advice["status"] == "applicable"
    assert advice["advisory_branches"][0]["status"] == "reference_not_assessed"
    assert advice["advisory_branches"][0]["trigger_status"] == "not_assessed"
    assert advice["advisory_branches"][0]["non_blocking"] is True
    assert all(item["kind"] != "advisory_branch" for item in result.semantic_uncertainties)
    assert "advisory_branches" not in json.loads(calls[0])
    assert aggregation["facts"][0]["citations"][0]["quoted_text"] == "原文确认核心事实。"
    assert aggregation["branches"][0]["trigger"]["source_quote"] == "核心路径"
    assert "旧版检查项只作线索" in element["checks"]


def test_untriggered_core_path_stays_not_applicable_when_advisory_is_unknown():
    result, element, _ = _review(
        _response(trigger_status="not_triggered", requirement_status="unknown")
    )
    advice = result.reviews[0].applicability_advice
    payload = {
        "coverage_requirements": result.reviews[0].coverage_advice["requirements"],
        "element_rule": element,
        "fact_registry": _registry(),
    }

    assert result.aggregation["e1"]["verdict"] == "not_applicable"
    assert advice["status"] == "not_applicable"
    assert advice["advisory_branches"][0]["status"] == "reference_not_assessed"
    assert checked_coverage_choice("not_applicable", payload) == ("not_applicable", "")

    tampered = copy.deepcopy(payload)
    tampered["coverage_requirements"]["branches"][0]["trigger"]["source_quote"] = "伪造引文"
    choice, reason = checked_coverage_choice("not_applicable", tampered)
    assert choice == "unverified"
    assert reason


def test_alternative_path_is_aggregated_in_code_from_its_required_facts():
    result, _element, _calls = _review(
        _response(alternatives=True),
        alternatives=True,
    )
    obligation = result.aggregation["e1"]["obligations"][0]

    assert result.aggregation["e1"]["verdict"] == "covered"
    assert obligation["id"] == "any-path"
    assert obligation["status"] == "supported"
    assert obligation["option_states"]["option-a"]["status"] == "supported"
    assert obligation["option_states"]["option-b"]["status"] == "missing"


def test_invalid_final_result_snapshot_fails_before_model_and_cannot_vote_coverage():
    duplicate = {"finding_id": "F-DUP", "statement": "重复", "rule_ref": "R"}
    result, _element, calls = _review(
        _response(),
        final_findings=[duplicate, duplicate],
    )

    assert calls == []
    assert result.reviews[0].status == "failed"
    assert result.reviews[0].error == "result_snapshot_unavailable"
    assert result.coverage[0]["verdict"] is None
    assert result.coverage[0]["previous_value"] == "partial"
    assert result.aggregation["e1"]["coverage_state"] == "unverified"


def test_malformed_model_output_cannot_promote_a_draft_verdict():
    result, _element, _calls = _review(
        {
            **_response(),
            "verdict": "covered",
        }
    )

    assert result.reviews[0].status == "failed"
    assert result.coverage[0]["verdict"] is None
    assert result.coverage[0]["previous_value"] == "partial"
    assert result.coverage[0]["coverage_state"] == "unverified"


def test_structured_rule_pending_human_review_keeps_successful_fact_mapping():
    element = _element()
    element["coverage_review"]["review"] = {
        "status": "pending", "reviewer": "", "reviewed_at": ""
    }

    def fake_chat(_role, _system, user, **_kwargs):
        packet = json.loads(user)
        assert packet["branches"] == []
        return Reply(json.dumps({
            "element_id": "e1", "fact_links": [],
            "branch_states": [], "requirement_states": [],
        }))

    result = review(
        [{"element_id": "e1", "fact_ids": ["F1"]}],
        [{"material_id": "M1", "text": "原文确认核心事实。"}],
        {"crime-test": {"elements": [element]}}, "crime-test", [], [],
        chat_fn=fake_chat, fact_registry=_registry(),
    )
    assert result.reviews[0].status == "success"
    assert result.state == "unverified"
    assert result.coverage[0]["verdict"] is None
    assert result.aggregation["e1"]["branches"] == []
