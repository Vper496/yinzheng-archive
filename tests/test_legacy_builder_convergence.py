"""Legacy public real entries must share the source-bounded Builder path."""

import pytest

from app.agents import builder, functional_builder
from app.schemas import Finding


@pytest.mark.parametrize("entrypoint", ["build", "build_chunked", "build_stream"])
def test_legacy_real_entry_delegates_without_using_legacy_model_prompt(monkeypatch, entrypoint):
    finding = Finding(type="conflict", statement="候选", rule_ref="R-X-e1")
    expected = ([finding], [{"verdict": None, "review_status": "draft"}], [], {})
    observed = []

    def functional(*args):
        observed.append(args)
        return expected

    def forbidden(*args, **kwargs):
        raise AssertionError("legacy model prompt must not execute in real mode")

    monkeypatch.setattr(functional_builder, "build", functional)
    monkeypatch.setattr(builder.llm, "chat", forbidden)
    monkeypatch.setattr(builder.llm, "chat_iter", forbidden)
    args = ([], {}, "X", "run-X", [])
    result = getattr(builder, entrypoint)(*args, mock=False)
    if entrypoint == "build_stream":
        iterator = result
        event = next(iterator)
        assert event == ("candidate", finding.model_dump(mode="json"), 1)
        with pytest.raises(StopIteration) as stopped:
            next(iterator)
        result = stopped.value.value
        assert result[3]["candidate_delivery"] == "after_builder_complete"
    assert observed == [args]
    assert result[:3] == expected[:3]
    assert result[3]["legacy_entrypoint"] == entrypoint
