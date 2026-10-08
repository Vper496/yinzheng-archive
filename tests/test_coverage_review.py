"""Offline regressions for the current fact-ID coverage review contract."""

import json
from dataclasses import dataclass

import pytest

from app.agents.coverage_review import PROMPT_VERSION, SYSTEM, review
from app.review_context import checked_coverage_choice
from app.rules.coverage import SCHEMA_VERSION

pytestmark = pytest.mark.usefixtures("retain_context_routes")


@dataclass
class Reply:
    content: str
    provider: str = "test-auditor"
    model: str = "test-model"
    mock: bool = False


def _material(material_id: str = "M-1", text: str = "原文确认主体身份。") -> dict:
    return {
        "material_id": material_id,
        "source_file": f"{material_id}.txt",
        "doc_type": "书证",
        "title": material_id,
        "text": text,
    }


def _registry(materials: list[dict]) -> dict:
    quotes = []
    facts = []
    for index, material in enumerate(materials):
        quote = {
            "quote_id": f"Q{index}",
            "material_id": material["material_id"],
            "quoted_text": material["text"],
            "source_match_status": "verbatim",
        }
        quotes.append(quote)
        facts.append(
            {
                "fact_id": f"F{index}",
                "claim": material["text"],
                "citations": [quote],
            }
        )
    return {"schema_version": "builder.fact_registry.v1", "quotes": quotes, "facts": facts}


def _element(element_id: str = "elm1") -> dict:
    return {
        "element_id": element_id,
        "desc": "涉案主体身份事实",
        "law_basis": "测试规则仅作非权威文字线索",
        "required_evidence": [{"type": "身份材料", "desc": "核验主体身份"}],
        "checks": ["确认主体身份事实"],
    }


def _rules(element: dict) -> dict:
    return {"crime-test": {"elements": [element]}}


def _coverage(element_id: str = "elm1", fact_ids: list[str] | None = None) -> dict:
    return {
        "element_id": element_id,
        "verdict": "covered",
        "note": "旧说明不作为当前结论",
        "fact_ids": ["F0"] if fact_ids is None else fact_ids,
    }


def _response_for_request(user: str, *, requirement_status: str = "unknown") -> dict:
    request = json.loads(user)
    facts = request["facts"]
    quote_ids = [citation["quote_id"] for citation in facts[0]["citations"]] if facts else []
    refs = [item["reference_id"] for item in request["evidence_catalog"]]
    if not refs:
        refs = [item["id"] for item in request["common_requirements"]]
    fact_links = (
        [
            {
                "fact_id": facts[0]["fact_id"],
                "relation": "supports",
                "reference_ids": refs[:1],
                "quote_ids": quote_ids[:1],
            }
        ]
        if facts and refs
        else []
    )
    branch_states = [
        {
            "branch_id": branch["id"],
            "trigger_status": "unknown",
            "fact_ids": [],
            "quote_ids": [],
        }
        for branch in request["branches"]
    ]
    requirements = list(request["common_requirements"])
    for branch in request["branches"]:
        requirements.extend(branch["requirements"])
        for group in branch["alternatives"]:
            for option in group["options"]:
                requirements.extend(option["requirements"])
    requirement_states = []
    for requirement in requirements:
        supported = requirement_status == "supported" and bool(facts and quote_ids)
        requirement_states.append(
            {
                "requirement_id": requirement["id"],
                "status": requirement_status,
                "fact_ids": [facts[0]["fact_id"]] if supported else [],
                "quote_ids": quote_ids[:1] if supported else [],
            }
        )
    return {
        "element_id": request["element_id"],
        "fact_links": fact_links,
        "branch_states": branch_states,
        "requirement_states": requirement_states,
    }


def _review(
    *,
    element: dict | None = None,
    materials: list[dict] | None = None,
    coverage: list[dict] | None = None,
    findings: list[dict] | None = None,
    pending: list[dict] | None = None,
    reply_factory=None,
):
    materials = [_material()] if materials is None else materials
    element = _element() if element is None else element
    coverage = [_coverage()] if coverage is None else coverage
    calls = []

    def fake_chat(role, system, user, **kwargs):
        assert role == "auditor"
        calls.append({"system": system, "user": json.loads(user), "options": kwargs})
        if reply_factory is None:
            data = _response_for_request(user)
            return Reply(json.dumps(data, ensure_ascii=False))
        return reply_factory(user, kwargs)

    result = review(
        coverage,
        materials,
        _rules(element),
        "crime-test",
        [] if findings is None else findings,
        [] if pending is None else pending,
        chat_fn=fake_chat,
        fact_registry=_registry(materials),
    )
    return result, calls


