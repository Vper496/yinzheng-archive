"""Offline contract checks for the current live runner and benchmark recorder."""

from __future__ import annotations

from app.config import MODEL_ROUTES
from app.jev.transport import _HTTPResult
from app.orchestrator import RunOutcome
from app.schemas import AuditRecord
from tests.evals.benchmark_review import (
    _actual_case_workers,
    _http_payload_usage,
    _http_result_record,
    _selected_cases,
    automatic_checks,
    quality_score,
)
from tests.evals.run_dual_live import _outcome_fields, _role_evidence


def _expected() -> dict:
    return {
        "expected_issues": [{"id": "I21"}, {"id": "I22"}],
        "coverage": {"elm1": "covered"},
        "forbidden": [],
    }


def _review() -> dict:
    return {
        "issue_checks": [
            {
                "expected_id": "I21",
                "output_ids": ["confirmed:0"],
                "supported": True,
                "evidence": "Q22原文对照",
            },
            {
                "expected_id": "I22",
                "output_ids": ["pending:0"],
                "supported": True,
                "evidence": "P22原文对照",
            },
        ],
        "extra_issue_checks": [],
        "forbidden_checks": [],
        "duplicate_check": {"passed": True, "evidence": "两个不同争点"},
        "note_checks": [{"element_id": "elm1", "passed": True, "evidence": "有对应原文"}],
    }


def _live_call(role: str, task: str, *, mock: bool = False, http: bool = True) -> dict:
    attempts = [{"http_attempted": True, "terminal_seen": True}] if http else []
    return {
        "role": role,
        "task": task,
        "status": "complete",
        "provider": MODEL_ROUTES[role].provider,
        "mock": mock,
        "cached": False,
        "stream_attempts": attempts,
    }


def _complete_stages() -> dict:
    return {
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


def _complete_report() -> dict:
    return {
        "pipeline_completed": True,
        "completion_status": "complete",
        "stage_statuses": _complete_stages(),
        "model_calls": [
            _live_call("builder", "extract"),
            _live_call("auditor", "coverage_semantic_review"),
        ],
        "findings": [{"statement": "数量差异"}],
        "pending_review": [{"narrow_issue": "价格差异"}],
        "coverage": [{"element_id": "elm1", "verdict": "covered"}],
        "snapshot": {
            "review_qualifications": {
                "elm1": {
                    "rule_status": "reviewable",
                    "human_approval_required": True,
                    "approval_status": "pending",
                }
            }
        },
        "error": "",
    }


def test_run_outcome_lifecycle_snapshot_checkpoint_and_partial_results_are_saved():
    record = AuditRecord(
        case_id="case-02",
        models={},
        prompt_versions={},
        conclusions_sha256="digest",
        finding_count=1,
        intercepted=0,
    )
    outcome = RunOutcome(
        findings=[{"statement": "数量差异"}],
        coverage=[{"element_id": "elm1", "verdict": None}],
        record=record,
        search_logs=[],
        pending_review=[{"candidate_id": "q7"}],
        result_snapshot={"completion_status": "incomplete", "snapshot_sha256": "abc"},
        completion_status="incomplete",
        stage_statuses={"builder": "incomplete", "run": "incomplete"},
    )
    checkpoint = {"phase": "element:elm1", "candidate_drafts": [{"candidate_id": "c0"}]}

    saved = _outcome_fields(outcome, checkpoint, 4)

    assert saved["completion_status"] == "incomplete"
    assert saved["stage_statuses"]["builder"] == "incomplete"
    assert saved["snapshot"]["snapshot_sha256"] == "abc"
    assert saved["checkpoint"] == checkpoint and saved["checkpoint_count"] == 4
    assert saved["partial_results"]["findings"] == [{"statement": "数量差异"}]
    assert saved["partial_results"]["pending_review"] == [{"candidate_id": "q7"}]
    assert saved["partial_results"]["coverage"] == [{"element_id": "elm1", "verdict": None}]


def test_a_role_needs_a_real_http_call_for_a_current_pipeline_task_and_stage():
    stages = _complete_stages()

    missing = _role_evidence("builder", [], stages)
    assert missing["status"] == "incomplete"
    assert missing["legal_task_calls"] == 0

    mocked = _role_evidence("builder", [_live_call("builder", "extract", mock=True)], stages)
    assert mocked["status"] == "incomplete"
    assert mocked["real_http_calls"] == 0

    no_http = _role_evidence("builder", [_live_call("builder", "extract", http=False)], stages)
    assert no_http["status"] == "incomplete"

    retired_task = _role_evidence("builder", [_live_call("builder", "assemble")], stages)
    assert retired_task["status"] == "incomplete"


def test_incomplete_run_cannot_pass_when_facts_were_detected():
    report = _complete_report()
    report["completion_status"] = "incomplete"
    report["stage_statuses"].update(builder="incomplete", run="incomplete")

    detection = quality_score(_expected(), report, _review())
    automatic = automatic_checks(report, _expected())

    assert detection["passed"]
    assert automatic["coverage_ok"]
    assert not automatic["completion_ok"]
    assert not automatic["passed"]
    assert automatic["legal_qualification_status"] == "human_review_pending"


def test_completed_coverage_does_not_claim_legal_approval():
    automatic = automatic_checks(_complete_report(), _expected())

    assert automatic["passed"]
    assert automatic["completion_status"] == "complete"
    assert automatic["legal_qualification_status"] == "human_review_pending"


def test_http_result_observation_keeps_payload_status_and_usage_for_cost_accounting():
    result = _HTTPResult(
        payload={"answers": {}, "usage": {"cost": 0.004, "total_tokens": 20}},
        status_code=200,
        usage={"total_tokens": 20},
    )

    saved = _http_result_record(result)

    assert saved == {
        "payload": {"answers": {}, "usage": {"cost": 0.004, "total_tokens": 20}},
        "status_code": 200,
        "usage": {"total_tokens": 20},
    }
    assert _http_payload_usage(saved)["cost"] == 0.004


def test_case_selection_freezes_the_actual_worker_count_without_changing_defaults():
    suite = {"cases": ["case01", "case02", "case03"], "case_workers": 3}

    assert _selected_cases(suite, None) == suite["cases"]
    assert _actual_case_workers(suite, suite["cases"]) == 3
    selected = _selected_cases(suite, ["case02"])
    assert selected == ["case02"]
    assert _actual_case_workers(suite, selected) == 1
