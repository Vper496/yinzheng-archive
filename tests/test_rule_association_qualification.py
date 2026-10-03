"""Discovery buckets and fact witnesses cannot approve legal issue associations."""

import json
from pathlib import Path

from app.agents import coverage_review
from app.agents.llm import LLMReply
from app.orchestrator import _finding_reference_metadata, load_rules
from app.review_context import FinalResultSnapshot
from app.schemas import Finding

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "tests/evals/results/benchmark/remediationcase0220261003a"


def _saved_outcome():
    return json.loads((ARCHIVE / "case02.json").read_text(encoding="utf-8"))["outcome"]


def test_actual_quantity_and_price_buckets_do_not_become_legal_bases():
    saved = _saved_outcome()
    crime = load_rules(ROOT / "data/standards/element_rules.yaml")["crime312"]
    for raw in saved["findings"]:
        assert raw["rule_ref"] == "R-crime312-elm2"
        meta = _finding_reference_metadata(Finding.model_validate(raw), crime, "crime312")
        assert meta["rule_ref_role"] == "candidate_origin"
        assert meta["rule_association_status"] == "unverified"
        assert meta["legal_review"] == "issue_element_relation_unverified"
        assert "legal_basis" not in meta
        assert meta["proposed_legal_reference"] == crime["elements"][1]["law_basis"]


def test_scoped_quotes_and_same_bucket_cannot_prove_an_element_effect():
    saved = _saved_outcome()
    context = FinalResultSnapshot.build(
        saved["findings"], saved["pending_review"], saved["review_metadata"]["issue_links"]
    ).context()
    quote_ids = {quote["quote_id"] for quote in saved["fact_registry"]["quotes"]}
    for element in ("elm2", "elm3", "elm4"):
        findings, pending, proposed = coverage_review._related_issues(
            "crime312", element, context["all_final_findings"], context["all_pending"], quote_ids
        )
        assert findings == pending == []
        assert proposed
        assert all(item["association_status"] == "unverified" for item in proposed)
    assert all(
        item["rule_association_status"] == "unverified" for item in context["all_final_findings"]
    )
    assert context["result_catalog"]["finding_ids"] == ["F-BLIND-01", "F-BLIND-02"]
    assert "rule_association_status" not in saved["findings"][0]


def test_model_supplied_review_flag_does_not_authenticate_a_relation():
    findings = [
        {
            "finding_id": "F1",
            "statement": "数量差异",
            "rule_ref": "R-X-subject",
            "rule_association_status": "human_approved",
            "affected_rule_refs": ["R-X-value"],
            "related_effects": [
                {
                    "rule_ref": "R-X-value",
                    "verdict": "supported",
                    "issue": "数量差异",
                    "source_witness_ids": ["Q1"],
                    "rule_association_status": "human_approved",
                }
            ],
        }
    ]
    context = FinalResultSnapshot.build(findings, []).context()
    assert context["all_final_findings"][0]["rule_association_status"] == "unverified"
    assert context["all_final_findings"][0]["affected_rule_refs_status"] == "proposed_unverified"
    assert (
        context["all_final_findings"][0]["related_effects"][0]["rule_association_status"]
        == "unverified"
    )
    related, pending, proposals = coverage_review._related_issues(
        "X", "value", context["all_final_findings"], [], {"Q1"}
    )
    assert related == pending == []
    assert proposals[0]["source_witness_status"] == "available"
    assert proposals[0]["association_status"] == "unverified"


def test_current_coverage_keeps_complete_inventory_without_false_related_findings():
    saved = _saved_outcome()
    materials = json.loads(
        (ROOT / "tests/evals/fixtures/independent_20260930/case02/materials.json").read_text(
            encoding="utf-8"
        )
    )
    rules = load_rules(ROOT / "data/standards/element_rules.yaml")
    observed = []

    def offline_chat(role, system, user, **_kwargs):
        assert role == "auditor"
        packet = json.loads(user)
        observed.append(packet)
        return LLMReply(
            json.dumps(
                {
                    "element_id": packet["element_id"],
                    "fact_links": [],
                    "branch_states": [],
                    "requirement_states": [],
                }
            ),
            "test-auditor",
            "test-model",
            False,
        )

    result = coverage_review.review(
        [
            {
                **saved["coverage"][1],
                "fact_ids": [fact["fact_id"] for fact in saved["fact_registry"]["facts"]],
            }
        ],
        materials,
        rules,
        "crime312",
        saved["findings"],
        [],
        fact_registry=saved["fact_registry"],
        issue_links=saved["review_metadata"]["issue_links"],
        chat_fn=offline_chat,
    )
    assert result.reviews[0].error == ""
    assert len(observed) == 1
    assert result.reviews[0].status == "success"
    assert result.coverage[0]["verdict"] is None
    aggregation = result.aggregation["elm2"]
    assert aggregation["related_findings"] == []
    assert len(aggregation["unverified_effects"]) == 2
    assert "待核提议关联（不作为覆盖影响）" in result.coverage[0]["note"]
    assert len(result.contexts["elm2"]["all_final_findings"]) == 2
