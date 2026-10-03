"""Evidence routing must preserve counterevidence and never hide a failed sorter."""

import json
from types import SimpleNamespace

import pytest

from app.agents import coverage_review, functional_builder, scoped_review
from app.agents.llm import LLMReply
from app.jev.client import JevClient, JevError
from app.jev.context_router import CRITERIA_RELEVANCE, ContextRouter, RoutingPolicy
from app.schemas import Citation, Finding


def _router(choices, *, confidence=0.95, chat_fn=None, policy=None):
    def transport(model, state, questions, timeout_s):
        answers = {}
        for key in questions:
            target = dict(state["target"])
            if "focuses" in state:
                target["condition"] = state["focuses"][int(key[1:])]["condition"]
            choice = choices(state["passage"], target)
            probability = (
                0.5
                if choice == "uncertain" or confidence < 0.6
                else 0.95
                if choice == "related"
                else 0.02
            )
            answers[key] = {"noul": probability}
        return {
            "model": "test-jev",
            "answers": answers,
        }

    class TestRouter(ContextRouter):
        def route(self, target, items, **kwargs):
            target = {"task": "指定事实", **target}
            return super().route(target, items, **kwargs)

    return TestRouter(
        JevClient(batch_transport=transport),
        chat_fn=chat_fn,
        policy=policy or RoutingPolicy(full_context_max_items=0),
    )


def _material(mid, text, source=None):
    return {
        "material_id": mid,
        "source_file": source or mid + ".txt",
        "text": text,
        "title": mid,
        "doc_type": "书证",
    }


MATERIALS = [
    _material("M0", "乙向甲转账十万元。"),
    _material("M1", "甲向乙退回四万元。"),
    _material("M2", "到账记录更正为六万元。"),
    _material("M3", "甲35岁。"),
]


def _money_route(item, target):
    content = item["content"]
    text = content.get("text", content.get("claim", ""))
    if target.get("condition") == "年龄" or target["id"] in {"element:age", "conflicts:age"}:
        return "related" if "35" in text else "unrelated"
    return "unrelated" if "35" in text else "related"


def test_relevance_keeps_refund_correction_and_uncertainty_but_excludes_unrelated():
    router = _router(
        lambda item, _: {"M0": "related", "M1": "related", "M2": "related", "M3": "unrelated"}[
            item["id"]
        ]
    )
    packet = router.materials({"id": "money"}, MATERIALS)
    assert [m["material_id"] for m in packet.items] == ["M0", "M1", "M2"]
    assert packet.audit["excluded_count"] == 1
    assert not packet.audit["degraded"]
    assert "反驳" in CRITERIA_RELEVANCE["related"]


def test_original_citation_is_preserved_without_restoring_unrelated_same_document():
    materials = [
        _material("M0", "原记录", "doc.txt"),
        _material("M1", "同文书无关出行信息", "doc.txt"),
        _material("M2", "无关内容"),
    ]
    packet = _router(lambda *_: "unrelated").materials(
        {"id": "candidate"}, materials, pinned_ids={"M0"}
    )
    assert [m["material_id"] for m in packet.items] == ["M0"]
    assert packet.audit["document_context_ids"] == []
    assert packet.audit["decisions"][0]["pinned"]


def test_missing_source_file_does_not_expand_to_every_unknown_document():
    materials = [{"material_id": "M0", "text": "原记录"}, {"material_id": "M1", "text": "无关记录"}]
    packet = _router(lambda *_: "unrelated").materials(
        {"id": "candidate"}, materials, pinned_ids={"M0"}
    )
    assert packet.items == [materials[0]]


def test_small_case_defaults_to_full_context_and_keeps_corrections():
    calls = []

    def unavailable(*args):
        calls.append(args)
        raise TimeoutError("A small case must not need semantic trimming")

    materials = [
        _material("M0", "原始记录"),
        _material("M1", "补充更正记录"),
        {**_material("M2", "反证"), "evidence_role": "counterevidence"},
    ]
    packet = ContextRouter(
        JevClient(batch_transport=unavailable), chat_fn=unavailable
    ).materials({"id": "money", "task": "核对金额"}, materials)
    assert packet.items == materials
    assert calls == []
    assert packet.audit["mode"] == "full_context"
    assert packet.audit["calls"] == packet.audit["http_attempts"] == 0
    assert packet.audit["excluded_count"] == 0


