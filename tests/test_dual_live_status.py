"""The live runner scores current provider tasks against RunOutcome lifecycle state."""

from app.config import MODEL_ROUTES
from app.orchestrator import RunOutcome
from app.schemas import AuditRecord
from tests.evals.run_dual_live import (
    _dual_live_completed,
    _real_review_completed,
    _role_evidence,
)


def _stages(**overrides: str) -> dict:
    statuses = {
        "builder": "complete",
        "structural_auditor": "complete",
        "reconciler": "complete",
        "scoped_review": "complete",
        "adjudicator": "complete",
        "coverage_review": "complete",
        "corroboration": "complete",
        "checkpoint_persistence": "complete",
        "run": "complete",
    }
    statuses.update(overrides)
    return statuses


def _outcome(status: str = "complete", **stage_overrides: str) -> RunOutcome:
    stages = _stages(**stage_overrides)
    stages["run"] = status
    record = AuditRecord(
        case_id="case-01",
        models={},
        prompt_versions={},
        conclusions_sha256="digest",
        finding_count=0,
        intercepted=0,
        completion_status=status,
        stage_statuses=stages,
    )
    return RunOutcome(
        findings=[],
        coverage=[{"element_id": "elm1", "verdict": "covered"}],
        record=record,
        search_logs=[],
        completion_status=status,
        stage_statuses=stages,
    )


def _call(role: str, task: str, **overrides: object) -> dict:
    return {
        "role": role,
        "task": task,
        "status": "complete",
        "provider": MODEL_ROUTES[role].provider,
        "mock": False,
        "cached": False,
        "stream_attempts": [{"http_attempted": True, "terminal_seen": True}],
        **overrides,
    }


def _roles(calls: list[dict], stages: dict) -> dict:
    return {role: _role_evidence(role, calls, stages) for role in ("builder", "auditor")}


def test_empty_candidate_run_can_complete_with_real_current_pipeline_stages():
    outcome = _outcome()
    calls = [
        _call("builder", "extract"),
        _call("auditor", "coverage_semantic_review"),
    ]
    roles = _roles(calls, outcome.stage_statuses)

    assert roles["builder"]["status"] == "complete"
    assert roles["auditor"]["status"] == "complete"
    assert _real_review_completed("", outcome, calls, roles)
    assert _dual_live_completed("", outcome, calls, roles)


def test_incomplete_scoped_review_cannot_be_hidden_by_completed_coverage():
    outcome = _outcome("incomplete", scoped_review="incomplete")
    calls = [
        _call("builder", "extract"),
        _call("auditor", "source_check"),
        _call("auditor", "coverage_semantic_review"),
    ]
    roles = _roles(calls, outcome.stage_statuses)

    assert roles["auditor"]["status"] == "incomplete"
    assert not _real_review_completed("", outcome, calls, roles)
    assert not _dual_live_completed("", outcome, calls, roles)


def test_unverified_outcome_never_counts_as_a_completed_live_review():
    outcome = _outcome("unverified")
    calls = [
        _call("builder", "extract"),
        _call("auditor", "coverage_semantic_review"),
    ]
    roles = _roles(calls, outcome.stage_statuses)

    assert not _real_review_completed("", outcome, calls, roles)
    assert not _dual_live_completed("", outcome, calls, roles)


def test_missing_mock_cached_or_non_http_calls_do_not_prove_a_live_role():
    stages = _stages()
    for invalid in (
        [],
        [_call("auditor", "coverage_semantic_review", mock=True)],
        [_call("auditor", "coverage_semantic_review", cached=True)],
        [_call("auditor", "coverage_semantic_review", provider="other")],
        [_call("auditor", "coverage_semantic_review", stream_attempts=[])],
    ):
        assert _role_evidence("auditor", invalid, stages)["status"] == "incomplete"


def test_old_builder_task_names_do_not_count_as_current_role_evidence():
    stages = _stages()
    calls = [
        _call("builder", "assemble"),
        _call("builder", "rule_assignment"),
    ]

    evidence = _role_evidence("builder", calls, stages)

    assert evidence["status"] == "incomplete"
    assert evidence["legal_task_calls"] == 0
