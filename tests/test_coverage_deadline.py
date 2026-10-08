"""The stage deadline must accommodate sequential per-element request ceilings."""

import json

import pytest

from app.agents import coverage_review as cr
from tests.test_coverage_review import (
    Reply,
    _coverage,
    _element,
    _material,
    _registry,
    _response_for_request,
)


def test_coverage_default_stage_ceiling_is_linear_and_bounded():
    assert cr.default_deadline_seconds(1) == 300
    assert cr.default_deadline_seconds(4) == 540
    assert cr.default_deadline_seconds(100) == 1800
    with pytest.raises(ValueError):
        cr.default_deadline_seconds(-1)


@pytest.mark.parametrize("explicit_limit,expected_calls", [(None, 4), (300, 3)])
def test_sequential_valid_responses_fit_default_but_respect_custom_deadline(
    monkeypatch, explicit_limit, expected_calls
):
    clock = [0.0]
    monkeypatch.setattr(cr.time, "monotonic", lambda: clock[0])
    requests = []

    def chat(role, system, user, **kwargs):
        requests.append((json.loads(user)["element_id"], kwargs["deadline_seconds"]))
        clock[0] += 100
        return Reply(json.dumps(_response_for_request(user), ensure_ascii=False))

    materials = [_material()]
    result = cr.review(
        [_coverage(f"elm{i}") for i in range(1, 5)],
        materials,
        {"crime-test": {"elements": [_element(f"elm{i}") for i in range(1, 5)]}},
        "crime-test",
        [],
        [],
        fact_registry=_registry(materials),
        chat_fn=chat,
        deadline_seconds=explicit_limit,
    )
    assert len(requests) == expected_calls
    assert all(seconds <= cr.PER_ELEMENT_BUDGET_SECONDS for _, seconds in requests)
    if explicit_limit is None:
        assert result.performed
        assert result.error == ""
    else:
        assert not result.performed
        assert "coverage_stage_deadline_exceeded" in result.error
