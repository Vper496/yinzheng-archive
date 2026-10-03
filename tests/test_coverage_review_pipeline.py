"""Offline integration checks for final coverage aggregation in the run pipeline."""

import json

import pytest

from app import orchestrator
from app.agents.llm import LLMReply
from app.agents.scoped_review import ScopedReviewResult
from app.orchestrator import RunOutcome
from app.schemas import Finding

pytestmark = pytest.mark.usefixtures("retain_context_routes")


def _pipeline(monkeypatch, *, valid_review=True, invalid_corrected_gap=False):
    materials = [
        {
            "material_id": "M-1",
            "source_file": "record.txt",
            "title": "主体核验",
            "doc_type": "其他",
            "text": "甲某35岁，自然人身份已经核验。",
            "seq": 1,
            "page": 0,
        }
    ]
    rules = {
        "crimeX": {
            "elements": [
                {
                    "element_id": "elm1",
                    "desc": "自然人或单位",
                    "checks": ["依据各适用分支核对主体身份。"],
                    "law_basis": "内部测试规则",
                }
            ]
        }
    }
    quote = {
        "quote_id": "Q0",
        "material_id": "M-1",
        "quoted_text": materials[0]["text"],
        "source_match_status": "verbatim",
    }
    fact = {
        "fact_id": "F0",
        "claim": materials[0]["text"],
        "citations": [quote],
    }
    fact_registry = {
        "schema_version": "builder.fact_registry.v1",
        "quotes": [quote],
        "facts": [fact],
    }

    def build(*args, **kwargs):
        return (
            [],
            [
                {
                    "element_id": "elm1",
                    "review_status": "draft",
                    "requirements": {
                        "desc": "自然人或单位",
                        "law_basis": "内部测试规则",
                        "required_evidence": [],
                        "checks": ["依据各适用分支核对主体身份。"],
                    },
                    "fact_ids": ["F0"],
                    "candidate_ids": [],
                    "applicability_draft": {
                        "scope": "whole_element",
                        "status": "uncertain",
                        "branches_complete": False,
                        "branches": [],
                        "basis_fact_ids": [],
                        "reason": "待规则审核。",
                        "authority": "code_conservative_default",
                    },
                    "linked_material_ids": ["M-1"],
                    "search_log_ids": list(args[-1]),
                    "note": "未复核错误说明",
                }
            ],
            [],
            {
                "provider": "test-builder",
                "model": "test",
                "prompt_version": "test",
                "fact_registry": fact_registry,
                "element_applicability": {
                    "elm1": {
                        "scope": "whole_element",
                        "status": "uncertain",
                        "branches_complete": False,
                        "branches": [],
                        "basis_fact_ids": [],
                        "reason": "待规则审核。",
                        "authority": "code_conservative_default",
                    }
                },
                "element_contexts": {"elm1": {"all_materials": materials, "all_facts": [fact]}},
            },
        )

    monkeypatch.setattr(orchestrator.functional_builder, "build", build)
    monkeypatch.setattr(orchestrator.reconciler, "run", lambda *args, **kwargs: [])
    if invalid_corrected_gap:
        from app.schemas import Citation

        initial = Finding(
            type="procedure",
            statement="主体材料待查",
            rule_ref="R-crimeX-elm1",
            citations=[Citation(material_id="M-1", quoted_text=materials[0]["text"])],
        )
        monkeypatch.setattr(
            orchestrator.reconciler,
            "run",
            lambda *args, **kwargs: [initial.model_dump(mode="json")],
        )
        monkeypatch.setattr(
            orchestrator.scoped_review,
            "review",
            lambda *_, **kwargs: ScopedReviewResult(
                findings=[
                    Finding(
                        type="gap",
                        statement="在已检索范围内未发现主体材料",
                        rule_ref="R-crimeX-elm1",
                        search_log_ids=["FAKE"],
                    )
                ],
                performed=True,
            ),
        )

    def offline_chat(role, _system, user, **_kwargs):
        assert role == "auditor"
        request = json.loads(user)
        if not valid_review:
            content = "{}"
        else:
            content = json.dumps(
                {
                    "element_id": request["element_id"],
                    "fact_links": [],
                    "branch_states": [],
                    "requirement_states": [],
                }
            )
        return LLMReply(content, "test-auditor", "test-model", False)

    from app.agents import llm

    monkeypatch.setattr(llm, "chat", offline_chat)
    items = list(
        orchestrator.review_iter(
            materials,
            rules,
            "crimeX",
            "T",
            mock=False,
            scoped_review_enabled=True,
            functional_builder_enabled=True,
        )
    )
    outcome = next(item for item in items if isinstance(item, RunOutcome))
    return items, outcome


def test_semantic_review_cannot_promote_unreviewed_rule_or_stale_builder_verdict(monkeypatch):
    items, outcome = _pipeline(monkeypatch)

    coverage = outcome.coverage[0]
    assert coverage["verdict"] is None
    assert coverage["coverage_state"] == "unverified"
    assert coverage["review_rule_status"] == "legacy_unreviewed"
    assert coverage["human_approval"] == {"status": "pending", "required": True}
    assert "未复核错误说明" not in coverage["note"]
    assert outcome.completion_status == "unverified"
    summary = next(
        event
        for event in items
        if getattr(event, "payload", {}).get("mode") == "coverage_aggregation"
        and event.event_type == "stage_completed"
    )
    assert summary.payload["status"] == "unverified"
    assert summary.payload["performed"] is True


def test_failed_semantic_review_leaves_coverage_unverified_and_run_incomplete(monkeypatch):
    items, outcome = _pipeline(monkeypatch, valid_review=False)

    assert outcome.coverage[0]["verdict"] is None
    assert outcome.coverage[0]["coverage_state"] == "unverified"
    assert "未复核错误说明" not in outcome.coverage[0]["note"]
    assert outcome.completion_status == "incomplete"
    summary = next(
        event
        for event in items
        if getattr(event, "payload", {}).get("mode") == "coverage_aggregation"
        and event.event_type == "stage_completed"
    )
    assert summary.payload["status"] == "incomplete"
    assert summary.payload["performed"] is False
    assert summary.payload["error_type"] == "coverage_incomplete"


def test_semantic_type_correction_cannot_bypass_real_search_logs(monkeypatch):
    items, outcome = _pipeline(monkeypatch, invalid_corrected_gap=True)

    assert outcome.findings == []
    assert any(
        event.event_type == "finding_intercepted" and "FAKE" not in str(event.payload)
        for event in items
        if hasattr(event, "event_type")
    )
