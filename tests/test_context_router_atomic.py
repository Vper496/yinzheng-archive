"""Routing isolation, bridge recall and failures that must not erase evidence."""

import json

import pytest

from app.agents.llm import LLMReply
from app.jev.client import JevClient, JevError
from app.jev.context_router import ContextRouter, RoutingPolicy


def _client(decide, seen=None):
    def transport(model, state, questions, timeout):
        if seen is not None:
            seen.append((state, questions, timeout))
        return {"answers": {key: {"noul": decide(state, key)} for key in questions}}

    return JevClient(batch_transport=transport)


def _no_fallback(*args):
    raise RuntimeError("Fallback is unavailable in this test")


def _router(client, chat_fn=None, *, policy=None):
    return ContextRouter(
        client,
        chat_fn=chat_fn,
        policy=policy or RoutingPolicy(full_context_max_items=0),
    )


def _materials():
    return [
        {"material_id": "M0", "source_file": "a", "text": "乙向甲转账十万元"},
        {"material_id": "M1", "source_file": "a", "text": "今天晴天"},
        {"material_id": "M2", "source_file": "a", "text": "前述记录更正，实际实收六万元"},
        {"material_id": "M3", "source_file": "b", "text": "同案甲35岁"},
    ]


def test_small_structured_states_and_atomic_paths_do_not_contain_full_case():
    seen = []
    router = _router(_client(lambda state, key: 0.02, seen), chat_fn=_no_fallback)
    target = {
        "id": "money",
        "element_rule": {
            "desc": "实收金额",
            "checks": ["是否退款", "付款对象"],
            "required_evidence": [{"type": "转账记录", "desc": "实际转账"}],
            "law_basis": "不作为相关性问题",
        },
    }
    packet = router.materials(target, _materials())
    assert packet.items == []
    assert len(seen) == 4
    for state, questions, timeout in seen:
        assert len(state["focuses"]) == 4 and "items" not in state
        assert "law_basis" not in json.dumps(state, ensure_ascii=False)
        assert timeout == 2.0
        assert all(q["type"] == "noul" for q in questions.values())
        assert all("`passage.content`" in q["instructions"] for q in questions.values())
    assert all("confidence" not in row for row in packet.audit["decisions"])


def test_remote_same_document_correction_is_restored_by_explicit_bridge():
    seen = []

    def decide(state, key):
        mid = state["passage"]["id"]
        return 0.98 if "anchors" in state and mid == "M2" and key.endswith("correction") else 0.02

    packet = _router(_client(decide, seen)).materials(
        {"task": "甲的实收金额"}, _materials(), pinned_ids={"M0"}
    )
    assert [m["material_id"] for m in packet.items] == ["M0", "M2"]
    assert packet.audit["document_context_ids"] == []
    correction = next(row for row in packet.audit["decisions"] if row["id"] == "M2")
    assert [j["layer"] for j in correction["judgments"]] == ["focus", "bridge"]
    assert correction["probabilities"]["0:b0_correction"] == 0.98
    assert correction["probabilities"]["0:b0_source"] == 0.02
    assert not packet.audit["degraded"]
    assert all(s["passage"]["id"] != "M0" for s, _, _ in seen)


def test_low_probability_is_no_and_middle_probability_uses_only_uncertain_items():
    fallback_seen = []

    def fallback(role, system, user):
        data = json.loads(user)
        fallback_seen.append(data)
        return LLMReply(
            json.dumps({"decisions": [{"id": "M2", "choice": "related", "confidence": 0.9}]}),
            "test",
            "model",
            False,
        )

    packet = _router(
        _client(lambda state, key: 0.5 if state["passage"]["id"] == "M2" else 0.02),
        chat_fn=fallback,
    ).materials({"task": "金额"}, _materials())
    assert [m["material_id"] for m in packet.items] == ["M2"]
    assert [i["id"] for i in fallback_seen[0]["items"]] == ["M2"]
    assert packet.audit["fallback_calls"] == 1 and packet.audit["degraded"]


@pytest.mark.parametrize("value", [None, True, "0.95", -0.1, 1.1, float("nan"), float("inf")])
def test_noul_invalid_probability_is_rejected(value):
    client = JevClient(batch_transport=lambda *_: {"answers": {"r": {"noul": value}}})
    with pytest.raises(JevError):
        client.evaluate_many({"text": "原文"}, {"r": {"type": "noul"}})


