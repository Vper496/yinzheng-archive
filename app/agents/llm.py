"""印证 · LLM 路由 — Mock/真实双模。

Mock 必须显式请求；真实模式缺凭据时报告未就绪。
真实模式使用同一接口，OpenAI 兼容 REST。
审计要求：每次真实调用记录 provider/model/版本（进 AuditRecord）。
"""

from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from threading import Timer
from typing import Any, Callable, Iterator

from ..cancellation import check_cancelled
from ..config import MODEL_ROUTES, ModelRoute
from ..diagnostics import exception_details, log_diagnostic


@dataclass
class LLMReply:
    content: str
    provider: str
    model: str
    mock: bool
    stream_attempts: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)
    callback_errors: int = 0


class LLMStreamError(RuntimeError):
    """A real stream did not produce a complete content response."""

    def __init__(self, message: str, stream_attempts: list[dict[str, Any]]) -> None:
        super().__init__(message)
        self.stream_attempts = _copy_stream_attempts(stream_attempts)


_MODEL_CALL_OBSERVER: ContextVar[Callable[[dict[str, Any]], None] | None] = ContextVar(
    "model_call_observer", default=None
)


@contextmanager
def model_call_observer(
    callback: Callable[[dict[str, Any]], None] | None,
) -> Iterator[None]:
    """Observe real HTTP attempts without retaining prompts, replies, or keys."""
    token: Token = _MODEL_CALL_OBSERVER.set(callback)
    try:
        yield
    finally:
        _MODEL_CALL_OBSERVER.reset(token)


def _publish_model_attempt(payload: dict[str, Any]) -> None:
    observer = _MODEL_CALL_OBSERVER.get()
    if observer is None:
        return
    try:
        observer(payload)
    except Exception:
        # Accounting must never change whether a provider result is accepted.
        pass


_SAFE_USAGE_FIELDS = {
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "input_tokens",
    "output_tokens",
}
_SAFE_USAGE_DETAIL_FIELDS = {
    "cached_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
    "reasoning_tokens",
    "audio_tokens",
    "accepted_prediction_tokens",
    "rejected_prediction_tokens",
}
_SAFE_FINISH_REASONS = {"stop", "length", "tool_calls", "function_call", "content_filter"}


def _attempt_metadata(attempt: int) -> dict[str, Any]:
    return {
        "attempt": attempt,
        "provider": None,
        "model": None,
        "terminal_seen": False,
        "done_seen": False,
        "finish_reason": None,
        "usage": {},
        "content_seen": False,
        "reasoning_seen": False,
        "error_kind": None,
        "http_attempted": False,
    }


def _safe_usage(value: Any) -> dict[str, Any]:
    """Keep numeric token counts only; provider payload text never enters telemetry."""
    if not isinstance(value, dict):
        return {}
    safe: dict[str, Any] = {}
    for key in _SAFE_USAGE_FIELDS:
        count = value.get(key)
        if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
            safe[key] = count
    for section in (
        "prompt_tokens_details",
        "completion_tokens_details",
        "input_tokens_details",
        "output_tokens_details",
    ):
        details = value.get(section)
        if not isinstance(details, dict):
            continue
        selected = {
            key: count
            for key, count in details.items()
            if key in _SAFE_USAGE_DETAIL_FIELDS
            and isinstance(count, int)
            and not isinstance(count, bool)
            and count >= 0
        }
        if selected:
            safe[section] = selected
    return safe


def _copy_stream_attempts(attempts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            **attempt,
            "usage": dict(attempt.get("usage", {})),
        }
        for attempt in attempts
    ]


def _set_finish_reason(metadata: dict[str, Any], value: Any) -> None:
    if value is None:
        return
    metadata["terminal_seen"] = True
    metadata["finish_reason"] = (
        value if isinstance(value, str) and value in _SAFE_FINISH_REASONS else "other"
    )