@pytest.mark.parametrize(
    "response",
    [
        {"answers": {}},
        {"answers": {"q0": {"choice": "invented", "confidence": 1}}},
        {"answers": {"q0": {"choice": "related", "confidence": float("nan")}}},
        {"answers": {"q0": {"choice": "related", "confidence": 1}, "foreign": {}}},
    ],
)
def test_batch_rejects_missing_unknown_or_invalid_answers(response):
    client = JevClient(batch_transport=lambda *_: response)
    with pytest.raises((JevError, ValueError)):
        client.judge_many("state", {"q0": {"criteria": CRITERIA_RELEVANCE}})


def test_low_confidence_uses_marked_fallback_and_never_excludes_without_confidence():
    calls = []

    def fallback(role, system, user):
        calls.append(json.loads(user))
        return LLMReply(
            json.dumps({"decisions": [{"id": "f0", "choice": "unrelated", "confidence": 0.2}]}),
            "test",
            "fallback",
            False,
        )

    packet = _router(lambda *_: "unrelated", confidence=0.1, chat_fn=fallback).route(
        {"id": "x"}, [{"id": "f0"}]
    )
    assert packet.items == [{"id": "f0"}]
    assert packet.audit["degraded"] and len(calls) == 1


def test_network_and_fallback_failure_retain_every_item_with_failure_audit():
    def unavailable(*_):
        raise TimeoutError()

    router = ContextRouter(
        JevClient(batch_transport=unavailable),
        chat_fn=unavailable,
        policy=RoutingPolicy(full_context_max_items=0),
    )
    items = [{"id": "f0"}, {"id": "f1"}]
    packet = router.route({"id": "x", "task": "具体问题"}, items)
    assert packet.items == items
    assert packet.audit["degraded"]
    assert packet.audit["calls"] == 3
    assert all(row["engine"] == "retain_on_failure" for row in packet.audit["decisions"])


def test_fallback_cannot_invent_ids_or_remove_items_by_omission():
    def unavailable(*_):
        raise TimeoutError()

    def fallback(*_):
        return LLMReply(
            '{"decisions":[{"id":"foreign","choice":"unrelated","confidence":1}]}',
            "test",
            "fallback",
            False,
        )

    router = ContextRouter(
        JevClient(batch_transport=unavailable),
        chat_fn=fallback,
        policy=RoutingPolicy(full_context_max_items=0),
    )
    packet = router.route({"id": "x", "task": "具体问题"}, [{"id": "f0"}])
    assert packet.items == [{"id": "f0"}]
    assert "fallback_failed" in packet.audit["reason"]


def test_coverage_preserves_cited_dependencies_even_when_other_rule_candidate_is_selected():
    findings = [
        {
            "finding_id": "F1",
            "rule_ref": "R-X-other",
            "statement": "退款解释",
            "citations": [{"material_id": "M1", "quoted_text": MATERIALS[1]["text"]}],
        }
    ]
    router = _router(lambda item, _: "related" if item["kind"] == "finding" else "unrelated")
    context, audit = router.coverage("X", {"element_id": "money"}, {}, MATERIALS, findings, [])
    assert context["all_final_findings"] == findings
    assert context["all_materials"] == [MATERIALS[1]]
    assert audit["dependency_material_ids"] == ["M1"]