def test_noul_does_not_borrow_choice_confidence():
    client = JevClient(batch_transport=lambda *_: {"answers": {"r": {"noul": 0.05}}})
    answer = client.evaluate_many({}, {"r": {"type": "noul"}})["r"]
    assert answer.noul == 0.05 and not hasattr(answer, "confidence")


def test_budget_never_truncates_or_drops_oversized_evidence():
    seen = []
    router = _router(
        _client(lambda *_: 0.02, seen),
        chat_fn=_no_fallback,
        policy=RoutingPolicy(max_state_bytes=1200, max_calls=1, full_context_max_items=0),
    )
    materials = _materials() + [{"material_id": "large", "text": "甲" * 3000}]
    packet = router.materials({"task": "金额"}, materials)
    assert packet.audit["calls"] <= 1
    assert materials[-1] in packet.items
    assert packet.audit["degraded"]
    assert all(
        len(json.dumps(state, ensure_ascii=False).encode("utf-8")) <= 1200 for state, _, _ in seen
    )


def test_failure_is_local_and_does_not_undo_confident_other_decisions():
    def transport(model, state, questions, timeout):
        if state["passage"]["id"] == "M2":
            raise TimeoutError()
        return {"answers": {key: {"noul": 0.02} for key in questions}}

    packet = _router(JevClient(batch_transport=transport), chat_fn=_no_fallback).materials(
        {"task": "金额"}, _materials()
    )
    assert [m["material_id"] for m in packet.items] == ["M2"]
    assert packet.audit["degraded"]


def test_focus_chunks_preserve_a_relevant_last_condition():
    seen = []
    packet = _router(
        _client(
            lambda state, key: (
                0.99 if "最后一个条件" in json.dumps(state["focuses"], ensure_ascii=False) else 0.02
            ),
            seen,
        ),
        policy=RoutingPolicy(focuses_per_request=2, full_context_max_items=0),
    ).route(
        {"element_rule": {"checks": ["条件一", "条件二", "最后一个条件"]}},
        [{"id": "f", "content": {"claim": "对应最后一个条件"}}],
    )
    assert packet.items and len(seen) == 2


def test_bridge_failure_retains_record_and_pinned_source_without_full_document():
    def transport(model, state, questions, timeout):
        if "anchors" in state and state["passage"]["id"] == "M2":
            raise TimeoutError()
        return {"answers": {key: {"noul": 0.02} for key in questions}}

    packet = _router(JevClient(batch_transport=transport), chat_fn=_no_fallback).materials(
        {"task": "金额"}, _materials(), pinned_ids={"M0"}
    )
    assert [m["material_id"] for m in packet.items] == ["M0", "M2"]


def test_missing_focus_stays_visible_and_does_not_guess_from_target_id():
    seen = []
    packet = _router(_client(lambda *_: 0.02, seen)).materials({"id": "money"}, _materials())
    assert packet.items == _materials() and seen == []
    assert "missing_explicit_focus" in packet.audit["reason"]


def test_scoped_rule_wrapper_keeps_each_existing_check():
    seen = []
    packet = _router(_client(lambda *_: 0.02, seen)).route(
        {
            "candidate": {"statement": "数量差异"},
            "rule": {"element": {"desc": "涉案物品", "checks": ["物品身份"]}},
        },
        [{"id": "f", "content": {"text": "材料"}}],
    )
    assert len(packet.audit["focuses"]) == 3


def test_concurrency_is_bounded_and_selection_order_is_stable():
    import threading
    import time

    lock = threading.Lock()
    active = peak = 0

    def decide(state, key):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.01)
        with lock:
            active -= 1
        return 0.98

    items = [{"id": str(i), "content": {"claim": "金额"}} for i in range(9)]
    packet = _router(
        _client(decide), policy=RoutingPolicy(workers=2, full_context_max_items=0)
    ).route(
        {"task": "金额"}, items
    )
    assert peak == 2 and packet.items == items


def test_uncertain_anchor_is_retained_but_cannot_recruit_unrelated_paragraphs():
    seen = []

    def fallback(*_):
        return LLMReply(
            '{"decisions":[{"id":"M0","choice":"related","confidence":0.4}]}',
            "test",
            "model",
            False,
        )

    packet = _router(
        _client(lambda state, key: 0.5 if state["passage"]["id"] == "M0" else 0.02, seen),
        chat_fn=fallback,
    ).materials({"task": "金额"}, _materials())
    assert [m["material_id"] for m in packet.items] == ["M0"]
    assert packet.audit["decisions"][0]["choice"] == "uncertain"
    assert all("anchors" not in state for state, _, _ in seen)


