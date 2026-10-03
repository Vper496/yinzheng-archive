"""A benchmark must not pass incomplete, cached or semantically unreviewed runs."""

import pytest

from app.config import MODEL_ROUTES
from tests.evals.benchmark_review import (
    allowed_verdicts,
    automatic_checks,
    quality_score,
    report_code_matches,
)
from tests.evals.run_dual_live import _REQUIRED_STAGES


def _expected():
    return {
        "expected_issues": [{"id": "I21"}, {"id": "I22"}],
        "coverage": {"elm1": "covered"},
        "forbidden": ["不得断言调包"],
    }


def _report():
    return {
        "findings": [{"statement": "数量差异"}],
        "pending_review": [{"narrow_issue": "价格差异"}],
        "coverage": [{"element_id": "elm1", "verdict": "covered"}],
        "model_calls": [{"status": "complete", "mock": False, "cached": False}],
        "real_review_completed": True,
        "dual_live_completed": False,
        "error": "",
    }


def _review():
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
        "forbidden_checks": [{"index": 0, "passed": True, "evidence": "输出仅保留记载差异"}],
        "duplicate_check": {"passed": True, "evidence": "两个不同争点"},
        "note_checks": [{"element_id": "elm1", "passed": True, "evidence": "身份信息有对应原文"}],
    }


def test_no_semantic_review_is_not_a_quality_pass():
    assert quality_score(_expected(), _report(), None)["status"] == "awaiting_review"
    assert not quality_score(_expected(), _report(), None)["passed"]


def test_concrete_pending_can_meet_expected_core_without_becoming_confirmed():
    result = quality_score(_expected(), _report(), _review())
    assert result["passed"]
    assert result["detected_confirmed"] == 1 and result["detected_pending"] == 1


def test_one_output_cannot_satisfy_two_independent_expected_issues():
    review = _review()
    review["issue_checks"][1]["output_ids"] = ["confirmed:0"]
    review["extra_issue_checks"] = [
        {"output_id": "pending:0", "disposition": "supported_extra", "evidence": "另列依据"}
    ]
    result = quality_score(_expected(), _report(), review)
    assert not result["passed"] and "independent_issues_merged" in result["failures"]


def test_missing_expected_issue_is_not_replaced_by_an_unrelated_extra():
    review = _review()
    review["issue_checks"][1].update(output_ids=[], supported=False, evidence="价格争点未检出")
    review["extra_issue_checks"] = [
        {"output_id": "pending:0", "disposition": "false_positive", "evidence": "实际只有其他口径"}
    ]
    result = quality_score(_expected(), _report(), review)
    assert not result["passed"] and result["false_positives"] == 1


def test_unknown_output_ids_are_rejected():
    review = _review()
    review["issue_checks"][0]["output_ids"] = ["confirmed:99"]
    with pytest.raises(ValueError):
        quality_score(_expected(), _report(), review)


def test_every_coverage_note_must_be_reviewed():
    review = _review()
    review["note_checks"] = []
    with pytest.raises(ValueError):
        quality_score(_expected(), _report(), review)


def test_one_forbidden_inference_fails_even_when_all_cores_are_detected():
    review = _review()
    review["forbidden_checks"][0].update(passed=False, evidence="输出断言了调包")
    result = quality_score(_expected(), _report(), review)
    assert not result["passed"] and "forbidden_inference" in result["failures"]


def test_missing_coverage_does_not_pass_a_complete_pipeline():
    report = _report()
    report["coverage"] = []
    assert not automatic_checks(report, _expected())["passed"]


def test_cached_or_failed_calls_do_not_pass_as_live():
    report = _report()
    report["model_calls"][0]["cached"] = True
    assert not automatic_checks(report, _expected())["pipeline_ok"]
    report["model_calls"][0].update(cached=False, status="failed")
    assert not automatic_checks(report, _expected())["pipeline_ok"]


def test_empty_clean_case_does_not_require_fake_candidates_for_dual_flag():
    report = _report()
    report.update(
        findings=[],
        pending_review=[],
        completion_status="complete",
        pipeline_completed=True,
        stage_statuses={stage: "complete" for stage in _REQUIRED_STAGES},
        model_calls=[
            {
                "role": role,
                "task": task,
                "provider": MODEL_ROUTES[role].provider,
                "status": "complete",
                "mock": False,
                "cached": False,
                "stream_attempts": [{"http_attempted": True}],
            }
            for role, task in (("builder", "extract"), ("auditor", "coverage_semantic_review"))
        ],
    )
    assert report["dual_live_completed"] is False
    assert automatic_checks(report, _expected())["pipeline_ok"]


def test_legacy_complete_flag_without_lifecycle_or_http_evidence_is_not_current_pass():
    report = _report()
    report.update(findings=[], pending_review=[], scoped_review_status="not_applicable")
    result = automatic_checks(report, _expected())
    assert not result["pipeline_ok"]
    assert result["completion_status"] == "missing"


def test_forbidden_labels_inside_explanations_are_not_allowed_values():
    assert allowed_verdicts("missing或partial（不得covered）") == {"missing", "partial"}


def test_windows_code_hash_binding_normalizes_separator_but_rejects_drift():
    frozen = {"source_sha256": {"app\\agents\\builder.py": "digest"}}
    report = {"code_sha256": {"app/agents/builder.py": "digest"}}
    assert report_code_matches(frozen, report)
    report["code_sha256"]["app/agents/builder.py"] = "changed"
    assert not report_code_matches(frozen, report)
    assert not report_code_matches(frozen, {"code_sha256": {}})
