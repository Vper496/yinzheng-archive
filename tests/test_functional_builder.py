"""Exercise functional boundaries and grounding without paid model calls."""

import json
from types import SimpleNamespace

import pytest

from app.agents import functional_builder
from app.agents.llm import LLMReply
from app.orchestrator import RunOutcome, review_iter

pytestmark = pytest.mark.usefixtures("retain_context_routes")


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


def _reply(data: dict, *, mock: bool = False, usage: dict | None = None) -> LLMReply:
    return LLMReply(
        json.dumps(data, ensure_ascii=False), "zhipu", "test-glm", mock, usage=usage or {}
    )


def _element_response_from_prompt(
    system: str, *, findings: list[dict], fact_ids: list[str], note: str
) -> dict:
    marker = "唯一JSON结构："
    assert system.count(marker) == 1
    example = system.split(marker, 1)[1].split("。", 1)[0]
    response = json.loads(example)
    if "findings" in response:
        response["findings"] = findings
    analysis = response.get("analysis")
    if isinstance(analysis, dict):
        analysis["fact_ids"] = fact_ids
        analysis["note"] = note
    return response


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
        assert payload["element_brief"] == {
            "element_id": "elm3",
            "description": "伤害行为结果",
        }
        assert "element" not in payload
        assert "document_inventory" not in payload
        assert payload["specialist_findings"][0]["type"] == "conflict"
        assert payload["specialist_findings"][0]["fact_ids"] == ["f0", "f2"]
        return _reply(
            _element_response_from_prompt(
                system,
                findings=[],
                fact_ids=["f0", "f2"],
                note="左右侧各有记载，差异待核",
            )
        )
    if system == functional_builder.RULE_SYSTEM:
        raise AssertionError("Functional Builder must not call model rule assignment")
    if system == functional_builder.MERGE_SYSTEM:
        raise AssertionError("Functional Builder assembly must remain deterministic")
    raise AssertionError(f"Unexpected Functional Builder task: {system}")


def test_element_prompt_declares_one_complete_findings_and_analysis_contract():
    system = functional_builder.ELEMENT_SYSTEM
    marker = "唯一JSON结构："
    assert system.count(marker) == 1
    assert "输出analysis对象" not in system
    assert "输出JSON" not in functional_builder.COMMON_SYSTEM
    contract = json.loads(system.split(marker, 1)[1].split("。", 1)[0])
    assert set(contract) == {"findings", "analysis"}
    assert set(contract["findings"][0]) == {
        "type",
        "statement",
        "severity",
        "rule_ref",
        "fact_ids",
        "remediation",
    }
    assert contract["analysis"] == {"fact_ids": ["f0"], "note": "事实关系说明"}
    assert "编号存在不证明候选对该要件有法律影响" in system


def test_incomplete_builder_emits_supported_completion_event():
    events = []
    with pytest.raises(functional_builder.BuilderIncompleteError) as error:
        functional_builder.build(
            MATERIALS,
            RULES,
            "crime234",
            "T",
            ["L-T-1"],
            chat_fn=_chat,
            budget=functional_builder.BuilderBudget(input_chars_per_call=1),
            event_callback=events.append,
        )

    event = events[-1]
    assert event["event_type"] == "stage_completed"
    assert event["payload"]["status"] == "incomplete"
    assert event["payload"]["phase"] == "extract"
    assert event["payload"]["reason_code"] == "input_chars_per_call"
    assert error.value.checkpoint["schema_version"] == "functional_builder.checkpoint.v1"
    assert error.value.checkpoint["status"] == "incomplete"
    assert error.value.checkpoint["builder_status"]["reason_code"] == "input_chars_per_call"


def test_reported_completion_over_request_cap_stops_with_actual_usage_checkpoint():
    def over_cap_chat(role, system, user, **kwargs):
        reply = _chat(role, system, user)
        if system == functional_builder.FACT_SYSTEM:
            return _reply(json.loads(reply.content), usage={"completion_tokens": 3})
        return reply

    with pytest.raises(functional_builder.BuilderIncompleteError) as error:
        functional_builder.build(
            MATERIALS,
            RULES,
            "crime234",
            "T",
            ["L-T-1"],
            chat_fn=over_cap_chat,
            budget=functional_builder.BuilderBudget(
                completion_tokens_per_call=2, total_completion_tokens=10
            ),
        )

    checkpoint = error.value.checkpoint
    assert error.value.reason_code == "completion_tokens_per_call"
    assert checkpoint["metadata"]["budget_usage"]["completion_tokens_used"] == 3
    assert checkpoint["metadata"]["budget_usage"]["completion_tokens_reserved"] == 0
    assert checkpoint["metadata"]["model_calls"][-1]["status"] == "failed"