def test_fallback_resolves_anchor_before_remote_correction_is_checked():
    def fallback(*_):
        return LLMReply(
            '{"decisions":[{"id":"M0","choice":"related","confidence":0.95}]}',
            "test",
            "model",
            False,
        )

    def decide(state, key):
        if state["passage"]["id"] == "M0":
            return 0.5
        if "anchors" in state and state["passage"]["id"] == "M2" and key.endswith("correction"):
            return 0.99
        return 0.02

    packet = _router(_client(decide), chat_fn=fallback).materials(
        {"task": "金额"}, _materials()
    )
    assert [m["material_id"] for m in packet.items] == ["M0", "M2"]
    assert packet.audit["decisions"][2]["judgments"][1]["anchor_ids"] == ["M0"]


def test_structured_citations_counterevidence_corrections_and_dependencies_are_pinned():
    items = [
        {"id": "base", "kind": "material", "content": {"material_id": "M0", "text": "原始记录"}},
        {
            "id": "cited-finding",
            "kind": "finding",
            "content": {
                "finding_id": "F1",
                "citations": [{"material_id": "M0", "quoted_text": "原始记录"}],
            },
        },
        {
            "id": "counterevidence",
            "kind": "material",
            "content": {"material_id": "M2", "evidence_role": "counterevidence"},
        },
        {
            "id": "correction",
            "kind": "material",
            "content": {
                "material_id": "M3",
                "evidence_role": "correction",
                "correction_of": "M0",
            },
        },
        {
            "id": "supplement",
            "kind": "material",
            "content": {
                "material_id": "M4",
                "evidence_role": "supplement",
                "supplement_to": "M0",
            },
        },
        {"id": "source", "kind": "material", "content": {"material_id": "M5"}},
        {
            "id": "explicit-dependent",
            "kind": "finding",
            "content": {"finding_id": "F2", "source_ids": ["M5"]},
        },
        {"id": "loose", "kind": "material", "content": {"material_id": "M6"}},
    ]
    packet = _router(
        _client(lambda *_: 0.02), policy=RoutingPolicy(full_context_max_items=0)
    ).route({"task": "待核事实"}, items)

    retained = {item["id"] for item in packet.items}
    assert retained == {
        "base",
        "cited-finding",
        "counterevidence",
        "correction",
        "supplement",
        "source",
        "explicit-dependent",
    }
    pinned = {row["id"] for row in packet.audit["decisions"] if row["pinned"]}
    assert retained - {"loose"} == pinned
    assert packet.audit["excluded_count"] == 1


def test_review_call_budget_is_shared_across_route_invocations():
    calls = []
    router = _router(
        _client(lambda *_: calls.append(1) or 0.02),
        policy=RoutingPolicy(max_calls=1, full_context_max_items=0),
    )
    first = router.route(
        {"task": "第一个检查点"}, [{"id": "f0", "content": {"text": "旧内容"}}]
    )
    second_item = {"id": "f0", "content": {"text": "变更后的内容"}}
    second = router.route({"task": "第二个检查点"}, [second_item])

    assert first.items == []
    assert second.items == [second_item]
    assert calls == [1]
    assert second.audit["calls"] == 0
    assert second.audit["review_calls_used"] == 1
    assert second.audit["incomplete"]
    assert "call_budget" in second.audit["incomplete_reason"]


def test_review_deadline_is_shared_across_route_invocations(monkeypatch):
    from types import SimpleNamespace

    import app.jev.context_router as context_router_module

    clock = [10.0]
    monkeypatch.setattr(
        context_router_module, "time", SimpleNamespace(monotonic=lambda: clock[0])
    )
    calls = []

    def decide(*_):
        calls.append(1)
        clock[0] += 5.5
        return 0.02

    router = _router(
        _client(decide),
        policy=RoutingPolicy(max_review_seconds=5.0, full_context_max_items=0),
    )
    first = router.route(
        {"task": "第一个检查点"}, [{"id": "f0", "content": {"text": "旧内容"}}]
    )
    second_item = {"id": "f0", "content": {"text": "变更后的内容"}}
    second = router.route({"task": "第二个检查点"}, [second_item])

    assert first.items == []
    assert second.items == [second_item]
    assert calls == [1]
    assert second.audit["calls"] == 0
    assert second.audit["incomplete"]
    assert "review_deadline" in second.audit["incomplete_reason"]
