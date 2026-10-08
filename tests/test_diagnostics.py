from app.diagnostics import exception_details
from app.orchestrator import _safe_observation


def test_known_builder_validation_reason_is_kept_but_arbitrary_text_is_not():
    known = exception_details(
        ValueError("Atomic fact quote is not verbatim in its source"), phase="extract"
    )
    assert known["error_reason"] == "Atomic fact quote is not verbatim in its source"
    unknown = exception_details(ValueError("secret document or key"))
    assert "secret" not in str(unknown)
    assert _safe_observation("llm", known)["cause_types"] == ["ValueError"]


def test_specific_read_timeout_takes_priority_over_underlying_timeout():
    import requests

    try:
        try:
            raise TimeoutError("private")
        except TimeoutError as cause:
            raise requests.ReadTimeout("private") from cause
    except requests.ReadTimeout as error:
        result = exception_details(error, phase="http")
    assert result["error_reason"] == "read_timeout"
    assert result["cause_types"] == ["ReadTimeout", "TimeoutError"]