def test_functional_tasks_preserve_whole_document_and_verified_sources():
    findings, coverage, events, meta = functional_builder.build(
        MATERIALS, RULES, "crime234", "T", ["L-T-1"], chat_fn=_chat, gates=Gates()
    )
    assert len(findings) == 1
    assert {c.material_id for c in findings[0].citations} == {"T-1-1", "T-2-1"}
    assert all(c.state == "claim" and c.locator is None for c in findings[0].citations)
    assert coverage[0]["review_status"] == "draft"
    assert "verdict" not in coverage[0]
    assert coverage[0]["linked_material_ids"] == ["T-1-1", "T-2-1"]
    assert meta["element_applicability"]["elm3"]["status"] == "uncertain"
    assert meta["element_applicability"]["elm3"]["branches_complete"] is False
    assert events[-1]["payload"]["tasks"] == [
        "extract",
        "extract",
        "conflicts",
        "procedure",
        "element:elm3",
    ]
    assert all(call["phase"] not in {"rule_assignment", "assemble"} for call in meta["model_calls"])
    assert meta["fact_registry"]["schema_version"] == "builder.fact_registry.v1"
    assert meta["provider"] == "zhipu"


def test_element_gap_keeps_its_source_text_and_search_scope():
    source_text = "出库登记记载：核验清单是否归档尚未查明。"
    materials = [
        {
            "material_id": "M-1-1",
            "source_file": "handoff.txt",
            "doc_type": "登记表",
            "title": "交接登记",
            "text": source_text,
        }
    ]
    rules = {"crime234": {"elements": [{"element_id": "elm3", "desc": "交接清单归档状态"}]}}
    element_prompts = []

    def chat(role, system, user):
        assert role == "builder"
        payload = json.loads(user)
        if system == functional_builder.FACT_SYSTEM:
            paragraph = payload["paragraphs"][0]
            return _reply(
                {
                    "read_material_ids": [paragraph["material_id"]],
                    "facts": [
                        {
                            "subject": "核验清单",
                            "aspect": "归档状态",
                            "claim": source_text,
                            "kind": "unresolved",
                            "citations": [
                                {
                                    "material_id": paragraph["material_id"],
                                    "quoted_text": source_text,
                                }
                            ],
                        }
                    ],
                }
            )
        if system == functional_builder.PROCEDURE_SYSTEM:
            return _reply({"findings": []})
        if system == functional_builder.ELEMENT_SYSTEM:
            element_prompts.append(system)
            fact_id = payload["facts"][0]["fact_id"]
            finding = {
                "type": "gap",
                "statement": "在已检索范围内未发现归档结果，登记记载该状态尚未查明。",
                "severity": "medium",
                "rule_ref": payload["rule_ref"],
                "fact_ids": [fact_id],
                "remediation": "核对本案归档清单。",
            }
            return _reply(
                _element_response_from_prompt(
                    system,
                    findings=[finding],
                    fact_ids=[fact_id],
                    note="当前输入仅有一条记载归档状态尚未查明的事实。",
                )
            )
        raise AssertionError(f"Unexpected task in gap test: {system}")

    findings, drafts, _, meta = functional_builder.build(
        materials,
        rules,
        "crime234",
        "T",
        ["L-T-1"],
        chat_fn=chat,
    )

    assert len(element_prompts) == 1
    assert len(findings) == 1
    assert findings[0].type == "gap"
    assert findings[0].statement.startswith("在已检索范围内未发现")
    assert "全卷不存在" not in findings[0].statement
    assert findings[0].citations[0].material_id == "M-1-1"
    assert findings[0].citations[0].quoted_text == source_text
    assert drafts[0]["fact_ids"] == ["f0"]
    assert meta["fact_registry"]["facts"][0]["citations"][0]["quoted_text"] == source_text


def test_element_missing_analysis_stays_incomplete_without_repair_call():
    element_calls = []

    def chat(role, system, user):
        if system != functional_builder.ELEMENT_SYSTEM:
            return _chat(role, system, user)
        element_calls.append(json.loads(user))
        response = _element_response_from_prompt(
            system,
            findings=[],
            fact_ids=["f0", "f2"],
            note="左右侧各有记载，差异待核",
        )
        response.pop("analysis")
        return _reply(response)

    events = []
    with pytest.raises(functional_builder.BuilderIncompleteError) as error:
        functional_builder.build(
            MATERIALS,
            RULES,
            "crime234",
            "T",
            ["L-T-1"],
            chat_fn=chat,
            event_callback=events.append,
        )

    assert len(element_calls) == 1
    assert error.value.phase == "element:elm3"
    assert error.value.reason_code == "ValueError"
    assert error.value.checkpoint["status"] == "incomplete"
    assert error.value.checkpoint["metadata"]["model_calls"][-1]["phase"] == "element:elm3"
    assert sum(event["payload"].get("output_valid") is False for event in events) == 1
    assert events[-1]["payload"]["reason_code"] == "ValueError"


