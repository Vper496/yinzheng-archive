"""Shared routing must reuse valid judgments without mixing cases or losing counterevidence."""

import json

from app.agents.llm import LLMReply
from app.jev.client import JevClient
from app.jev.context_router import ContextRouter, RoutingPolicy


def client(seen):
    def send(model, state, questions, timeout):
        seen.append((state, questions))
        return {
            "answers": {
                key: {
                    "noul": 0.98
                    if state["focuses"][int(key[1:])]["condition"]
                    in state["passage"]["content"]["text"]
                    else 0.02
                }
                for key in questions
            }
        }

    return JevClient(batch_transport=send)


def test_index_batches_distinct_conditions_and_shares_between_specialists():
    seen = []
    router = ContextRouter(
        client(seen),
        policy=RoutingPolicy(focuses_per_request=2, full_context_max_items=0),
    )
    items = [{"id": "f0", "content": {"text": "年龄；退款"}}]
    targets = [
        {"id": "conflicts:age", "element_rule": {"desc": "年龄"}},
        {"id": "conflicts:money", "element_rule": {"checks": ["转账", "退款"]}},
    ]
    audit = router.prepare(targets, items)
    assert len(seen) == audit["calls"] == 2
    for target in targets:
        packet = router.route(target, items)
        assert packet.items == items and packet.audit["calls"] == 0
        assert packet.audit["cache_hits"] > 0
    assert len(seen) == 2


def test_changed_material_or_condition_and_another_case_get_fresh_judgments():
    seen = []
    model = client(seen)
    policy = RoutingPolicy(full_context_max_items=0)
    router = ContextRouter(model, policy=policy)
    target = {"task": "年龄"}
    items = [{"id": "f0", "content": {"text": "年龄"}}]
    assert router.route(target, items).items
    assert router.route(target, [{"id": "f0", "content": {"text": "晴天"}}]).items == []
    assert router.route({"task": "退款"}, items).items == []
    assert ContextRouter(model, policy=policy).route(target, items).items
    assert len(seen) == 4


def test_invalid_answer_never_enters_index():
    seen = []

    def send(model, state, questions, timeout):
        seen.append(1)
        return {
            "answers": {key: {"noul": "invalid" if len(seen) == 1 else 0.02} for key in questions}
        }

    router = ContextRouter(
        JevClient(batch_transport=send),
        chat_fn=lambda *_: (_ for _ in ()).throw(RuntimeError()),
        policy=RoutingPolicy(full_context_max_items=0),
    )
    items = [{"id": "f0", "content": {"text": "材料"}}]
    assert router.route({"task": "年龄"}, items).items
    assert router.route({"task": "年龄"}, items).items == []
    assert len(seen) == 2


def test_relation_cache_keeps_remote_correction_across_tasks():
    seen = []

    def send(model, state, questions, timeout):
        seen.append((state, questions))
        return {
            "answers": {
                key: {"noul": 0.99 if key.endswith("correction") else 0.02} for key in questions
            }
        }

    router = ContextRouter(
        JevClient(batch_transport=send), policy=RoutingPolicy(full_context_max_items=0)
    )
    materials = [
        {"material_id": "M0", "source_file": "a", "text": "十万元"},
        {"material_id": "M1", "source_file": "a", "text": "前述更正为六万元"},
    ]
    for task in ("conflicts:money", "element:money"):
        packet = router.materials({"id": task, "task": "金额"}, materials, pinned_ids={"M0"})
        assert packet.items == materials
    assert len(seen) == 2
    assert packet.audit["calls"] == 0


def test_valid_fallback_is_reused_but_uncertain_fallback_is_not():
    for choice in ("related", "uncertain"):
        calls = []

        def fallback(role, system, user, calls=calls, choice=choice):
            calls.append(user)
            return LLMReply(
                json.dumps({"decisions": [{"id": "f0", "choice": choice, "confidence": 0.95}]}),
                "test",
                "test",
                False,
            )

        model = JevClient(
            batch_transport=lambda model, state, questions, timeout: {
                "answers": {key: {"noul": 0.5} for key in questions}
            }
        )
        router = ContextRouter(
            model, chat_fn=fallback, policy=RoutingPolicy(full_context_max_items=0)
        )
        for label in ("conflicts:money", "element:money"):
            packet = router.route(
                {"id": label, "task": "金额"}, [{"id": "f0", "content": {"text": "到账说明"}}]
            )
            assert packet.items
        assert len(calls) == (1 if choice == "related" else 2)
