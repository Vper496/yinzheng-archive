"""Safe failure diagnostics: retain types and known reasons, never arbitrary exception text."""

from __future__ import annotations

import json
import sys
from typing import Any

_VALIDATION_REASONS = set(
    [
        "Atomic fact citation must be an object",
        "Atomic fact quote has no stable source match",
        "Atomic fact quote is not verbatim in its source",
        "Atomic fact references an unknown source",
        "Atomic fact requires original citations",
        "Builder budget limits must be positive",
        "Cited specialist finding requires source facts",
        "Element analysis requires an evidence explanation",
        "Element applicability branch has an invalid status",
        "Element applicability branch must be an object",
        "Element applicability branches must be an array",
        "Element applicability branches require unique names",
        "Element applicability branches_complete must be a boolean",
        "Element applicability has an invalid status",
        "Element applicability must be an object",
        "Element applicability must cover the whole element",
        "Element applicability requires a reason",
        "Element requires an analysis object",
        "Fact extraction did not account for every document paragraph",
        "Fact extraction requires a facts array",
        "Functional Builder output must be an object",
        "Gap drafts require an explicit unresolved source fact",
        "Invalid atomic fact",
        "Rule assignment must use each candidate once and an allowed rule",
        "Rule assignment omitted candidates",
        "Rule assignment requires an assignments array",
        "Specialist candidate must be an object",
        "Specialist exceeded its assigned finding type",
        "Specialist references unknown facts",
        "Specialist requires a findings array",
        "Specialist requires a nonempty statement",
    ]
)


_VALIDATION_REASONS.update(
    [
        "Unsupported decision provider",
        "Aliyun decision workspace is missing or invalid",
        "Decision response requires answers",
        "Routing Noul requires explicit true and false criteria",
        "Decision response is missing an adapted answer",
        "Decision response requires both Choice probabilities",
        "Decision response has invalid probabilities or confidence",
        "Decision probabilities do not sum to one",
        "Decision response has an invalid Choice",
    ]
)


def exception_details(error: Exception, *, phase: str = "") -> dict[str, Any]:
    names = []
    current = error
    seen = set()
    while current is not None and id(current) not in seen and len(names) < 6:
        seen.add(id(current))
        names.append(type(current).__name__)
        current = current.__cause__ or current.__context__
    reason = "unexpected_error"
    categories = {
        "ConnectTimeout": "connect_timeout",
        "ReadTimeout": "read_timeout",
        "SSLError": "tls_error",
        "ProxyError": "proxy_error",
        "ConnectionError": "connection_error",
        "ChunkedEncodingError": "response_stream_broken",
        "HTTPError": "http_error",
        "JSONDecodeError": "invalid_json_response",
        "TimeoutError": "queue_timeout" if phase == "queue" else "deadline_exceeded",
        "ValueError": "response_validation_failed",
    }
    for name in names:
        if name in categories:
            reason = categories[name]
            break
    detail = str(error)
    if type(error) is ValueError and detail in _VALIDATION_REASONS:
        reason = detail
    return {
        "exception_type": type(error).__name__,
        "cause_types": names,
        "error_reason": reason,
        "failure_phase": phase,
    }


def log_diagnostic(event: dict[str, Any]) -> None:
    try:
        print(
            "[model_diagnostic] " + json.dumps(event, ensure_ascii=False),
            file=sys.stderr,
            flush=True,
        )
    except Exception:
        pass