@pytest.mark.parametrize(
    "mutation",
    ["foreign_source", "invented_quote", "unread_paragraph", "duplicate_read_id", "mock"],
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
        elif mutation == "duplicate_read_id":
            data["read_material_ids"][1] = data["read_material_ids"][0]
        return _reply(data, mock=mutation == "mock")

    with pytest.raises((ValueError, RuntimeError)):
        functional_builder.build(
            MATERIALS, RULES, "crime234", "T", ["L-T-1"], chat_fn=bad_chat, gates=Gates()
        )


def test_assembly_preserves_candidates_with_different_fact_sets():
    from app.schemas import Finding

    candidates = [
        {
            "finding": Finding(type="conflict", statement="同一争点", rule_ref="R-crime234-elm3"),
            "fact_ids": ["f0", "f1"],
        },
        {
            "finding": Finding(type="conflict", statement="同一争点", rule_ref="R-crime234-elm3"),
            "fact_ids": ["f0", "f2"],
        },
    ]
    result = functional_builder._assemble(candidates)
    assert len(result) == 2


def test_invalid_procedure_output_is_not_retried_or_replaced():
    procedure_requests = []

    def chat(role, system, user):
        if system != functional_builder.PROCEDURE_SYSTEM:
            return _chat(role, system, user)
        procedure_requests.append(json.loads(user))
        return _reply(
            {
                "findings": [
                    {
                        "type": "procedure",
                        "statement": "同一登记手续待核",
                        "rule_ref": "刑诉法相关规定",
                        "fact_ids": ["f1"],
                    }
                ]
            }
        )

    events = []
    checkpoints = []
    with pytest.raises(functional_builder.BuilderIncompleteError) as error:
        functional_builder.build(
            MATERIALS,
            RULES,
            "crime234",
            "T",
            ["L-T-1"],
            chat_fn=chat,
            gates=Gates(),
            event_callback=events.append,
            checkpoint_callback=checkpoints.append,
        )

    assert len(procedure_requests) == 1
    assert error.value.phase == "procedure"
    assert error.value.reason_code == "ValueError"
    assert error.value.checkpoint["status"] == "incomplete"
    assert error.value.checkpoint["metadata"]["model_calls"][-1]["phase"] == "procedure"
    assert sum(event["payload"].get("output_valid") is False for event in events) == 1
    assert events[-1]["payload"]["status"] == "incomplete"
    assert checkpoints[-1]["status"] == "incomplete"


def test_assembly_preserves_overlapping_independent_findings():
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
    result = functional_builder._assemble(candidates)
    assert len(result) == 3


def test_assembly_collapses_exact_duplicate_candidates_once():
    from app.schemas import Finding

    candidates = [
        {
            "finding": Finding(type="conflict", statement="同一问题", rule_ref="R-X"),
            "fact_ids": ["f0", "f1"],
        }
        for _ in range(3)
    ]
    result = functional_builder._assemble(candidates)
    assert result == [candidates[0]["finding"]]


def test_incomplete_checkpoint_callback_error_does_not_mask_builder_status():
    def omit_element_analysis(role, system, user):
        if system != functional_builder.ELEMENT_SYSTEM:
            return _chat(role, system, user)
        return _reply({"findings": []})

    def fail_only_for_incomplete(checkpoint):
        if checkpoint["status"] == "incomplete":
            raise RuntimeError("offline callback failure")

    with pytest.raises(functional_builder.BuilderIncompleteError) as error:
        functional_builder.build(
            MATERIALS,
            RULES,
            "crime234",
            "T",
            ["L-T-1"],
            chat_fn=omit_element_analysis,
            checkpoint_callback=fail_only_for_incomplete,
        )

    assert error.value.phase == "element:elm3"
    assert error.value.reason_code == "ValueError"
    assert error.value.checkpoint["status"] == "incomplete"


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
    from app.agents import llm as agent_llm
    from app.agents.scoped_review import ScopedReviewResult

    real_build = functional_builder.build
    monkeypatch.setattr(
        functional_builder,
        "build",
        lambda *args, **kwargs: real_build(*args, chat_fn=_chat, gates=Gates(), **kwargs),
    )
    monkeypatch.setattr(orchestrator.reconciler, "run", lambda *args, **kwargs: [])
    observed = []

    def scoped(findings, *args, **kwargs):
        observed.extend(findings)
        assert all(c.is_verified for f in findings for c in f.citations)
        return ScopedReviewResult(findings=[], performed=True, provider="test", model="test")

    monkeypatch.setattr(orchestrator.scoped_review, "review", scoped)
    monkeypatch.setattr(
        agent_llm,
        "chat",
        lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("local test")),
    )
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
