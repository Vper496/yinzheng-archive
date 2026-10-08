"""Coverage receives a known source scope and an explicit, valid output shape."""

import json

from app.agents.coverage_review import SYSTEM, _validate_model_result
from app.rules.coverage import compile_coverage_rule
from tests.test_coverage_review import _coverage, _element, _review


def test_output_example_has_exact_checked_fields():
    example = json.loads(SYSTEM.split("唯一JSON结构：", 1)[1].split("。", 1)[0])
    assert set(example) == {"element_id", "fact_links", "branch_states", "requirement_states"}
    assert set(example["fact_links"][0]) == {"fact_id", "relation", "reference_ids", "quote_ids"}
    assert set(example["branch_states"][0]) == {
        "branch_id",
        "trigger_status",
        "fact_ids",
        "quote_ids",
    }
    assert set(example["requirement_states"][0]) == {
        "requirement_id",
        "status",
        "fact_ids",
        "quote_ids",
    }
    compiled = compile_coverage_rule("crime-test", _element())
    example["element_id"] = "elm1"
    example["fact_links"][0].update(
        fact_id="F0",
        relation="supports",
        reference_ids=[compiled["evidence_catalog"][0]["reference_id"]],
        quote_ids=["Q0"],
    )
    example["branch_states"] = []
    example["requirement_states"] = []
    assert (
        _validate_model_result(
            example,
            element_id="elm1",
            compiled=compiled,
            facts={"F0": {"citations": [{"quote_id": "Q0"}]}},
        )["fact_links"][0]["fact_id"]
        == "F0"
    )


def test_empty_builder_selection_does_not_erase_delivered_review_scope():
    draft = {**_coverage(fact_ids=[]), "review_scope_fact_ids": ["F0"]}
    result, calls = _review(coverage=[draft])
    assert len(calls) == 1
    assert result.performed
    assert result.aggregation["elm1"]["facts"][0]["fact_id"] == "F0"
    # A source scope is not a human approval of the rule or its coverage.
    assert result.coverage[0]["fact_ids"] == []
    assert result.coverage[0]["verdict"] is None
    assert result.aggregation["elm1"]["rule_status"] == "legacy_unreviewed"


def test_unknown_review_scope_is_rejected_without_fallback():
    draft = {**_coverage(), "review_scope_fact_ids": ["FAKE"]}
    result, calls = _review(coverage=[draft])
    assert calls == []
    assert not result.performed
    assert "builder_fact_id_not_in_registry" in result.error
