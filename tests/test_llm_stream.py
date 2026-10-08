"""Real stream completion, retries, and safe per-attempt diagnostics."""

import json

import pytest
import requests

from app.agents import llm
from app.config import MODEL_ROUTES


def test_missing_credentials_never_silently_return_mock(monkeypatch):
    monkeypatch.delenv(MODEL_ROUTES["builder"].api_env, raising=False)
    with pytest.raises(llm.LLMStreamError, match="not configured"):
        llm.chat("builder", "system", "request", fixture={"findings": []})
    reply = llm.chat("builder", "system", "request", fixture={"findings": []}, force_mock=True)
    assert reply.mock is True


def _sse(payload: dict) -> str:
    return "data: " + json.dumps(payload)


def _content(value: str) -> str:
    return _sse({"choices": [{"delta": {"content": value}}]})


def _reasoning(value: str) -> str:
    return _sse({"choices": [{"delta": {"reasoning_content": value}}]})


def _terminal(reason: str | None) -> str:
    return _sse({"choices": [{"delta": {}, "finish_reason": reason}]})


def _usage(total_tokens: int = 9) -> str:
    return _sse(
        {
            "choices": [],
            "usage": {
                "prompt_tokens": 4,
                "completion_tokens": total_tokens - 4,
                "total_tokens": total_tokens,
                "prompt_tokens_details": {"cached_tokens": 1, "unsafe": "discard"},
                "untrusted": "discard",
            },
        }
    )


class _Response:
    def __init__(self, lines: list[str], *, status_code: int | None = None, stream_error=None):
        self.lines = lines
        self.status_code = status_code
        self.stream_error = stream_error

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def raise_for_status(self):
        if self.status_code is not None:
            response = requests.Response()
            response.status_code = self.status_code
            raise requests.HTTPError(f"HTTP {self.status_code}", response=response)

    def iter_lines(self, **_kwargs):
        yield from self.lines
        if self.stream_error is not None:
            raise self.stream_error


def _install_responses(monkeypatch, responses, *, role="auditor"):
    attempts = []

    def post(url, **kwargs):
        attempts.append((url, kwargs))
        return responses[len(attempts) - 1]

    monkeypatch.setenv(MODEL_ROUTES[role].api_env, "local-test-only")
    monkeypatch.setattr(requests, "post", post)
    return attempts


def _collect_with_error(role="auditor"):
    events = []
    with pytest.raises(llm.LLMStreamError) as error:
        for event in llm.chat_iter(role, "task", "input"):
            events.append(event)
    return events, error.value


def test_transport_failure_resets_partial_content_and_records_each_attempt(monkeypatch):
    responses = [
        _Response(
            [_content("unfinished first reply")],
            stream_error=requests.exceptions.ChunkedEncodingError("premature"),
        ),
        _Response([_content('{"findings":[]}'), _terminal("stop"), _usage(), "data: [DONE]"]),
    ]
    attempts = _install_responses(monkeypatch, responses)

    events = list(llm.chat_iter("auditor", "task", "input"))

    assert len(attempts) == 2
    assert attempts[0][1]["json"] == attempts[1][1]["json"]
    assert [kind for kind, _ in events] == ["delta", "reset", "delta", "reply"]
    reply = events[-1][1]
    assert reply.content == '{"findings":[]}'
    assert not reply.mock
    assert [attempt["error_kind"] for attempt in reply.stream_attempts] == [
        "transport_error",
        None,
    ]
    assert reply.stream_attempts[0]["content_seen"]
    assert reply.stream_attempts[1]["terminal_seen"]
    assert reply.stream_attempts[1]["done_seen"]
    assert reply.stream_attempts[1]["finish_reason"] == "stop"
    assert reply.stream_attempts[1]["usage"] == {
        "prompt_tokens": 4,
        "completion_tokens": 5,
        "total_tokens": 9,
        "prompt_tokens_details": {"cached_tokens": 1},
    }
    assert "unfinished first reply" not in repr(reply.stream_attempts)


def test_deepseek_payload_uses_provider_default_token_budget(monkeypatch):
    responses = [_Response([_content("{}"), _terminal("stop"), "data: [DONE]"])]
    attempts = _install_responses(monkeypatch, responses)

    events = list(llm.chat_iter("auditor", "task", "input"))

    assert events[-1][0] == "reply"
    payload = attempts[0][1]["json"]
    assert payload["model"] == MODEL_ROUTES["auditor"].model
    assert payload["temperature"] == MODEL_ROUTES["auditor"].temperature
    assert payload["stream"] is True
    assert payload["response_format"] == {"type": "json_object"}
    assert "max_tokens" not in payload
    assert payload["reasoning_effort"] == "low"


