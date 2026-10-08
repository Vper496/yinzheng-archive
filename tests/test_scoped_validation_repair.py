"""Malformed model replies are regenerated once without changing strict validators."""

import json

import pytest

from app.agents.scoped_review import REASON_SYSTEM, SOURCE_SYSTEM, TRIAGE_SYSTEM, review
from tests.test_scoped_review import _finding, _reply

pytestmark = pytest.mark.usefixtures("retain_context_routes")


def _source(quote="设备时间慢6分钟"):
    return {
        "facts": [
            {
                "claim": "设备时间慢6分钟",
                "status": "supported",
                "source_ids": ["M-1"],
                "quotes": [{"material_id": "M-1", "quote": quote}],
            }
        ],
        "source_limit": "仅当前材料",
    }


def _reason(corrected_type=None):
    return {
        "verdict": "unsupported",
        "reason": "该事实不构成所述程序问题",
        "preserve_point": "",
        "narrow_issue": "",
        "type_verdict": "uncertain",
        "corrected_type": corrected_type,
        "corrected_statement": "",
        "supported_cores": [],
        "verification_requests": [],
    }


@pytest.mark.parametrize("stage", ["source", "semantic"])
def test_one_invalid_response_recovers_using_same_source_and_guard(stage):
    requests = []
    events = []

    def chat(role, system, user, **kwargs):
        payload = json.loads(user)
        requests.append((system, payload))
        if system == TRIAGE_SYSTEM:
            return _reply(
                {"keep_pending": False, "issue": "", "source_ids": [], "reason": "无独立异常"}
            )
        if system == SOURCE_SYSTEM:
            invalid = stage == "source" and "repair_instruction" not in payload
            return _reply(_source("改写后的引文" if invalid else "设备时间慢6分钟"))
        assert system == REASON_SYSTEM
        invalid = stage == "semantic" and "repair_instruction" not in payload
        return _reply(_reason("null" if invalid else None))

    result = review(
        [_finding("设备时间慢6分钟")],
        [{"material_id": "M-1", "source_file": "record.txt", "text": "设备时间慢6分钟"}],
        {},
        "crime264",
        chat_fn=chat,
        progress_callback=events.append,
    )
    assert result.stage_status["source"] == "complete"
    assert result.stage_status["semantic"] == "complete"
    assert result.error == ""
    assert result.calls == 4
    assert not result.findings  # Valid rejection is not upgraded to a conclusion.
    failed = [r for r in result.call_records if r["status"] == "validation_failed"]
    assert len(failed) == 1
    assert failed[0]["error_reason"] != "response_validation_failed"
    repair = [r for r in result.call_records if r.get("repair_attempt") == 1]
    assert len(repair) == 1 and repair[0]["response_valid"]
    assert any(e["payload"]["status"] == "repair_started" for e in events)
    original, repaired = [
        p for s, p in requests if s == (SOURCE_SYSTEM if stage == "source" else REASON_SYSTEM)
    ]
    repaired.pop("repair_instruction")
    assert original == repaired


def test_repeated_false_source_is_rejected_after_exactly_one_repair():
    requests = []

    def chat(role, system, user, **kwargs):
        requests.append(user)
        return _reply(_source("原文不存在的引文"))

    result = review(
        [_finding("设备时间慢6分钟")],
        [{"material_id": "M-1", "source_file": "record.txt", "text": "设备时间慢6分钟"}],
        {},
        "crime264",
        chat_fn=chat,
    )
    assert len(requests) == 2
    assert result.stage_status["source"] == "incomplete"
    assert not result.findings
    assert result.candidate_status["q0"]["error_reason"] == (
        "source quote is not a verbatim excerpt from an allowed source"
    )
    assert all(not r["response_valid"] for r in result.call_records)


def test_repair_does_not_restart_expired_stage_budget(monkeypatch):
    from app.agents import scoped_review

    clock = [0.0]
    monkeypatch.setattr(scoped_review.time, "monotonic", lambda: clock[0])
    requests = []

    def chat(role, system, user, **kwargs):
        requests.append(user)
        clock[0] = 11.0
        return _reply(_source("假引文"))

    result = review(
        [_finding("设备时间慢6分钟")],
        [{"material_id": "M-1", "source_file": "record.txt", "text": "设备时间慢6分钟"}],
        {},
        "crime264",
        chat_fn=chat,
        deadline_seconds=10,
    )
    assert len(requests) == 1
    assert result.stage_status["source"] == "incomplete"
    assert not result.findings