def test_unreviewed_rule_keeps_verdict_null_after_successful_fact_id_review():
    result, calls = _review()

    assert PROMPT_VERSION == "coverage-review-v2-explicit-output-contract"
    assert "只返回ID，代码将回填原文" in SYSTEM
    assert len(calls) == result.calls == 1
    assert calls[0]["user"]["rule_status"] == "legacy_unreviewed"
    assert calls[0]["user"]["branches"] == []
    assert calls[0]["user"]["common_requirements"] == []
    assert result.reviews[0].status == "success"
    assert result.coverage[0]["verdict"] is None
    assert result.coverage[0]["previous_value"] == "covered"
    assert result.coverage[0]["coverage_state"] == "unverified"
    assert result.aggregation["elm1"]["rule_status"] == "legacy_unreviewed"
    assert result.aggregation["elm1"]["obligations"] == []
    assert result.coverage[0]["human_approval"] == {"status": "pending", "required": True}
    payload = {
        "element_rule": _element(),
        "fact_registry": _registry([_material()]),
        "coverage_requirements": result.aggregation["elm1"]["coverage_requirements"],
    }
    assert checked_coverage_choice("covered", payload)[0] == "unverified"


def test_human_reviewed_requirement_uses_only_source_checked_quote_ids():
    source_quote = "涉案主体应具备自然人身份。"
    element = {
        **_element(),
        "law_basis": f"测试法规定：{source_quote}",
        "coverage_review": {
            "schema_version": SCHEMA_VERSION,
            "law_version": "test-v1",
            "source_refs": ["test-law-1"],
            "branches_exhaustive": True,
            "review": {
                "status": "human_approved",
                "reviewer": "offline-reviewer",
                "reviewed_at": "2026-10-03",
            },
            "common_requirements": [
                {
                    "id": "identity",
                    "kind": "fact",
                    "statement": "主体身份已确认",
                    "source_quote": source_quote,
                }
            ],
            "branches": [],
        },
    }
    material = _material(text="身份登记记载，程某为自然人。")

    def supported_reply(user, _kwargs):
        return Reply(
            json.dumps(
                _response_for_request(user, requirement_status="supported"), ensure_ascii=False
            )
        )

    result, calls = _review(
        element=element,
        materials=[material],
        coverage=[_coverage(fact_ids=["F0"])],
        reply_factory=supported_reply,
    )

    aggregation = result.aggregation["elm1"]
    assert len(calls) == 1
    assert result.reviews[0].status == "success"
    assert result.coverage[0]["verdict"] == "covered"
    assert result.coverage[0]["coverage_state"] == "aggregated"
    assert aggregation["obligations"][0]["source_quote"] == source_quote
    assert aggregation["obligations"][0]["fact_ids"] == ["F0"]
    assert aggregation["obligations"][0]["quote_ids"] == ["Q0"]
    assert aggregation["fact_links"][0]["citations"][0]["quote"] == material["text"]
    assert aggregation["fact_links"][0]["citations"][0]["source_match_status"] == "verbatim"
    assert result.coverage[0]["human_approval"] == {"status": "pending", "required": True}


def test_global_inventory_is_complete_and_candidate_effects_remain_unverified():
    finding = {
        "finding_id": "F-1",
        "type": "gap",
        "statement": "核验主体身份",
        "rule_ref": "R-crime-test-elm1",
        "affected_rule_refs": ["R-crime-test-elm1"],
        "related_effects": [{"rule_ref": "R-crime-test-elm1", "source_witness_ids": ["Q0"]}],
    }
    candidate = {
        "candidate_id": "q7",
        "original_finding": {
            "type": "gap",
            "statement": "身份仍待核",
            "rule_ref": "R-crime-test-elm1",
        },
        "affected_rule_refs": ["R-crime-test-elm1"],
    }
    result, calls = _review(findings=[finding], pending=[candidate])

    context = result.contexts["elm1"]
    aggregation = result.aggregation["elm1"]
    assert len(calls) == 1
    assert "all_final_findings" not in calls[0]["user"]
    assert "all_pending" not in calls[0]["user"]
    assert "F-1" not in json.dumps(calls[0]["user"])
    assert "q7" not in json.dumps(calls[0]["user"])
    assert [item["finding_id"] for item in context["all_final_findings"]] == ["F-1"]
    assert [item["candidate_id"] for item in context["all_pending"]] == ["q7"]
    assert aggregation["related_findings"] == []
    assert aggregation["related_pending"] == []
    assert all(
        item["association_status"] == "unverified" for item in aggregation["unverified_effects"]
    )
    assert "全案最终问题共1条：F-1" in result.coverage[0]["note"]
    assert "待核共1条：q7" in result.coverage[0]["note"]
    assert "待核提议关联" in result.coverage[0]["note"]