def test_deepseek_review_budget_is_forwarded_without_dropping_input(monkeypatch):
    from app.config import AUDITOR_MAX_TOKENS

    responses = [_Response([_content("{}"), _terminal("stop"), "data: [DONE]"])]
    attempts = _install_responses(monkeypatch, responses)
    source = "原文材料，不可因输出截断而删减。" * 100
    events = list(
        llm.chat_iter(
            "auditor", "来源核对要求", source, max_tokens=AUDITOR_MAX_TOKENS, max_attempts=1
        )
    )
    assert events[-1][0] == "reply"
    payload = attempts[0][1]["json"]
    assert payload["max_tokens"] == 32768
    assert payload["reasoning_effort"] == "low"
    assert payload["messages"][1]["content"] == source


def test_zhipu_payload_keeps_explicit_budget_and_low_reasoning(monkeypatch):
    responses = [_Response([_content("{}"), _terminal("stop"), "data: [DONE]"])]
    attempts = _install_responses(monkeypatch, responses, role="builder")

    events = list(llm.chat_iter("builder", "task", "input"))

    assert events[-1][0] == "reply"
    payload = attempts[0][1]["json"]
    assert payload["model"] == MODEL_ROUTES["builder"].model
    assert payload["temperature"] == MODEL_ROUTES["builder"].temperature
    assert payload["max_tokens"] == 16384
    assert payload["reasoning_effort"] == "low"


def test_builder_transport_failure_uses_one_paid_attempt(monkeypatch):
    responses = [
        _Response(
            [_content("partial")],
            stream_error=requests.exceptions.ChunkedEncodingError("premature"),
        ),
        _Response([_content("{}"), _terminal("stop"), "data: [DONE]"]),
    ]
    attempts = _install_responses(monkeypatch, responses, role="builder")

    events, error = _collect_with_error(role="builder")

    assert len(attempts) == 1
    assert [kind for kind, _ in events] == ["delta", "reset"]
    assert len(error.stream_attempts) == 1
    assert error.stream_attempts[0]["error_kind"] == "transport_error"
    assert error.stream_attempts[0]["exception_type"] == "ChunkedEncodingError"
    assert error.stream_attempts[0]["error_reason"] == "response_stream_broken"


@pytest.mark.parametrize("content", ["partial JSON", ""])
def test_length_truncation_fails_with_or_without_content(monkeypatch, content):
    lines = []
    if content:
        lines.append(_content(content))
    else:
        lines.append(_reasoning("private reasoning text"))
    lines.extend([_terminal("length"), _usage(), "data: [DONE]"])
    attempts = _install_responses(monkeypatch, [_Response(lines)])

    events, error = _collect_with_error()

    assert len(attempts) == 1
    attempt = error.stream_attempts[0]
    assert attempt["attempt"] == 1
    assert attempt["role"] == "auditor"
    assert attempt["provider"] == MODEL_ROUTES["auditor"].provider
    assert attempt["model"] == MODEL_ROUTES["auditor"].model
    assert attempt["terminal_seen"]
    assert attempt["done_seen"]
    assert attempt["finish_reason"] == "length"
    assert attempt["status"] == "length_truncated"
    assert attempt["elapsed_seconds"] >= 0
    assert attempt["usage"] == {
        "prompt_tokens": 4,
        "completion_tokens": 5,
        "total_tokens": 9,
        "prompt_tokens_details": {"cached_tokens": 1},
    }
    assert attempt["content_seen"] is bool(content)
    assert attempt["reasoning_seen"] is not bool(content)
    assert not any(kind == "reply" for kind, _ in events)
    assert not any(value == "private reasoning text" for kind, value in events)
    if content:
        assert [kind for kind, _ in events] == ["delta", "reset"]
    else:
        assert events == []
    assert "length" in str(error)
    assert "private reasoning text" not in repr(error.stream_attempts)


def test_reasoning_only_empty_reply_retries_without_becoming_content(monkeypatch):
    first = [_reasoning("private reasoning text"), _terminal("stop"), _usage(), "data: [DONE]"]
    second = [_content('{"ok":true}'), _terminal("stop"), _usage(8), "data: [DONE]"]
    attempts = _install_responses(monkeypatch, [_Response(first), _Response(second)])

    events = list(llm.chat_iter("auditor", "task", "input"))

    assert len(attempts) == 2
    assert [attempt[1]["headers"]["Authorization"] for attempt in attempts] == [
        "Bearer local-test-only",
        "Bearer local-test-only",
    ]
    assert attempts[0][1]["json"] == attempts[1][1]["json"]
    assert [kind for kind, _ in events] == ["reset", "delta", "reply"]
    reply = events[-1][1]
    assert reply.content == '{"ok":true}'
    assert reply.stream_attempts[0]["error_kind"] == "empty_content"
    assert not reply.stream_attempts[0]["content_seen"]
    assert reply.stream_attempts[0]["reasoning_seen"]
    assert reply.stream_attempts[1]["content_seen"]
    assert not reply.stream_attempts[1]["reasoning_seen"]
    assert "private reasoning text" not in repr(reply.stream_attempts)


