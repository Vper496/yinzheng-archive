"""Builder scope is advisory until the reviewed rule and coverage gate agree."""

import json

import pytest

from app.agents import functional_builder
from app.agents.llm import LLMReply
from app.jev import JevClient, JevGates
from app.jev.gates import CRITERIA_COVERAGE, _scope_status
from app.jev.gates import llm as gates_llm

pytestmark = pytest.mark.usefixtures("retain_context_routes")

MATERIAL = {
    "material_id": "T-1-1",
    "source_file": "subject.txt",
    "doc_type": "record",
    "title": "identity record",
    "text": "The record confirms the subject is a natural person.",
}


def _chat_for(applicability, findings=None):
    def chat(role, system, user):
        assert role == "builder"
        payload = json.loads(user)
        if system == functional_builder.FACT_SYSTEM:
            material = payload["paragraphs"][0]
            return LLMReply(
                json.dumps(
                    {
                        "read_material_ids": [material["material_id"]],
                        "facts": [
                            {
                                "subject": "subject",
                                "aspect": "identity",
                                "claim": material["text"],
                                "kind": "context",
                                "citations": [
                                    {
                                        "material_id": material["material_id"],
                                        "quoted_text": material["text"],
                                    }
                                ],
                            }
                        ],
                    }
                ),
                "test-provider",
                "test-builder",
                False,
            )
        if system in {functional_builder.CONFLICT_SYSTEM, functional_builder.PROCEDURE_SYSTEM}:
            return LLMReply('{"findings":[]}', "test-provider", "test-builder", False)
        if system == functional_builder.ELEMENT_SYSTEM:
            return LLMReply(
                json.dumps(
                    {
                        "findings": findings or [],
                        "analysis": {
                            "fact_ids": ["f0"],
                            "note": "The source supports the linked fact.",
                            "applicability": applicability,
                        },
                    }
                ),
                "test-provider",
                "test-builder",
                False,
            )
        if system == functional_builder.RULE_SYSTEM:
            return LLMReply(
                json.dumps(
                    {
                        "assignments": [
                            {"id": item["id"], "rule_ref": item["rule_ref"]}
                            for item in payload["candidates"]
                        ]
                    }
                ),
                "test-provider",
                "test-builder",
                False,
            )
        assert system == functional_builder.MERGE_SYSTEM
        return LLMReply('{"duplicate_groups":[]}', "test-provider", "test-builder", False)

    return chat


def _run(applicability, *, element_extra=None, findings=None):
    element = {
        "element_id": "elm1",
        "desc": "natural person or organization",
        "required_evidence": [],
        **(element_extra or {}),
    }
    return functional_builder.build(
        [MATERIAL],
        {"crime-test": {"elements": [element]}},
        "crime-test",
        "T",
        ["L-T-1"],
        chat_fn=_chat_for(applicability, findings=findings),
    )


def _scope(status, branches, *, complete=True):
    return {
        "scope": "whole_element",
        "status": status,
        "branches_complete": complete,
        "branches": branches,
        "basis_fact_ids": ["f0"],
        "reason": "Compare the reported paths with the complete element.",
    }


@pytest.mark.parametrize("declared", ["applicable", "not_applicable", "uncertain"])
def test_builder_keeps_model_scope_as_a_draft_until_rule_review(declared):
    scope = _scope(
        declared,
        [
            {"name": "natural person", "status": "applicable", "basis_fact_ids": ["f0"]},
            {"name": "organization", "status": "not_applicable", "basis_fact_ids": ["f0"]},
        ],
    )

    findings, drafts, _events, meta = _run(scope)

    assert findings == []
    assert len(drafts) == 1
    assert drafts[0]["review_status"] == "draft"
    assert "verdict" not in drafts[0]
    applicability = meta["element_applicability"]["elm1"]
    assert applicability["status"] == "uncertain"
    assert applicability["authority"] == "code_conservative_default"
    assert applicability["branches"] == []
    assert applicability["reported_model_draft"]["reported_status"] == declared
    assert applicability["reported_model_draft"]["reported_branches_complete"] is True


def test_unreviewed_rule_text_and_candidate_links_remain_retrieval_hints():
    _findings, drafts, _events, meta = _run(
        _scope("applicable", []),
        element_extra={
            "law_basis": "legacy prose",
            "checks": ["legacy check hint"],
            "required_evidence": [{"type": "identity record", "desc": "identity hint"}],
        },
    )

    assert drafts[0]["candidate_ids"] == []
    assert drafts[0]["requirements"]["checks"] == ["legacy check hint"]
    assert drafts[0]["requirements"]["required_evidence"][0]["desc"] == "identity hint"
    assert drafts[0]["applicability_draft"]["status"] == "uncertain"
    assert meta["builder_status"]["state"] == "complete"


def test_scope_status_does_not_turn_reported_exhaustiveness_into_a_decision():
    for declared in ("not_applicable", "uncertain"):
        summary = _scope(
            declared,
            [{"name": "listed path", "status": "not_applicable", "basis_fact_ids": []}],
        )
        summary["exhaustiveness_unverified"] = True
        summary["reported_status"] = "not_applicable"
        assert _scope_status(summary) is None

    applicable = _scope(
        "not_applicable",
        [
            {"name": "base path", "status": "applicable", "basis_fact_ids": []},
            {"name": "aggravating path", "status": "not_applicable", "basis_fact_ids": []},
        ],
    )
    applicable["exhaustiveness_unverified"] = True
    assert _scope_status(applicable) == "applicable"

    uncertain = _scope(
        "uncertain",
        [{"name": "unknown path", "status": "uncertain", "basis_fact_ids": []}],
    )
    assert _scope_status(uncertain) == "uncertain"


