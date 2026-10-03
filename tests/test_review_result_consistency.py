"""Verify complete result scope, grounded dedup witnesses and coverage transitions."""

import json
from pathlib import Path

import pytest

from app.agents.coverage_review import _related_issues
from app.agents.scoped_review import _same_reviewed_problem
from app.jev.client import JevClient
from app.jev.context_router import ContextPacket, ContextRouter
from app.jev.gates import JevGates
from app.orchestrator import _unique_pending
from app.review_context import FinalResultSnapshot, resolve_issue_links
from app.schemas import Finding

ARCHIVE = Path(__file__).parent / "evals/results/benchmark/sharedindex002"


def _archive(case):
    return json.loads((ARCHIVE / f"{case}.json").read_text(encoding="utf-8"))


def test_pending_id_suffix_collision_keeps_the_complete_catalog_unambiguous():
    items = [
        {"candidate_id": "p"},
        {"candidate_id": "p-4"},
        {"candidate_id": "x"},
        {"candidate_id": "p"},
    ]

    normalized = _unique_pending(items)

    assert [item["candidate_id"] for item in normalized] == ["p", "p-4", "x", "p-5"]


def test_complete_results_survive_the_actual_case02_material_selection():
    report = _archive("case02")
    route = next(
        e["payload"] for e in report["events"] if e["payload"].get("target") == "coverage:elm2"
    )
    retained = {d["id"] for d in route["decisions"] if d["retained"]}
    assert "f:0" not in retained and "f:1" in retained

    class SavedRoute(ContextRouter):
        def route(self, target, items, **kwargs):
            return ContextPacket([item for item in items if item["id"] in retained], {})

    context, _ = SavedRoute().coverage(
        "crime312", {"element_id": "elm2"}, {}, [], report["findings"], []
    )
    assert [f["finding_id"] for f in context["related_final_findings"]] == ["F-BLIND-02"]
    assert context["result_catalog"]["finding_ids"] == ["F-BLIND-01", "F-BLIND-02"]
    assert [f["finding_id"] for f in context["all_final_findings"]] == [
        f["finding_id"] for f in report["findings"]
    ]
    assert [f["statement"] for f in context["all_final_findings"]] == [
        f["statement"] for f in report["findings"]
    ]


def test_snapshot_isolates_mutations_and_rejects_ambiguous_ids():
    findings = [{"finding_id": "F-1", "statement": "issue", "citations": [{"quote": "source"}]}]
    snapshot = FinalResultSnapshot.build(findings, [])
    findings[0]["citations"][0]["quote"] = "changed"
    first = snapshot.context()
    first["all_final_findings"][0]["statement"] = "changed"
    assert snapshot.context()["all_final_findings"][0]["statement"] == "issue"
    assert snapshot.context()["all_final_findings"][0]["citations"][0]["quote"] == "source"
    with pytest.raises(ValueError, match="invalid_final_result_ids"):
        FinalResultSnapshot.build([{"finding_id": "same"}, {"finding_id": "same"}], [])


def _gap(item_id, issue, *, sources=None):
    source = {"material_id": "M-1", "text": "本次未调取流水与到账凭据。"}
    return {
        "id": item_id,
        "finding": Finding(type="gap", statement=issue, rule_ref="R-X-elm1"),
        "reason_check": {"verdict": "supported", "reason": "gap is grounded"},
        "source_check": {"facts": [{"status": "supported", "source_ids": ["M-1"]}]},
        "sources": sources or [source],
    }


def _witness(left_quote, right_quote):
    return {
        "kind": "gap",
        "source_ids": ["M-1"],
        "source_quotes": [{"material_id": "M-1", "quote": "未调取流水与到账凭据"}],
        "core_quotes": {"q0": left_quote, "q1": right_quote},
    }


def test_distinct_gap_amounts_do_not_merge_from_a_loose_core_witness():
    core = "未调取流水与到账凭据"
    left = _gap("q0", f"400000元投注及20000元抽佣，{core}")
    right = _gap("q1", f"20000元抽佣每条50元，{core}")
    assert not _same_reviewed_problem(left, right)
    witness = _witness(core, core)
    assert not _same_reviewed_problem(left, right, witness)
    witness["source_quotes"][0]["quote"] = "流水已经到卷"
    assert not _same_reviewed_problem(left, right, witness)


