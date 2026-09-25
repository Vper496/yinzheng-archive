"""Jev 客户端 — OpenRouter 通道（TypeSafe 系统一模型 jev-1.13）。

设计（docs/contracts/jev-interface.md）：
- 判断类调用默认走 Jev，LLM 是降级路径；
- 超时 2s（契约 §二）：判断门要快，不重试；
- 传输层可注入：tests 用假传输（拔网线也要能测降级），生产走 OpenRouter HTTP。

Key 约定：OPENROUTER_API_KEY 环境变量（key 不入库，红线4）。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, Callable

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "jev-1.13"
TIMEOUT_S = 2.0   # 契约 §二：Jev 超时 >2s 即降级


@dataclass
class JevResult:
    """单次判断结果：choice + 校准置信度 + 引擎元数据。"""
    choice: str
    confidence: float          # Jev 返回的校准概率（0-1）
    engine: str                # "jev" 或 "jev(<model>)"
    raw: dict[str, Any]
    latency_s: float

    @property
    def ok(self) -> bool:
        return self.engine.startswith("jev")


Transport = Callable[[str, str, float], dict]
"""transport(model: str, prompt: str, timeout_s: float) -> OpenAI 兼容响应 dict。
可注入假传输做测试；默认 _openrouter_transport 走 OpenRouter HTTP。"""


def _openrouter_transport(model: str, prompt: str, timeout_s: float) -> dict:
    import requests
    key = os.environ.get("OPENROUTER_API_KEY", "")
    resp = requests.post(
        OPENROUTER_URL,
        headers={"Authorization": f"Bearer {key}",
                 "HTTP-Referer": "https://yinzheng.local",
                 "X-Title": "yinzheng"},
        json={"model": model,
              "messages": [{"role": "user", "content": prompt}],
              "temperature": 0.0},
        timeout=timeout_s,
    )
    resp.raise_for_status()
    return resp.json()


class JevClient:
    """Jev 判断客户端。key 缺失/超时/异常 → 抛 JevError（由 gates 降级层接住）。"""

    def __init__(self, model: str | None = None, transport: Transport | None = None,
                 timeout_s: float = TIMEOUT_S):
        self.model = model or os.environ.get("JEV_MODEL", DEFAULT_MODEL)
        self.transport = transport or _openrouter_transport
        self.timeout_s = timeout_s

    def judge(self, prompt: str, choices: list[str]) -> JevResult:
        """发类型化判断问题，要求 Jev 只从 choices 里选并给校准置信度。"""
        import time
        full = (f"{prompt}\n\n只能从以下选项中选一个输出 JSON："
                f"{json.dumps(choices, ensure_ascii=False)}。"
                '输出 {"choice":"…","confidence":0-1}')
        t0 = time.time()
        resp = self.transport(self.model, full, self.timeout_s)
        content = resp["choices"][0]["message"]["content"]
        data = json.loads(content) if isinstance(content, str) else content
        choice = str(data.get("choice", "")).strip()
        if choice not in choices:
            raise ValueError(f"Jev 返回非法选项: {choice!r} ∉ {choices}")
        return JevResult(choice=choice,
                         confidence=float(data.get("confidence", 0.0)),
                         engine=f"jev({self.model})",
                         raw=data, latency_s=time.time() - t0)


class JevError(RuntimeError):
    """Jev 不可用/超时/输出非法——gates 层接住后降级 LLM。"""
