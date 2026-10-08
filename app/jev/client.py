"""Jev 客户端 — OpenRouter 通道（TypeSafe 系统一模型 typesafe/jev-1.13）。

设计（docs/contracts/jev-interface.md）：
- 判断类调用默认走 Jev，LLM 是降级路径；
- HTTP 超时 2s（契约 §二），超时不重试；瞬时限额由共享调度有界恢复；
- 传输层可注入：tests 用假传输（拔网线也要能测降级），生产走 OpenRouter HTTP。

Key 约定：OPENROUTER_API_KEY 环境变量（key 不入库，红线4）。
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Any

from ..diagnostics import log_diagnostic
from .provider import route_settings
from .transport import post_decisions

OPENROUTER_URL = "https://openrouter.ai/api/alpha/decisions"
DEFAULT_MODEL = "typesafe/jev-1.13"
TIMEOUT_S = 2.0  # 契约 §二：Jev 超时 >2s 即降级


@dataclass
class JevResult:
    """单次判断结果：choice + 校准置信度 + 引擎元数据。"""

    choice: str
    confidence: float  # 概率分布的集中程度；不是单条答案正确率
    engine: str  # "jev" 或 "jev(<model>)"
    raw: dict[str, Any]
    latency_s: float
    provider: str = "unknown"
    model: str = ""
    request_attempts: int | None = None
    request_latency_s: float = 0.0

    @property
    def ok(self) -> bool:
        return self.engine.startswith(("jev", "decision("))


@dataclass
class JevNoulResult:
    """Probability of yes. Noul has no separate Choice confidence."""

    noul: float
    engine: str
    raw: dict[str, Any]
    latency_s: float
    provider: str = "unknown"
    model: str = ""
    request_attempts: int | None = None
    request_latency_s: float = 0.0


Transport = Callable[..., dict]
"""transport(model, prompt, choices, timeout_s, criteria=None) -> decisions API 原始响应 dict。
可注入假传输做测试；默认 _openrouter_transport 走 OpenRouter HTTP。
criteria：选项→实质判断标准（D26 契约 §五：禁止占位描述，标准文案见 gates）。"""


def _openrouter_transport(
    model: str,
    prompt: str,
    choices: list[str],
    timeout_s: float,
    criteria: dict[str, str] | None = None,
    *,
    observer: Callable[[dict], None] | None = None,
) -> dict:
    """Jev 是 decisions 模型——不走 chat/completions，走 alpha/decisions（不带 /v1）。

    实测请求体（2026-09-25 逐字段探明）：
      {"model": "typesafe/jev-1.13", "state": <上下文>,
       "questions": {"decision": {"type": "choice", "instructions": …,
                                  "criteria": {选项: 描述}}}}
    返回 answers.decision = {choice, probabilities, confidence}（校准置信度，
    低置信时概率分布诚实摊开——正是升级门要的原生行为）。单次 ≈$1.5e-5。

    criteria：调用方传入的实质判断标准（D26）；缺省时回退占位描述——
    ⚠️ 占位等于让 Jev 凭先验从严判断（2026-09-25 事故根因），生产路径必须传。
    """
    effective_criteria = criteria or {c: f"选项「{c}」" for c in choices}
    return _observed_post(
        {
            "model": model,
            "state": prompt,
            "questions": {
                "decision": {
                    "type": "choice",
                    "instructions": "从选项中选最匹配的一个，依据 criteria 给出的判定标准",
                    "criteria": effective_criteria,
                }
            },
        },
        timeout_s,
        observer=observer,
    )


def _openrouter_batch_transport(
    model: str,
    state: str | dict | list,
    questions: dict[str, dict],
    timeout_s: float,
    *,
    observer: Callable[[dict], None] | None = None,
) -> dict:
    return _observed_post(
        {"model": model, "state": state, "questions": questions},
        timeout_s,
        observer=observer,
    )


def _observed_post(
    body: dict, timeout_s: float, *, observer: Callable[[dict], None] | None = None
) -> dict:
    started = time.monotonic()
    attempts = []

    def record(event: dict) -> None:
        log_diagnostic(event)
        attempts.append(dict(event))
        if observer is not None:
            observer(dict(event))

    try:
        response = post_decisions(body, timeout_s, observer=record)
    except Exception as error:
        observation = getattr(error, "transport_observation", {})
        if not isinstance(observation, dict):
            observation = {}
        observation = dict(observation)
        observation.setdefault("attempts", len(attempts))
        observation.setdefault("elapsed_s", time.monotonic() - started)
        error.transport_observation = observation
        raise
    if not isinstance(response, dict):
        return response
    observed = dict(response)
    observed["_jev_provider"] = route_settings()["provider"]
    observed["_jev_transport_observation"] = {
        "attempts": len(attempts),
        "retries": max(0, len(attempts) - 1),
        "elapsed_s": time.monotonic() - started,
    }
    return observed


class JevClient:
    """Jev 判断客户端。key 缺失/超时/异常 → 抛 JevError（由 gates 降级层接住）。"""

    def __init__(
        self,
        model: str | None = None,
        transport: Transport | None = None,
        timeout_s: float = TIMEOUT_S,
        batch_transport: Callable[..., dict] | None = None,
        *,
        observer: Callable[[dict], None] | None = None,
    ):
        route = route_settings()
        self.provider = route["provider"]
        self.model = model or route["model"]
        self.observer = observer
        self.transport = transport or partial(_openrouter_transport, observer=observer)
        self.timeout_s = timeout_s
        self.batch_transport = batch_transport or partial(
            _openrouter_batch_transport, observer=observer
        )

    def judge_many(
        self, state: str | dict | list, questions: dict[str, dict]
    ) -> dict[str, JevResult]:
        results = self.evaluate_many(state, questions)
        if any(not isinstance(answer, JevResult) for answer in results.values()):
            raise JevError("judge_many requires Choice questions")
        return results

    def evaluate_many(
        self,
        state: str | dict | list,
        questions: dict[str, dict],
        *,
        timeout_s: float | None = None,
    ) -> dict[str, JevResult | JevNoulResult]:
        """One shared state, one typed answer per item; missing answers are failures."""
        import time

        if not questions:
            return {}
        if not isinstance(questions, dict):
            raise JevError("Jev questions must be an object")
        for key, question in questions.items():
            if not isinstance(key, str) or not isinstance(question, dict):
                raise JevError("Jev question IDs and definitions must be objects")
            question_type = question.get("type", "choice")
            if question_type == "noul":
                continue
            criteria = question.get("criteria")
            if question_type != "choice" or not isinstance(criteria, dict) or not criteria:
                raise JevError("Choice questions require a non-empty criteria object")
            if any(not isinstance(choice, str) for choice in criteria):
                raise JevError("Choice criteria IDs must be strings")
        started = time.monotonic()
        request_timeout = self._request_timeout(timeout_s)
        try:
            response = self.batch_transport(self.model, state, questions, request_timeout)
        except Exception as exc:
            raise self._with_transport_error(exc) from exc
        if not isinstance(response, dict) or response.get("mock") is True:
            raise JevError("Jev returned a non-object or mock response")
        observation = response.get("_jev_transport_observation")
        if not isinstance(observation, dict):
            observation = {}
        answers = response.get("answers")
        if not isinstance(answers, dict) or set(answers) != set(questions):
            raise self._response_error(
                "Routing answers do not match the requested item IDs", observation
            )
        attempts = observation.get("attempts")
        if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 0:
            attempts = None
        request_latency = observation.get("elapsed_s", 0.0)
        if (
            isinstance(request_latency, bool)
            or not isinstance(request_latency, (int, float))
            or not math.isfinite(request_latency)
            or request_latency < 0
        ):
            request_latency = 0.0
        provider = response.get("_jev_provider", "unknown")
        if not isinstance(provider, str) or not provider:
            provider = "unknown"
        model = response.get("model") or self.model
        results = {}
        for key, question in questions.items():
            answer = answers[key]
            if question.get("type") == "noul":
                value = answer.get("noul") if isinstance(answer, dict) else None
                if (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not math.isfinite(value)
                    or not 0 <= value <= 1
                ):
                    raise self._response_error("Invalid routing Noul probability", observation)
                results[key] = JevNoulResult(
                    noul=float(value),
                    engine=(
                        f"decision({provider}/{model})" if provider == "aliyun" else f"jev({model})"
                    ),
                    raw=answer,
                    latency_s=time.monotonic() - started,
                    provider=provider,
                    model=str(model),
                    request_attempts=attempts,
                    request_latency_s=float(request_latency),
                )
                continue
            if not isinstance(answer, dict):
                raise self._response_error("Invalid routing answer object", observation)
            choice = answer.get("choice")
            if not isinstance(choice, str) or choice not in question["criteria"]:
                raise self._response_error("Invalid routing choice", observation)
            try:
                confidence = self._probability(answer.get("confidence"), "routing confidence")
                self._validate_probability_map(
                    answer.get("probabilities"), set(question["criteria"])
                )
            except JevError as exc:
                raise self._response_error(str(exc), observation) from exc
            results[key] = JevResult(
                choice=choice,
                confidence=confidence,
                engine=(
                    f"decision({provider}/{model})" if provider == "aliyun" else f"jev({model})"
                ),
                raw=answer,
                latency_s=time.monotonic() - started,
                provider=provider,
                model=str(model),
                request_attempts=attempts,
                request_latency_s=float(request_latency),
            )
        return results

    @staticmethod
    def _probability(value: Any, label: str) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise JevError(f"Invalid {label}")
        result = float(value)
        if not math.isfinite(result) or not 0 <= result <= 1:
            raise JevError(f"Invalid {label}")
        return result

    @classmethod
    def _validate_probability_map(
        cls, values: Any, allowed_choices: set[str] | None = None
    ) -> None:
        if values is None:
            return
        if not isinstance(values, dict) or any(not isinstance(key, str) for key in values):
            raise JevError("Invalid choice probability distribution")
        if allowed_choices is not None and not set(values) <= allowed_choices:
            raise JevError("Probability distribution contains unknown choices")
        for value in values.values():
            cls._probability(value, "choice probability")

    @staticmethod
    def _response_error(message: str, observation: dict) -> JevError:
        error = JevError(message)
        if observation:
            error.transport_observation = dict(observation)
        return error

    def _request_timeout(self, timeout_s: float | None) -> float:
        value = self.timeout_s if timeout_s is None else timeout_s
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value <= 0
        ):
            raise JevError("Jev request deadline expired")
        return min(float(value), float(self.timeout_s))

    @staticmethod
    def _with_transport_error(error: Exception) -> JevError:
        failure = JevError(f"Jev transport failed: {type(error).__name__}")
        observation = getattr(error, "transport_observation", None)
        if isinstance(observation, dict):
            failure.transport_observation = observation
        return failure

    def judge(
        self,
        prompt: str,
        choices: list[str],
        criteria: dict[str, str] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> JevResult:
        """发类型化判断问题，要求 Jev 只从 choices 里选并给校准置信度。

        criteria：选项→实质判断标准（D26 契约 §五）；强烈建议传入——
        缺省占位描述会让 Jev 凭先验从严（事故根因，见契约 §五 复盘）。
        """
        import time

        if (
            not isinstance(choices, list)
            or not choices
            or any(not isinstance(choice, str) for choice in choices)
            or len(set(choices)) != len(choices)
        ):
            raise JevError("Jev choices must be unique non-empty strings")
        if criteria is not None and (
            not isinstance(criteria, dict)
            or set(criteria) != set(choices)
            or any(not isinstance(value, str) or not value.strip() for value in criteria.values())
        ):
            raise JevError("Jev criteria must describe every choice")

        started = time.monotonic()
        request_timeout = self._request_timeout(timeout_s)
        try:
            response = self.transport(self.model, prompt, choices, request_timeout, criteria)
        except Exception as exc:
            raise self._with_transport_error(exc) from exc
        if not isinstance(response, dict) or response.get("mock") is True:
            raise JevError("Jev returned a non-object or mock response")
        observation = response.get("_jev_transport_observation")
        if not isinstance(observation, dict):
            observation = {}
        answers = response.get("answers")
        answer = answers.get("decision") if isinstance(answers, dict) else None
        if not isinstance(answer, dict):
            raise self._response_error("Jev response is missing the decision answer", observation)
        choice = answer.get("choice")
        if not isinstance(choice, str) or choice not in choices:
            raise self._response_error(f"Jev returned an invalid choice: {choice!r}", observation)
        try:
            confidence = self._probability(answer.get("confidence"), "confidence")
            self._validate_probability_map(answer.get("probabilities"), set(choices))
        except JevError as exc:
            raise self._response_error(str(exc), observation) from exc
        attempts = observation.get("attempts")
        if isinstance(attempts, bool) or not isinstance(attempts, int) or attempts < 0:
            attempts = None
        request_latency = observation.get("elapsed_s", 0.0)
        if (
            isinstance(request_latency, bool)
            or not isinstance(request_latency, (int, float))
            or not math.isfinite(request_latency)
            or request_latency < 0
        ):
            request_latency = 0.0
        provider = response.get("_jev_provider", "unknown")
        if not isinstance(provider, str) or not provider:
            provider = "unknown"
        model = response.get("model") or self.model
        return JevResult(
            choice=choice,
            confidence=confidence,
            engine=(f"decision({provider}/{model})" if provider == "aliyun" else f"jev({model})"),
            raw=answer,
            latency_s=time.monotonic() - started,
            provider=provider,
            model=str(model),
            request_attempts=attempts,
            request_latency_s=float(request_latency),
        )


class JevError(RuntimeError):
    """Jev 不可用/超时/输出非法——gates 层接住后降级 LLM。"""