def test_archived_case03_keeps_complete_final_and_pending_catalogs():
    report = _archive("case03")
    context = FinalResultSnapshot.build(report["findings"], report["pending_review"]).context()

    assert context["result_catalog"]["finding_ids"] == [
        item["finding_id"] for item in report["findings"]
    ]
    assert context["result_catalog"]["pending_ids"] == [
        item["candidate_id"] for item in report["pending_review"]
    ]
    assert [item["finding_id"] for item in context["all_final_findings"]] == [
        item["finding_id"] for item in report["findings"]
    ]
    assert [item["candidate_id"] for item in context["all_pending"]] == [
        item["candidate_id"] for item in report["pending_review"]
    ]


def test_cross_element_links_keep_uncertain_effects_without_second_public_issue():
    finding = {"finding_id": "F-1", "statement": "funds gap", "rule_ref": "R-X-elm2"}
    member = {
        "candidate_id": "q0",
        "rule_ref": "R-X-elm4",
        "verdict": "uncertain",
        "issue": "net receipts not established",
        "source_ids": ["M-1"],
    }
    link = {
        "confirmed": True,
        "canonical_issue": "funds gap",
        "canonical_rule_ref": "R-X-elm2",
        "winner_id": "q1",
        "members": [member],
    }
    context = FinalResultSnapshot.build([finding], [], [link]).context()
    assert context["result_catalog"]["finding_ids"] == ["F-1"]
    assert context["all_pending"] == []
    related_findings, related_pending, effects = _related_issues(
        "X", "elm4", context["all_final_findings"], context["all_pending"], {"M-1"}
    )
    assert related_findings == []
    assert related_pending == []
    assert effects == [
        {
            "target_rule_ref": "R-X-elm4",
            "candidate_id": None,
            "finding_id": "F-1",
            "reason": "issue_element_relation_not_reviewed",
            "source_witness_status": "unavailable",
            "association_status": "unverified",
        }
    ]
    # If final adjudication removed the winner, a link must not resurrect it.
    assert FinalResultSnapshot.build([], [], [link]).context()["all_final_findings"] == []


def test_final_adjudication_alias_keeps_cross_element_effects():
    from app.agents.adjudicator import Adjudicator
    from app.schemas import Citation

    first = Finding(
        type="conflict",
        rule_ref="R-X-elm1",
        statement="清单八台与入库九台数量不一致",
        citations=[Citation(material_id="M-1", quoted_text="登记差异")],
    )
    second = first.model_copy(update={"statement": first.statement})
    adj = Adjudicator({}, "X", [])
    final, _, _ = adj.adjudicate([first, second], [])
    assert len(final) == 1 and len(adj.duplicate_aliases) == 1
    final[0].finding_id = "F-1"
    links = [
        {
            "confirmed": True,
            "winner_id": "q0",
            "canonical_issue": second.statement,
            "canonical_rule_ref": second.rule_ref,
            "members": [{"rule_ref": "R-X-elm4", "verdict": "uncertain", "issue": "影响仍待核"}],
        }
    ]
    snapshot = FinalResultSnapshot.build(
        final, [], resolve_issue_links(links, adj.duplicate_aliases)
    )
    assert (
        snapshot.context()["all_final_findings"][0]["related_effects"][0]["verdict"] == "uncertain"
    )
    assert links[0]["canonical_issue"] == second.statement


@pytest.mark.parametrize("choice", ["covered", "partial", "missing", "not_applicable"])
def test_legacy_coverage_hints_cannot_authorize_any_jev_choice(choice):
    def transport(*args, **kwargs):
        return {"answers": {"decision": {"choice": choice, "confidence": 0.95}}, "model": "test"}

    result = JevGates(client=JevClient(transport=transport)).coverage_verdict(
        "test requirement",
        json.dumps(
            {
                "element_rule": {
                    "element_id": "e1",
                    "desc": "legacy rule prose",
                    "checks": ["legacy hint"],
                },
                "coverage_requirements": {"checks": [{"id": "legacy", "status": "supported"}]},
            }
        ),
    )

    assert result.choice == "unverified"
    assert result.review_required is True
    assert "review" in result.review_reason or "source" in result.review_reason