def test_specialist_receives_only_its_packet_and_gate_does_not_get_whole_case():
    rules = {
        "X": {
            "elements": [
                {"element_id": "money", "desc": "收付金额"},
                {"element_id": "age", "desc": "年龄"},
            ]
        }
    }
    seen = {}

    def chat(role, system, user):
        payload = json.loads(user)
        if system == functional_builder.FACT_SYSTEM:
            paragraphs = payload["paragraphs"]
            response = {
                "read_material_ids": [p["material_id"] for p in paragraphs],
                "facts": [
                    {
                        "subject": "甲",
                        "aspect": "年龄" if "35" in p["text"] else "金额",
                        "claim": p["text"],
                        "kind": "number",
                        "citations": [{"material_id": p["material_id"], "quoted_text": p["text"]}],
                    }
                    for p in paragraphs
                ],
            }
        elif system == functional_builder.ELEMENT_SYSTEM:
            eid = payload["element"]["element_id"]
            seen[eid] = payload["facts"]
            response = {
                "findings": [],
                "analysis": {
                    "fact_ids": [f["fact_id"] for f in payload["facts"]],
                    "note": "按包内材料核对",
                },
            }
        elif system == functional_builder.RULE_SYSTEM:
            response = {"assignments": []}
        elif system == functional_builder.MERGE_SYSTEM:
            response = {"duplicate_groups": []}
        else:
            if system == functional_builder.CONFLICT_SYSTEM:
                assert [f["fact_id"] for f in payload["facts"]] == ["f0", "f1", "f2"]
            response = {"findings": []}
        return LLMReply(json.dumps(response, ensure_ascii=False), "test", "model", False)

    digests = []

    class Gates:
        def coverage_verdict(self, desc, digest):
            digests.append(json.loads(digest))
            return SimpleNamespace(
                choice="partial", engine="test", degraded=False, degrade_reason=""
            )

    _, _, events, _ = functional_builder.build(
        MATERIALS,
        rules,
        "X",
        "test",
        ["L1", "L2"],
        chat_fn=chat,
        gates=Gates(),
        router=_router(_money_route),
    )
    assert [f["fact_id"] for f in seen["money"]] == ["f0", "f1", "f2"]
    assert [f["fact_id"] for f in seen["age"]] == ["f3"]
    assert [m["material_id"] for m in digests[0]["all_materials"]] == ["M0", "M1", "M2"]
    assert digests[1]["all_materials"] == [MATERIALS[3]]
    assert any(event["payload"].get("mode") == "context_routing" for event in events)


def test_candidate_auditor_receives_refund_and_correction_but_not_age():
    finding = Finding(
        type="conflict",
        statement="收付金额待核",
        rule_ref="R-X-money",
        citations=[Citation(material_id="M0", quoted_text=MATERIALS[0]["text"])],
    )
    seen = []

    def chat(role, system, user):
        seen.append(json.loads(user))
        raise RuntimeError("stop after checking request")

    result = scoped_review.review(
        [finding],
        MATERIALS,
        {"X": {"elements": []}},
        "X",
        chat_fn=chat,
        router=_router(_money_route),
    )
    assert [m["material_id"] for m in seen[0]["selected_excerpts"]] == ["M0", "M1", "M2"]
    assert not result.performed and result.findings == []
    assert result.pending[0]["verdict"] == "unverified"
    assert result.routing_events[0]["payload"]["excluded_count"] == 1


def test_coverage_auditor_and_returned_gate_context_share_the_same_packet():
    seen = []

    def chat(role, system, user):
        seen.append(json.loads(user))
        raise RuntimeError("stop after checking request")

    rules = {
        "X": {
            "elements": [
                {"element_id": "money", "desc": "金额"},
                {"element_id": "age", "desc": "年龄"},
            ]
        }
    }
    result = coverage_review.review(
        [{"element_id": "money", "verdict": "partial", "note": "待核"}],
        MATERIALS,
        rules,
        "X",
        [],
        [],
        chat_fn=chat,
        router=_router(_money_route),
    )
    assert seen[0]["all_materials"] == MATERIALS[:3]
    assert seen[0]["current_crime_rules"]["elements"] == rules["X"]["elements"][:1]
    assert result.contexts["money"]["all_materials"] == MATERIALS[:3]
    assert not result.performed
