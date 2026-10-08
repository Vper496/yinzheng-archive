"""Long candidate checks publish progress before all model calls finish."""

import pytest

from app.agents.scoped_review import default_deadline_seconds, review
from tests.test_scoped_review import _finding

pytestmark = pytest.mark.usefixtures("retain_context_routes")


def test_default_deadline_scales_with_candidates_but_remains_bounded():
    assert default_deadline_seconds(1) == 900
    assert default_deadline_seconds(10) == 1320
    assert default_deadline_seconds(20) == 2520
    assert default_deadline_seconds(1000) == 3600
    with pytest.raises(ValueError):
        default_deadline_seconds(-1)


def test_explicit_stage_deadline_is_not_silently_extended():
    requests = []

    def chat(*args, **kwargs):
        requests.append(args)
        raise AssertionError("expired deadline must not issue a model call")

    result = review(
        [_finding("第一项")],
        [{"material_id": "M-1", "source_file": "record.txt", "text": "设备时间慢6分钟"}],
        {},
        "crime264",
        chat_fn=chat,
        deadline_seconds=0,
    )
    assert requests == []
    assert result.stage_status["source"] == "incomplete"


def test_progress_is_delivered_before_http_and_each_candidate_finishes():
    events = []
    requests = []

    def chat(role, system, user, **kwargs):
        requests.append(user)
        assert events[-1]["payload"]["task"] == "source"
        assert events[-1]["payload"]["status"] == "started"
        assert len([e for e in events if e["payload"]["task"] == "candidate"]) >= 1
        raise TimeoutError("synthetic provider deadline")

    result = review(
        [_finding("第一项"), _finding("第二项")],
        [{"material_id": "M-1", "source_file": "record.txt", "text": "设备时间慢6分钟"}],
        {},
        "crime264",
        chat_fn=chat,
        progress_callback=events.append,
    )
    assert len(requests) == 2
    assert len(result.pending) == 2
    completed = [
        e
        for e in events
        if e["payload"]["task"] == "candidate" and e["payload"]["status"] == "processed"
    ]
    assert [e["payload"]["candidate_index"] for e in completed] == [1, 2]
    assert [e["payload"]["calls"] for e in completed] == [1, 2]
    assert all(e["payload"]["candidates"] == 2 for e in events)
    assert all(e["event_type"] == "review_progress" for e in events)
    assert not result.findings