def _merge_usage(metadata: dict[str, Any], value: Any) -> None:
    safe = _safe_usage(value)
    if safe:
        current = metadata["usage"]
        for key, item in safe.items():
            if isinstance(item, dict) and isinstance(current.get(key), dict):
                current[key].update(item)
            else:
                current[key] = item


def _attach_stream_attempts(error: Exception, attempts: list[dict[str, Any]]) -> None:
    error.stream_attempts = _copy_stream_attempts(attempts)


def _aggregate_usage(attempts: list[dict[str, Any]]) -> dict[str, Any]:
    total: dict[str, Any] = {}
    for attempt in attempts:
        usage = attempt.get("usage", {})
        if not isinstance(usage, dict):
            continue
        for key, value in usage.items():
            if isinstance(value, dict):
                details = total.setdefault(key, {})
                for detail_key, count in value.items():
                    details[detail_key] = details.get(detail_key, 0) + count
            elif isinstance(value, int) and not isinstance(value, bool):
                total[key] = total.get(key, 0) + value
    return total


def _close_response(response: Any) -> None:
    close = getattr(response, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            pass


def _mock_reply(role: str, prompt: str, fixture: dict[str, Any] | None) -> str:
    """Mock 模式：返回与角色匹配的固定样例（联调与测试专用，不产生业务判断）。"""
    if fixture and role in fixture:
        return json.dumps(fixture[role], ensure_ascii=False)
    return json.dumps({"findings": [], "coverage": []}, ensure_ascii=False)


def chat(
    role: str,
    system: str,
    user: str,
    *,
    fixture: dict | None = None,
    json_mode: bool = True,
    force_mock: bool = False,
    deadline_seconds: float | None = None,
    max_input_chars: int | None = None,
    max_output_chars: int | None = None,
    max_tokens: int | None = None,
    max_attempts: int | None = None,
    event_callback=None,
) -> LLMReply:
    """按角色路由调用大模型（整包版）。只有 force_mock 使用 Mock。
    委托 chat_iter 单实现；reply.content 恒为权威全文。"""
    reply: LLMReply | None = None
    for kind, val in chat_iter(
        role,
        system,
        user,
        fixture=fixture,
        json_mode=json_mode,
        force_mock=force_mock,
        deadline_seconds=deadline_seconds,
        max_input_chars=max_input_chars,
        max_output_chars=max_output_chars,
        max_tokens=max_tokens,
        max_attempts=max_attempts,
        event_callback=event_callback,
    ):
        if kind == "reply":
            reply = val
    assert reply is not None, "chat_iter 必然产出 reply"
    return reply


def chat_iter(
    role: str,
    system: str,
    user: str,
    *,
    fixture: dict | None = None,
    json_mode: bool = True,
    force_mock: bool = False,
    deadline_seconds: float | None = None,
    max_input_chars: int | None = None,
    max_output_chars: int | None = None,
    max_tokens: int | None = None,
    max_attempts: int | None = None,
    event_callback=None,
):
    """流式版 chat（D22 真流式）：逐步 yield ("delta", 文本增量)，最后 yield ("reply", LLMReply)。

    底层增量只供传输进度观察。主链 Functional Builder 在完整终包校验后
    交付候选；旧 build_stream 的真实入口在 Builder 完成后交付结果。
    网络重试时先 yield ("reset", None)：增量消费方应清空已累积状态防重复。
    """
    route: ModelRoute = MODEL_ROUTES[role]
    key = os.environ.get(route.api_env)

    # The builder gets explicit conservative defaults while callers can narrow
    # them. Other roles retain their previous limits and retry behavior.
    if role == "builder":
        deadline_seconds = 900.0 if deadline_seconds is None else deadline_seconds
        max_input_chars = 80_000 if max_input_chars is None else max_input_chars
        max_output_chars = 100_000 if max_output_chars is None else max_output_chars
        max_tokens = 16_384 if max_tokens is None else max_tokens
        max_attempts = 1 if max_attempts is None else max_attempts
    else:
        max_attempts = 2 if max_attempts is None else max_attempts

    if deadline_seconds is not None and deadline_seconds <= 0:
        raise LLMStreamError("LLM deadline 已耗尽", [])
    if max_attempts not in (1, 2):
        raise ValueError("max_attempts must be 1 or 2")
    if max_input_chars is not None and len(system) + len(user) > max_input_chars:
        raise LLMStreamError("LLM input character budget exceeded", [])
    if max_output_chars is not None and max_output_chars <= 0:
        raise ValueError("max_output_chars must be positive")
    if max_tokens is not None and max_tokens <= 0:
        raise ValueError("max_tokens must be positive")

    deadline_at = time.monotonic() + deadline_seconds if deadline_seconds is not None else None
    callback_errors = 0

    def publish(event: dict[str, Any]) -> None:
        nonlocal callback_errors
        if event_callback is None:
            return
        try:
            event_callback(event)
        except Exception:
            # Progress reporting is advisory and cannot invalidate a result.
            callback_errors += 1

    if force_mock:
        content = _mock_reply(role, user, fixture)
        yield ("delta", content)
        yield ("reply", LLMReply(content=content, provider="mock", model="mock-1", mock=True))
        return

    if not key:
        raise LLMStreamError(f"LLM role {role} is not configured", [])

    # 真实调用：OpenAI 兼容 REST（智谱/DeepSeek 均兼容）
    import requests  # 延迟导入，Mock 模式零依赖

    endpoints = {
        "zhipu": "https://open.bigmodel.cn/api/paas/v4/chat/completions",
        "deepseek": "https://api.deepseek.com/chat/completions",
    }
    payload = {
        "model": route.model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": route.temperature,
        "stream": True,  # 流式：字节持续到达，超时语义可靠且进度可见
        # 调用方的显式额度包含思考及正文；未传额度才使用厂商默认值。
        **(
            {"max_tokens": max_tokens or 16_384}
            if route.provider == "zhipu"
            else ({"max_tokens": max_tokens} if max_tokens is not None else {})
        ),
        # 思考与正文共享 completion 预算；低思考档仍需显式上限和完整终包检查。
        **(
            {"reasoning_effort": route.reasoning_effort}
            if route.provider in {"zhipu", "deepseek"} and route.reasoning_effort
            else {}
        ),
        **({"response_format": {"type": "json_object"}} if json_mode else {}),
    }
    # Builder calls use one paid request; other roles retain the older retry
    # behavior unless their caller explicitly narrows the attempt budget.
    attempts: list[dict[str, Any]] = []
    for attempt in range(1, max_attempts + 1):
        attempt_meta = _attempt_metadata(attempt)
        attempt_started = time.monotonic()
        attempt_meta["role"] = role
        attempt_meta["provider"] = route.provider
        attempt_meta["model"] = route.model

        def record_attempt() -> None:
            if not any(item is attempt_meta for item in attempts):
                attempt_meta["elapsed_seconds"] = round(time.monotonic() - attempt_started, 3)
                attempt_meta["status"] = (
                    "completed"
                    if attempt_meta.get("error_kind") is None
                    else attempt_meta["error_kind"]
                )
                attempts.append(attempt_meta)
                log_diagnostic(dict(attempt_meta))
                if not attempt_meta["http_attempted"]:
                    return
                _publish_model_attempt(
                    {
                        "role": role,
                        "provider": route.provider,
                        "model": route.model,
                        "attempt": attempt,
                        "http_attempted": True,
                        "http_status": attempt_meta.get("http_status"),
                        "error_kind": attempt_meta.get("error_kind"),
                        **{
                            key: attempt_meta[key]
                            for key in (
                                "exception_type",
                                "cause_types",
                                "error_reason",
                                "failure_phase",
                            )
                            if key in attempt_meta
                        },
                        "elapsed_seconds": attempt_meta["elapsed_seconds"],
                        "status": attempt_meta["status"],
                        "finish_reason": attempt_meta["finish_reason"],
                        "usage": dict(attempt_meta.get("usage", {})),
                    }
                )

        try:
            collected: list[str] = []
            collected_chars = 0
            remaining = None if deadline_at is None else deadline_at - time.monotonic()
            if remaining is not None and remaining <= 0:
                attempt_meta["error_kind"] = "deadline_exceeded"
                record_attempt()
                raise LLMStreamError("LLM 总 deadline 已耗尽", attempts)
            timeout = (
                (15, 300) if remaining is None else (min(15.0, remaining), max(0.001, remaining))
            )
            attempt_meta["http_attempted"] = True
            check_cancelled()
            response_context = requests.post(
                endpoints[route.provider],
                headers={"Authorization": f"Bearer {key}"},
                json=payload,
                stream=True,
                timeout=timeout,
            )
            timer = None
            try:
                with response_context as resp:
                    response_status = getattr(resp, "status_code", None)
                    if isinstance(response_status, int) and not isinstance(response_status, bool):
                        attempt_meta["http_status"] = response_status
                    if deadline_at is not None:
                        remaining = deadline_at - time.monotonic()
                        if remaining <= 0:
                            attempt_meta["error_kind"] = "deadline_exceeded"
                            record_attempt()
                            raise LLMStreamError("LLM 总 deadline 已耗尽", attempts)
                        timer = Timer(remaining, _close_response, args=(resp,))
                        timer.daemon = True
                        timer.start()
                    resp.raise_for_status()
                    for line in resp.iter_lines(decode_unicode=True):
                        if deadline_at is not None and time.monotonic() >= deadline_at:
                            attempt_meta["error_kind"] = "deadline_exceeded"
                            record_attempt()
                            if attempt_meta["content_seen"]:
                                yield ("reset", None)
                            raise LLMStreamError("LLM 总 deadline 已耗尽", attempts)
                        if not line or not line.startswith("data:"):
                            continue
                        data = line.removeprefix("data:").strip()
                        if data == "[DONE]":
                            attempt_meta["done_seen"] = True
                            break
                        try:
                            chunk = json.loads(data)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(chunk, dict):
                            continue
                        if chunk.get("error") is not None:
                            attempt_meta["error_kind"] = "provider_error"
                            record_attempt()
                            if attempt_meta["content_seen"]:
                                yield ("reset", None)
                            raise LLMStreamError(
                                "Provider stream returned an error event", attempts
                            )
                        _merge_usage(attempt_meta, chunk.get("usage"))
                        choices = chunk.get("choices")
                        if not isinstance(choices, list):
                            continue
                        for choice in choices:
                            if not isinstance(choice, dict):
                                continue
                            _set_finish_reason(attempt_meta, choice.get("finish_reason"))
                            delta = choice.get("delta")
                            if not isinstance(delta, dict):
                                continue
                            piece = delta.get("content")
                            if isinstance(piece, str) and piece:
                                if (
                                    max_output_chars is not None
                                    and collected_chars + len(piece) > max_output_chars
                                ):
                                    attempt_meta["error_kind"] = "output_budget_exceeded"
                                    record_attempt()
                                    if attempt_meta["content_seen"]:
                                        yield ("reset", None)
                                    raise LLMStreamError(
                                        "LLM output character budget exceeded", attempts
                                    )
                                attempt_meta["content_seen"] = True
                                collected.append(piece)
                                collected_chars += len(piece)
                                publish(
                                    {
                                        "event_type": "llm_progress",
                                        "provider": route.provider,
                                        "model": route.model,
                                        "content_chars": collected_chars,
                                    }
                                )
                                yield ("delta", piece)
                            for reasoning_key in ("reasoning_content", "reasoning", "analysis"):
                                if delta.get(reasoning_key):
                                    attempt_meta["reasoning_seen"] = True
            finally:
                if timer is not None:
                    timer.cancel()

            check_cancelled()
            if attempt_meta["finish_reason"] == "length":
                attempt_meta["error_kind"] = "length_truncated"
                record_attempt()
                if attempt_meta["content_seen"]:
                    yield ("reset", None)
                raise LLMStreamError("流式响应被 length 截断，不能作为完整结果", attempts)
            if attempt_meta["terminal_seen"] and attempt_meta["finish_reason"] != "stop":
                attempt_meta["error_kind"] = "non_stop_finish"
                record_attempt()
                if attempt_meta["content_seen"]:
                    yield ("reset", None)
                raise LLMStreamError(
                    "流式响应以非 stop 原因结束，不能作为完整结果",
                    attempts,
                )
            if not attempt_meta["done_seen"] or not attempt_meta["terminal_seen"]:
                attempt_meta["error_kind"] = "incomplete_terminal"
                record_attempt()
                if attempt < max_attempts:
                    print(
                        f"[llm] {route.provider} 第{attempt}次流无完整终包，重试",
                        flush=True,
                    )
                    yield ("reset", None)
                    continue
                if attempt_meta["content_seen"]:
                    yield ("reset", None)
                raise LLMStreamError("流式响应缺少完整终包或 [DONE]", attempts)

            content = "".join(collected).strip()
            if not content:
                attempt_meta["error_kind"] = "empty_content"
                record_attempt()
                if attempt < max_attempts:
                    print(
                        f"[llm] {route.provider} 第{attempt}次终包无 content，重试",
                        flush=True,
                    )
                    yield ("reset", None)
                    continue
                if attempt_meta["content_seen"]:
                    yield ("reset", None)
                raise LLMStreamError("流式终包无 content，已耗尽两次请求", attempts)

            record_attempt()
            usage = _aggregate_usage(attempts)
            publish(
                {
                    "event_type": "llm_complete",
                    "provider": route.provider,
                    "model": route.model,
                    "usage": usage,
                }
            )
            yield (
                "reply",
                LLMReply(
                    content=content,
                    provider=route.provider,
                    model=route.model,
                    mock=False,
                    stream_attempts=_copy_stream_attempts(attempts),
                    usage=usage,
                    callback_errors=callback_errors,
                ),
            )
            return
        except (
            requests.Timeout,
            requests.ConnectionError,
            requests.exceptions.ChunkedEncodingError,
        ) as e:
            attempt_meta.update(exception_details(e, phase="http_stream"))
            attempt_meta["error_kind"] = (
                "deadline_exceeded"
                if deadline_at is not None and time.monotonic() >= deadline_at
                else "transport_error"
            )
            record_attempt()
            if attempt_meta["error_kind"] == "deadline_exceeded":
                raise LLMStreamError("LLM 总 deadline 已耗尽", attempts) from e
            print(
                f"[llm] {route.provider} 第{attempt}次超时/断连，{'重试' if attempt == 1 else '放弃'}",
                flush=True,
            )
            if attempt < max_attempts:
                yield ("reset", None)  # 通知增量消费方清空状态，防重试导致重复候选
                continue
            if attempt_meta["content_seen"]:
                yield ("reset", None)
            raise LLMStreamError(
                f"LLM 流式调用重试后仍失败（{route.provider}/{route.model}）",
                attempts,
            ) from e
        except requests.HTTPError as e:
            attempt_meta.update(exception_details(e, phase="http_stream"))
            attempt_meta["error_kind"] = "http_error"
            status = getattr(getattr(e, "response", None), "status_code", None)
            if isinstance(status, int):
                attempt_meta["http_status"] = status
            record_attempt()
            _attach_stream_attempts(e, attempts)
            raise
        except requests.RequestException as e:
            attempt_meta.update(exception_details(e, phase="http_stream"))
            attempt_meta["error_kind"] = "request_error"
            record_attempt()
            _attach_stream_attempts(e, attempts)
            raise
        except LLMStreamError:
            raise
        except Exception as e:
            attempt_meta.update(exception_details(e, phase="http_stream"))
            attempt_meta["error_kind"] = "unexpected_error"
            record_attempt()
            _attach_stream_attempts(e, attempts)
            raise
