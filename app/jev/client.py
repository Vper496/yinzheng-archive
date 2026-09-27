"""Jev 客户端 — OpenRouter 通道（TypeSafe 系统一模型 typesafe/jev-1.13）。

设计（docs/contracts/jev-interface.md）：
- 判断类调用默认走 Jev，LLM 是降级路径；
- 超时 2s（契约 §二）：判断门要快，不重试；
- 传输层可注入：tests 用假传输（拔网线也要能测降级），生产走 OpenRouter HTTP。

Key 约定：OPENROUTER_API_KEY 环境变量（key 不入库，红线4）。
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

OPENROUTER_URL = "https://openrouter.ai/api/alpha/decisions"
DEFAULT_MODEL = "typesafe/jev-1.13"
TIMEOUT_S = 2.0  # 契约 §二：Jev 超时 >2s 即降级


@dataclass
class JevResult:
    """单次判断结果：choice + 校准置信度 + 引擎元数据。"""

    choice: str
    confidence: float  # Jev 返回的校准概率（0-1）
    engine: str  # "jev" 或 "jev(<model>)"
    raw: dict[str, Any]
    latency_s: float

    @property
    def ok(self) -> bool:
        return self.engine.startswith("jev")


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
    import requests

    key = os.environ.get("OPENROUTER_API_KEY", "")
    effective_criteria = criteria or {c: f"选项「{c}」" for c in choices}
    resp = requests.post(
        OPENROUTER_URL,
        headers={
            "Authorization": f"Bearer {key}",
            "HTTP-Referer": "https://yinzheng.local",
            "X-Title": "yinzheng",
        },
        json={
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
        timeout=timeout_s,
    )
    resp.raise_for_status()
    return resp.json()


class JevClient:
    """Jev 判断客户端。key 缺失/超时/异常 → 抛 JevError（由 gates 降级层接住）。"""

    def __init__(
        self,
        model: str | None = None,
        transport: Transport | None = None,
        timeout_s: float = TIMEOUT_S,
    ):
        self.model = model or os.environ.get("JEV_MODEL", DEFAULT_MODEL)
        self.transport = transport or _openrouter_transport
        self.timeout_s = timeout_s

    def judge(
        self, prompt: str, choices: list[str], criteria: dict[str, str] | None = None
    ) -> JevResult:
        """发类型化判断问题，要求 Jev 只从 choices 里选并给校准置信度。

        criteria：选项→实质判断标准（D26 契约 §五）；强烈建议传入——
        缺省占位描述会让 Jev 凭先验从严（事故根因，见契约 §五 复盘）。
        """
        import time

        t0 = time.time()
        resp = self.transport(self.model, prompt, choices, self.timeout_s, criteria)
        ans = (resp.get("answers") or {}).get("decision") or {}
        choice = str(ans.get("choice", "")).strip()
        if choice not in choices:
            raise ValueError(f"Jev 返回非法选项: {choice!r} ∉ {choices}")
        return JevResult(
            choice=choice,
            confidence=float(ans.get("confidence", 0.0)),
            engine=f"jev({resp.get('model') or self.model})",
            raw=ans,
            latency_s=time.time() - t0,
        )


class JevError(RuntimeError):
    """Jev 不可用/超时/输出非法——gates 层接住后降级 LLM。"""
