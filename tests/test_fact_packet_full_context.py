"""Atomic card counts must not make a small complete dossier require trimming."""

from app.jev.context_router import ContextRouter, RoutingPolicy
from tests.test_context_router import _material, _router


def _facts(count=67):
    return [
        {
            "id": f"f{i}",
            "kind": "fact",
            "content": {
                "fact_id": f"f{i}",
                "claim": f"事实{i}",
                "citations": [{"material_id": f"M{i % 14}", "quoted_text": f"事实{i}"}],
            },
        }
        for i in range(count)
    ]


def test_67_fact_cards_from_14_materials_pass_whole_without_decision_requests():
    calls = []
    router = _router(lambda *args: calls.append(args) or "related", policy=RoutingPolicy())
    facts = _facts()
    target = {"id": "element:elm1", "task": "主体事实"}
    prepared = router.prepare([target], facts)
    packet = router.route(target, facts)
    assert calls == []
    assert prepared["reason"] == packet.audit["reason"] == "small_case_full_context"
    assert prepared["calls"] == packet.audit["calls"] == 0
    assert packet.items == facts
    assert not packet.audit["incomplete"]
    materials = [_material(f"M{i}", f"原文{i}") for i in range(14)]
    material_packet = router.materials(target, materials)
    assert material_packet.audit["reason"] == "small_case_full_context"
    assert calls == []


def test_fact_packet_includes_all_candidates_within_128_item_ceiling():
    facts = _facts()
    items = facts + [{"id": "s0", "kind": "candidate", "content": {"statement": "待核"}}]
    router = ContextRouter(policy=RoutingPolicy())
    packet = router.route({"id": "element:elm1"}, items)
    assert packet.items == items
    assert packet.audit["mode"] == "full_context"
    assert not router._small_context({"id": "element:elm1"}, _facts(129))


def test_oversized_text_still_requires_routing_even_with_few_fact_cards():
    router = _router(lambda *_: "related", policy=RoutingPolicy())
    items = _facts(1)
    items[0]["content"]["claim"] = "原文" * 20000
    packet = router.route({"id": "element:elm1", "task": "事实"}, items)
    assert packet.audit["mode"] == "semantic_route"
    assert packet.audit["context_bytes"] > 96000


def test_33_materials_do_not_inherit_fact_card_threshold():
    calls = []
    router = _router(lambda *args: calls.append(args) or "related", policy=RoutingPolicy())
    packet = router.materials(
        {"id": "source", "task": "事实"},
        [_material(f"M{i}", f"原文{i}") for i in range(33)],
    )
    assert packet.audit["mode"] == "semantic_route"
    assert calls
    assert router.policy.max_calls == 48
    assert router.policy.max_review_seconds == 60
