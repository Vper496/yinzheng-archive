"""Extraction repairs retain exact grounding and share the original run budget."""

import json

import pytest

from app.agents import functional_builder as fb
from tests.test_functional_builder import MATERIALS, RULES, Gates, _chat, _reply

pytestmark = pytest.mark.usefixtures("retain_context_routes")


@pytest.mark.parametrize("failure", ["quote", "structure"])
def test_invalid_extraction_is_regenerated_once_then_grounded(failure):
    extraction_requests = []

    def chat(role, system, user, **kwargs):
        payload = json.loads(user)
        reply = _chat(role, system, user)
        if system != fb.FACT_SYSTEM:
            return reply
        extraction_requests.append(payload)
        if len(extraction_requests) == 1:
            data = json.loads(reply.content)
            if failure == "quote":
                data["facts"][0]["citations"][0]["quoted_text"] = "不在原文中的概括"
            else:
                data.pop("read_material_ids")
            return _reply(data)
        return reply

    findings, _, events, meta = fb.build(
        MATERIALS, RULES, "crime234", "T", ["L-T-1"], chat_fn=chat, gates=Gates()
    )
    assert len(findings) == 1
    assert len(extraction_requests) == 3  # Two documents plus exactly one repair.
    assert extraction_requests[1]["paragraphs"] == extraction_requests[0]["paragraphs"]
    assert "repair_instruction" in extraction_requests[1]
    assert "repair_instruction" not in extraction_requests[2]
    assert [r["status"] for r in meta["model_calls"][:2]] == ["failed", "validated"]
    assert meta["model_calls"][1]["repair_attempt"] == 1
    assert any(e.get("payload", {}).get("repair_attempt") == 1 for e in events)
    sources = {m["material_id"]: m["text"] for m in MATERIALS}
    for finding in findings:
        for citation in finding.citations:
            assert citation.quoted_text in sources[citation.material_id]


def test_repeated_invented_quote_stops_after_one_repair():
    requests = []

    def chat(role, system, user, **kwargs):
        requests.append(json.loads(user))
        data = json.loads(_chat(role, system, user).content)
        data["facts"][0]["citations"][0]["quoted_text"] = "不存在的原文"
        return _reply(data)

    with pytest.raises(fb.BuilderIncompleteError) as error:
        fb.build(MATERIALS, RULES, "crime234", "T", ["L-T-1"], chat_fn=chat)
    assert len(requests) == 2
    assert error.value.phase == "extract"
    assert error.value.checkpoint["facts"] == []
    assert [r["status"] for r in error.value.checkpoint["metadata"]["model_calls"]] == [
        "failed",
        "failed",
    ]


def test_repair_cannot_exceed_call_budget():
    requests = []

    def chat(role, system, user, **kwargs):
        requests.append(user)
        return _reply({"read_material_ids": [], "facts": []})

    with pytest.raises(fb.BuilderIncompleteError) as error:
        fb.build(
            MATERIALS,
            RULES,
            "crime234",
            "T",
            ["L-T-1"],
            chat_fn=chat,
            budget=fb.BuilderBudget(model_calls=1),
        )
    assert len(requests) == 1
    assert error.value.reason_code == "model_calls"