@pytest.mark.parametrize(
    ("mutation", "expected_error"),
    [
        ("unknown_fact", "builder_fact_id_not_in_registry"),
        ("nonverbatim_quote", "quote_not_verbatim_in_material"),
    ],
)
def test_invalid_builder_fact_or_source_quote_fails_before_model_call(mutation, expected_error):
    materials = [_material()]
    coverage = [_coverage(fact_ids=["F404"] if mutation == "unknown_fact" else ["F0"])]
    registry = _registry(materials)
    if mutation == "nonverbatim_quote":
        registry["quotes"][0]["quoted_text"] = "原文中没有的引文"
        registry["facts"][0]["citations"][0]["quoted_text"] = "原文中没有的引文"

    calls = []

    def fake_chat(*args, **kwargs):
        calls.append((args, kwargs))
        return Reply("{}")

    result = review(
        coverage,
        materials,
        _rules(_element()),
        "crime-test",
        [],
        [],
        chat_fn=fake_chat,
        fact_registry=registry,
    )

    assert calls == []
    assert result.reviews[0].status == "failed"
    assert result.reviews[0].error == expected_error
    assert result.coverage[0]["verdict"] is None
    assert result.coverage[0]["coverage_state"] == "unverified"


@pytest.mark.parametrize(
    ("mutation", "expected_error"),
    [
        ("fact_id", "invalid_fact_link"),
        ("quote_id", "invalid_semantic_quote_reference"),
        ("global_inventory", "unexpected_semantic_output_fields"),
    ],
)
def test_model_cannot_invent_fact_quotes_or_global_inventory_without_retry(
    mutation, expected_error
):
    calls = []

    def reply_factory(user, kwargs):
        response = _response_for_request(user)
        link = response["fact_links"][0]
        if mutation == "fact_id":
            link["fact_id"] = "F404"
        elif mutation == "quote_id":
            link["quote_ids"] = ["Q404"]
        else:
            response["all_final_findings"] = [{"finding_id": "F-HALLUCINATED"}]
        calls.append(kwargs)
        return Reply(json.dumps(response, ensure_ascii=False))

    result, outer_calls = _review(reply_factory=reply_factory)

    assert len(calls) == len(outer_calls) == 1
    assert calls[0]["max_attempts"] == 1
    assert result.reviews[0].status == "failed"
    assert result.reviews[0].error == expected_error
    assert result.coverage[0]["verdict"] is None
    assert result.coverage[0]["coverage_state"] == "unverified"


@pytest.mark.parametrize(
    ("content", "expected_error"),
    [
        ("not JSON", "Expecting value"),
        (
            '{"element_id":"elm1","element_id":"elm1","fact_links":[],'
            '"branch_states":[],"requirement_states":[]}',
            "duplicate_json_key",
        ),
    ],
)
def test_invalid_json_is_strictly_failed_without_format_repair(content, expected_error):
    calls = []

    def fake_chat(role, system, user, **kwargs):
        calls.append({"role": role, "system": system, "user": user, "kwargs": kwargs})
        return Reply(content)

    result, _ = _review(
        reply_factory=lambda user, kwargs: fake_chat(
            "auditor", "captured by outer helper", user, **kwargs
        )
    )

    assert len(calls) == result.calls == 1
    assert calls[0]["kwargs"]["max_attempts"] == 1
    assert calls[0]["role"] == "auditor"
    assert result.reviews[0].status == "failed"
    assert expected_error in result.reviews[0].error
    assert result.coverage[0]["verdict"] is None


def test_duplicate_final_result_ids_block_review_before_call():
    finding = {"finding_id": "F-DUP", "statement": "同一问题"}
    result, calls = _review(findings=[finding, finding])

    assert calls == []
    assert result.reviews[0].status == "failed"
    assert result.reviews[0].error == "result_snapshot_unavailable"
    assert result.coverage[0]["verdict"] is None
    assert result.coverage[0]["previous_value"] == "covered"
    assert result.aggregation["elm1"]["coverage_state"] == "unverified"


def test_unknown_element_failure_does_not_hide_another_element_review():
    materials = [_material()]
    coverage = [_coverage("elm1"), _coverage("bad-element")]
    calls = []

    def fake_chat(role, system, user, **kwargs):
        calls.append(json.loads(user)["element_id"])
        return Reply(json.dumps(_response_for_request(user), ensure_ascii=False))

    result = review(
        coverage,
        materials,
        _rules(_element("elm1")),
        "crime-test",
        [],
        [],
        chat_fn=fake_chat,
        fact_registry=_registry(materials),
    )

    assert calls == ["elm1"]
    assert result.reviews[0].status == "success"
    assert result.reviews[1].status == "failed"
    assert result.coverage[0]["verdict"] is None
    assert result.coverage[1]["verdict"] is None
    assert result.state == "incomplete"
