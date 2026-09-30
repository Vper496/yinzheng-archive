"""Exercise functional boundaries and grounding without paid model calls."""

import json
from types import SimpleNamespace

import pytest

from app.agents import functional_builder
from app.agents.llm import LLMReply
from app.orchestrator import RunOutcome, review_iter

MATERIALS = [
    {
        "material_id": "T-1-1",
        "source_file": "record.txt",
        "doc_type": "其他",
        "title": "登记",
        "text": "同一编号X041记载左侧。",
    },
    {
        "material_id": "T-1-2",
        "source_file": "record.txt",
        "doc_type": "其他",
        "title": "登记",
        "text": "登记人员签名。",
    },
    {
        "material_id": "T-2-1",
        "source_file": "report.txt",
        "doc_type": "其他",
        "title": "意见",
        "text": "同一编号X041记载右侧。",
    },
]
RULES = {"crime234": {"elements": [{"element_id": "elm3", "desc": "伤害行为结果"}]}}


def _reply(data: dict, *, mock: bool = False) -> LLMReply:
    return LLMReply(json.dumps(data, ensure_ascii=False), "zhipu", "test-glm", mock)


class Gates:
    def coverage_verdict(self, desc, note):
        assert desc and note
        return SimpleNamespace(
            choice="partial", engine="test-jev", degraded=False, degrade_reason=""
        )


def _chat(role, system, user):
    assert role == "builder"
    payload = json.loads(user)
    if system == functional_builder.FACT_SYSTEM:
        paragraphs = payload["paragraphs"]
        return _reply(
            {
                "read_material_ids": [p["material_id"] for p in paragraphs],
                "facts": [
                    {
                        "subject": "X041",
                        "aspect": "记载",
                        "claim": p["text"],
                        "kind": "procedure",
                        "citations": [{"material_id": p["material_id"], "quoted_text": p["text"]}],
                    }
                    for p in paragraphs
                ],
            }
        )
    if system == functional_builder.CONFLICT_SYSTEM:
        return _reply(
            {
                "findings": [
                    {
                        "type": "conflict",
                        "rule_ref": "R-crime234-elm3",
                        "statement": "同一编号左右侧差异待核",
                        "fact_ids": ["f0", "f2"],
                    }
                ]
            }
        )
    if system == functional_builder.PROCEDURE_SYSTEM:
        assert "登记人员签名。" in user
        return _reply({"findings": []})
    if system == functional_builder.ELEMENT_SYSTEM:
        assert payload["rule_ref"] == "R-crime234-elm3"
        assert payload["specialist_findings"][0]["type"] == "conflict"
        assert payload["specialist_findings"][0]["fact_ids"] == ["f0", "f2"]
        return _reply(
            {
                "findings": [],
                "analysis": {"fact_ids": ["f0", "f2"], "note": "左右侧各有记载，差异待核"},
            }
        )
    if system == functional_builder.RULE_SYSTEM:
        assert payload["allowed_rules"] == [{"rule_ref": "R-crime234-elm3", "desc": "伤害行为结果"}]
        return _reply(
            {
                "assignments": [
                    {"id": item["id"], "rule_ref": "R-crime234-elm3"}
                    for item in payload["candidates"]
                ]
            }
        )
    assert system == functional_builder.MERGE_SYSTEM
    return _reply({"duplicate_groups": [], "note": "独立问题"})


def test_functional_tasks_preserve_whole_document_and_verified_sources():
    findings, coverage, events, meta = functional_builder.build(
        MATERIALS, RULES, "crime234", "T", ["L-T-1"], chat_fn=_chat, gates=Gates()
    )
    assert len(findings) == 1
    assert {c.material_id for c in findings[0].citations} == {"T-1-1", "T-2-1"}
    assert all(c.state == "claim" and c.locator is None for c in findings[0].citations)
    assert coverage[0]["verdict"] == "partial"
    assert coverage[0]["linked_material_ids"] == ["T-1-1", "T-2-1"]
    assert events[-1]["payload"]["tasks"] == [
        "extract",
        "extract",
        "conflicts",
        "procedure",
        "element:elm3",
        "rule_assignment",
        "assemble",
    ]
    assert meta["provider"] == "zhipu"