def test_scope_conflict_still_requires_independent_review():
    observed = {}

    def transport(model, prompt, choices, timeout, criteria=None):
        observed["prompt"] = prompt
        return {
            "model": "test-jev",
            "answers": {"decision": {"choice": "not_applicable", "confidence": 0.95}},
        }

    digest = json.dumps(
        {
            "applicability": _scope(
                "applicable",
                [
                    {"name": "natural person", "status": "applicable", "basis_fact_ids": ["f0"]},
                    {"name": "organization", "status": "not_applicable", "basis_fact_ids": ["f0"]},
                ],
            )
        }
    )
    result = JevGates(client=JevClient(transport=transport)).coverage_verdict("subject", digest)

    assert result.choice == "partial"
    assert result.review_required is True
    assert "applicability conflict" in result.review_reason
    assert "applicability" in observed["prompt"]


@pytest.mark.parametrize("choice", ["covered", "partial", "missing", "not_applicable"])
def test_unreviewed_rule_hints_cannot_authorize_a_jev_coverage_choice(choice):
    observed = {}

    def transport(model, prompt, choices, timeout, criteria=None):
        observed["prompt"] = prompt
        return {
            "model": "test-jev",
            "answers": {"decision": {"choice": choice, "confidence": 0.95}},
        }

    digest = json.dumps(
        {
            "element_rule": {
                "element_id": "elm1",
                "desc": "legacy rule description",
                "law_basis": "legacy law text",
                "checks": ["legacy check hint"],
            },
            "coverage_requirements": {"checks": [{"id": "legacy", "status": "supported"}]},
            "all_materials": [{"material_id": "M-1", "text": "source text"}],
            "all_facts": [{"fact_id": "f0", "claim": "fact"}],
        }
    )
    result = JevGates(client=JevClient(transport=transport)).coverage_verdict("element", digest)

    assert result.choice == "unverified"
    assert result.review_required is True
    assert "legacy check hint" in observed["prompt"]


@pytest.mark.parametrize("degraded", [False, True])
def test_jev_and_fallback_semantic_opinions_stay_advisory_without_reviewed_obligations(
    monkeypatch, degraded
):
    observed = {}
    source_text = "Identity record confirms a natural person and date of birth."
    digest = json.dumps(
        {
            "element_rule": {
                "element_id": "elm1",
                "desc": "adult natural person",
                "law_basis": "legacy law text",
                "required_evidence": [{"type": "identity record", "desc": "verify identity"}],
                "checks": ["verify age and identity"],
            },
            "all_materials": [{"material_id": "M-ID", "doc_type": "record", "text": source_text}],
            "all_facts": [
                {
                    "fact_id": "f0",
                    "claim": "identity and birth date checked",
                    "citations": [{"material_id": "M-ID", "quoted_text": source_text}],
                }
            ],
            "element_candidates": [],
        }
    )

    def transport(model, prompt, choices, timeout, criteria=None):
        observed["jev_prompt"] = prompt
        assert source_text in prompt
        assert criteria == CRITERIA_COVERAGE
        if degraded:
            raise TimeoutError("simulated offline fallback")
        return {
            "model": "test-jev",
            "answers": {"decision": {"choice": "covered", "confidence": 0.95}},
        }

    def fallback(role, system, user, **kwargs):
        assert role == "auditor"
        observed["fallback_system"] = system
        observed["fallback_prompt"] = user
        return LLMReply(
            json.dumps({"choice": "covered", "confidence": 0.95}), "test", "test", False
        )

    monkeypatch.setattr(gates_llm, "chat", fallback)
    result = JevGates(client=JevClient(transport=transport)).coverage_verdict(
        "adult natural person", digest
    )

    assert result.choice == "unverified"
    assert result.review_required is True
    assert result.degraded is degraded
    prompt = observed["fallback_prompt"] if degraded else observed["jev_prompt"]
    assert source_text in prompt
    assert "required_evidence" in prompt
    if degraded:
        assert "不能自证" in observed["fallback_system"]


def test_candidate_and_legacy_note_language_remain_advisory_in_gate_prompt():
    observed = {}
    candidate_text = "An optional mitigation path lacks supporting material."

    def transport(model, prompt, choices, timeout, criteria=None):
        observed["prompt"] = prompt
        return {
            "model": "test-jev",
            "answers": {"decision": {"choice": "covered", "confidence": 0.95}},
        }

    digest = json.dumps(
        {
            "element_rule": {
                "element_id": "elm1",
                "desc": "adult natural person",
                "law_basis": "base path plus optional mitigation path",
                "required_evidence": [],
                "checks": [],
            },
            "all_materials": [{"material_id": "M-1", "text": "The subject is an adult."}],
            "all_facts": [{"fact_id": "f0", "claim": "adult"}],
            "element_candidates": [{"type": "gap", "statement": candidate_text, "fact_ids": []}],
            "all_final_findings": [{"statement": candidate_text, "fact_ids": []}],
            "all_pending": [{"statement": candidate_text, "fact_ids": []}],
        }
    )
    result = JevGates(client=JevClient(transport=transport)).coverage_verdict("element", digest)

    assert result.choice == "unverified"
    assert result.review_required is True
    assert candidate_text in observed["prompt"]
    assert "all_final_findings" in observed["prompt"]
    assert "all_pending" in observed["prompt"]