def test_empty_nonlength_reply_retries_only_once_then_attaches_both_attempts(monkeypatch):
    complete_empty = [_terminal("stop"), "data: [DONE]"]
    attempts = _install_responses(
        monkeypatch,
        [_Response(complete_empty), _Response(complete_empty)],
    )

    events, error = _collect_with_error()

    assert len(attempts) == 2
    assert events == [("reset", None)]
    assert len(error.stream_attempts) == 2
    assert all(item["error_kind"] == "empty_content" for item in error.stream_attempts)
    assert all(
        item["finish_reason"] == "stop" and item["done_seen"] for item in error.stream_attempts
    )


def test_clean_eof_without_done_is_incomplete_and_never_returns_a_reply(monkeypatch):
    incomplete = [_content('{"findings":[]}'), _terminal("stop")]
    attempts = _install_responses(
        monkeypatch,
        [_Response(incomplete), _Response(incomplete)],
    )

    events, error = _collect_with_error()

    assert len(attempts) == 2
    assert [kind for kind, _ in events] == ["delta", "reset", "delta", "reset"]
    assert len(error.stream_attempts) == 2
    assert all(item["terminal_seen"] for item in error.stream_attempts)
    assert all(not item["done_seen"] for item in error.stream_attempts)
    assert all(item["error_kind"] == "incomplete_terminal" for item in error.stream_attempts)


def test_done_without_finish_reason_is_not_a_complete_terminal(monkeypatch):
    incomplete = [_content('{"findings":[]}'), "data: [DONE]"]
    attempts = _install_responses(
        monkeypatch,
        [_Response(incomplete), _Response(incomplete)],
    )

    events, error = _collect_with_error()

    assert len(attempts) == 2
    assert not any(kind == "reply" for kind, _ in events)
    assert all(item["done_seen"] and not item["terminal_seen"] for item in error.stream_attempts)


@pytest.mark.parametrize("status_code", [400, 401, 402, 403, 429])
def test_http_errors_are_not_retried_and_keep_safe_status_metadata(monkeypatch, status_code):
    attempts = _install_responses(
        monkeypatch,
        [_Response([], status_code=status_code), _Response([_content("must not run")])],
    )

    with pytest.raises(requests.HTTPError) as error:
        list(llm.chat_iter("auditor", "task", "input"))

    assert len(attempts) == 1
    assert len(error.value.stream_attempts) == 1
    assert error.value.stream_attempts[0]["error_kind"] == "http_error"
    assert error.value.stream_attempts[0]["http_status"] == status_code
    assert not error.value.stream_attempts[0]["content_seen"]


def test_model_call_observer_records_usage_without_prompt_or_response(monkeypatch):
    attempts = _install_responses(
        monkeypatch,
        [_Response([_content("private response"), _terminal("stop"), _usage(), "data: [DONE]"])],
        role="builder",
    )
    observed = []

    with llm.model_call_observer(observed.append):
        events = list(llm.chat_iter("builder", "private system prompt", "private user prompt"))

    assert len(attempts) == 1
    assert events[-1][0] == "reply"
    assert len(observed) == 1
    record = observed[0]
    assert set(record) == {
        "role",
        "provider",
        "model",
        "attempt",
        "http_attempted",
        "http_status",
        "error_kind",
        "elapsed_seconds",
        "status",
        "finish_reason",
        "usage",
    }
    assert record["role"] == "builder"
    assert record["provider"] == MODEL_ROUTES["builder"].provider
    assert record["model"] == MODEL_ROUTES["builder"].model
    assert record["attempt"] == 1
    assert record["http_attempted"] is True
    assert record["error_kind"] is None
    assert record["status"] == "completed"
    assert record["finish_reason"] == "stop"
    assert record["usage"]["completion_tokens"] == 5
    assert "private system prompt" not in repr(record)
    assert "private user prompt" not in repr(record)
    assert "private response" not in repr(record)


def test_four_positional_llm_reply_arguments_remain_valid():
    reply = llm.LLMReply("{}", "test", "test-model", False)

    assert reply.stream_attempts == []