@pytest.mark.parametrize(
    "mutation", ["foreign_source", "invented_quote", "unread_paragraph", "mock"]
)
def test_extraction_failure_cannot_silently_produce_findings(mutation):
    def bad_chat(role, system, user):
        data = json.loads(_chat(role, system, user).content)
        if mutation == "foreign_source":
            data["facts"][0]["citations"][0]["material_id"] = "FAKE"
        elif mutation == "invented_quote":
            data["facts"][0]["citations"][0]["quoted_text"] = "原文没有这句话"
        elif mutation == "unread_paragraph":
            data["read_material_ids"].pop()
        return _reply(data, mock=mutation == "mock")

    with pytest.raises((ValueError, RuntimeError)):
        functional_builder.build(
            MATERIALS, RULES, "crime234", "T", ["L-T-1"], chat_fn=bad_chat, gates=Gates()
        )


def test_assembly_cannot_merge_different_facts_even_if_model_says_duplicate():
    from app.schemas import Finding

    candidates = [
        {
            "finding": Finding(type="conflict", statement="部位差异", rule_ref="R-crime234-elm3"),
            "fact_ids": ["f0", "f1"],
        },
        {
            "finding": Finding(type="conflict", statement="等级差异", rule_ref="R-crime234-elm3"),
            "fact_ids": ["f0", "f2"],
        },
    ]
    result = functional_builder._assemble({"duplicate_groups": [["c0", "c1"]]}, candidates)
    assert len(result) == 2


@pytest.mark.parametrize("corrected", [True, False])
def test_invalid_procedure_rule_is_regenerated_and_revalidated(corrected):
    procedure_requests = []
    phases = []

    def chat(role, system, user):
        phases.append(system)
        if system != functional_builder.PROCEDURE_SYSTEM:
            return _chat(role, system, user)
        payload = json.loads(user)
        procedure_requests.append(payload)
        if len(procedure_requests) == 2:
            assert "R-crime234-elm3" in payload["output_validation_error"]
            assert payload["facts"] == procedure_requests[0]["facts"]
            assert payload["rules"] == procedure_requests[0]["rules"]
            assert "刑诉法" in payload["previous_invalid_output"]
        return _reply(
            {
                "findings": [
                    {
                        "type": "procedure",
                        "statement": "同一登记手续待核",
                        "rule_ref": (
                            "R-crime234-elm3"
                            if corrected and len(procedure_requests) == 2
                            else "刑诉法相关规定"
                        ),
                        "fact_ids": ["f1"],
                    }
                ]
            }
        )

    if corrected:
        findings, _, events, _ = functional_builder.build(
            MATERIALS, RULES, "crime234", "T", ["L-T-1"], chat_fn=chat, gates=Gates()
        )
        assert len(findings) == 2
        assert findings[1].rule_ref == "R-crime234-elm3"
        assert findings[1].citations[0].material_id == "T-1-2"
        assert sum(e["payload"].get("output_valid") is False for e in events) == 1
    else:
        with pytest.raises(ValueError, match="rule_ref must be"):
            functional_builder.build(
                MATERIALS, RULES, "crime234", "T", ["L-T-1"], chat_fn=chat, gates=Gates()
            )
        assert functional_builder.ELEMENT_SYSTEM not in phases
    assert len(procedure_requests) == 2


def test_assembly_overlapping_groups_preserve_independent_facts():
    from app.schemas import Finding

    candidates = [
        {
            "finding": Finding(type="conflict", statement="混合", rule_ref="R-crime234-elm3"),
            "fact_ids": ["f0", "f1", "f2"],
        },
        {
            "finding": Finding(type="conflict", statement="部位", rule_ref="R-crime234-elm3"),
            "fact_ids": ["f0", "f1"],
        },
        {
            "finding": Finding(type="conflict", statement="等级", rule_ref="R-crime234-elm3"),
            "fact_ids": ["f0", "f2"],
        },
    ]
    result = functional_builder._assemble(
        {"duplicate_groups": [["c0", "c1"], ["c0", "c2"]]}, candidates
    )
    assert len(result) == 3


def test_assembly_reversed_overlapping_duplicates_cannot_remove_every_copy():
    from app.schemas import Finding

    candidates = [
        {
            "finding": Finding(type="conflict", statement=f"同一问题{index}", rule_ref="R-X"),
            "fact_ids": ["f0", "f1"],
        }
        for index in range(3)
    ]
    result = functional_builder._assemble(
        {"duplicate_groups": [["c0", "c1"], ["c1", "c0"], ["c2", "c1"]]}, candidates
    )
    assert result == [candidates[0]["finding"]]


def test_specialist_cannot_publish_other_tasks_finding_types():
    with pytest.raises(ValueError, match="assigned finding type"):
        functional_builder._candidates({"findings": [{"type": "conflict"}]}, {}, set(), {}, {"gap"})


def test_rule_assignment_preserves_sources_and_cannot_use_an_inactive_element():
    from app.schemas import Citation, Finding

    original = Finding(
        type="conflict",
        statement="等级差异",
        rule_ref="R-X-inactive",
        citations=[Citation(material_id="M1", quoted_text="原文")],
    )
    candidates = [{"finding": original, "fact_ids": ["f0", "f1"]}]
    result = functional_builder._assign_rules(
        {"assignments": [{"id": "c0", "rule_ref": "R-X-active"}]},
        candidates,
        {"R-X-active"},
        {"R-X-active": ["L1"]},
    )
    assert result[0]["finding"].rule_ref == "R-X-active"
    assert result[0]["finding"].search_log_ids == ["L1"]
    assert result[0]["finding"].citations == original.citations
    assert result[0]["finding"].statement == original.statement
    assert result[0]["fact_ids"] == candidates[0]["fact_ids"]
    assert original.rule_ref == "R-X-inactive"
    with pytest.raises(ValueError, match="allowed rule"):
        functional_builder._assign_rules(
            {"assignments": [{"id": "c0", "rule_ref": "R-X-inactive"}]},
            candidates,
            {"R-X-active"},
            {},
        )
    with pytest.raises(ValueError, match="omitted candidates"):
        functional_builder._assign_rules({"assignments": []}, candidates, {"R-X-active"}, {})


def test_functional_pipeline_passes_grounded_candidates_to_real_review_path(monkeypatch):
    from app import orchestrator
    from app.agents.scoped_review import ScopedReviewResult

    real_build = functional_builder.build
    monkeypatch.setattr(
        functional_builder, "build", lambda *args: real_build(*args, chat_fn=_chat, gates=Gates())
    )
    monkeypatch.setattr(orchestrator.reconciler, "run", lambda *args, **kwargs: [])
    observed = []

    def scoped(findings, *args):
        observed.extend(findings)
        assert all(c.is_verified for f in findings for c in f.citations)
        return ScopedReviewResult(findings=[], performed=True, provider="test", model="test")

    monkeypatch.setattr(orchestrator.scoped_review, "review", scoped)
    # The unchanged Jev advisory is isolated in this local wiring test.
    from app import jev

    monkeypatch.setattr(jev, "JevGates", lambda: (_ for _ in ()).throw(RuntimeError("local test")))
    items = list(
        review_iter(
            [{**material, "seq": index, "page": 0} for index, material in enumerate(MATERIALS, 1)],
            RULES,
            "crime234",
            "T",
            mock=False,
            scoped_review_enabled=True,
            functional_builder_enabled=True,
        )
    )
    outcome = next(item for item in items if isinstance(item, RunOutcome))
    assert len(observed) == 1
    assert outcome.findings == []
    assert outcome.record.prompt_versions["builder"] == functional_builder.PROMPT_VERSION
