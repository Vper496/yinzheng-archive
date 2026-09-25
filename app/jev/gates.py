"""Jev 四判断插槽（契约 §一）+ LLM 降级路径。

每个插槽 = 同一语义的两次实现：
- jev 路径：JevClient.judge（System 1，快、便宜）
- 降级路径：llm.chat（System 2，GLM-Flash 起步）
插槽方法返回 GateResult：choice + confidence + degraded 标志 + 降级原因——
orchestrator/前端把 degraded=True 转成 jev_degraded 事件（答辩的双保险）。

降级触发（契约 §二，任一）：JevError（超时/不可用/非法输出）/ 置信度 < min_confidence。
"""
from __future__ import annotations

import json
from dataclasses import dataclass

from ..agents import llm
from .client import JevClient, JevError

MIN_CONFIDENCE = 0.6   # 低于此值降级 LLM（与 judge_agreement κ=0.6 线呼应）


@dataclass
class GateResult:
    choice: str
    confidence: float
    engine: str            # jev(...) / llm_fallback
    degraded: bool         # True=Jev 失败走了 LLM（→ jev_degraded 事件）
    degrade_reason: str = ""
    raw: dict | None = None


def _via_jev(client: JevClient, prompt: str, choices: list[str]) -> GateResult:
    r = client.judge(prompt, choices)
    return GateResult(choice=r.choice, confidence=r.confidence,
                      engine=r.engine, degraded=False, raw=r.raw)


def _via_llm(fallback_role: str, system: str, user: str,
             choices: list[str], reason: str = "") -> GateResult:
    """降级路径：同一插槽改走 LLM（GLM-Flash 起步，契约 §二）。"""
    reply = llm.chat(fallback_role, system,
                     user + f"\n只能选：{choices}，输出 JSON "
                     '{"choice":"…","confidence":0-1}',
                     json_mode=True, force_mock=False)
    try:
        data = json.loads(reply.content)
        choice = str(data.get("choice", "")).strip()
        if choice not in choices:
            raise ValueError(choice)
        conf = float(data.get("confidence", 0.5))
    except Exception:
        choice, conf = choices[0], 0.0
    return GateResult(choice=choice, confidence=conf,
                      engine="llm_fallback", degraded=True, degrade_reason=reason)


class JevGates:
    """四插槽门。client 传 None 时自动构造（key 缺失时 judge 会抛 JevError → 降级）。"""

    def __init__(self, client: JevClient | None = None,
                 min_confidence: float = MIN_CONFIDENCE):
        self.client = client or JevClient()
        self.min_confidence = min_confidence

    def _with_fallback(self, jev_fn, fallback_llm) -> GateResult:
        try:
            r = jev_fn()
            if r.confidence < self.min_confidence:
                return fallback_llm(f"置信度{r.confidence:.2f}<{self.min_confidence}")
            return r
        except Exception as e:   # JevError/超时/网络/非法输出——一刀切降级
            return fallback_llm(f"jev不可用:{str(e)[:60]}")

    # 插槽1 · coverage_verdict 要件覆盖判定
    def coverage_verdict(self, element_desc: str, evidence_digest: str) -> GateResult:
        choices = ["covered", "partial", "missing"]
        prompt = (f"判断要件「{element_desc}」的证据覆盖情况。\n"
                  f"现有证据摘要：{evidence_digest[:600]}\n"
                  "covered=证据充分证明；partial=部分有；missing=没有。")
        return self._with_fallback(
            lambda: _via_jev(self.client, prompt, choices),
            lambda reason: _via_llm(
                "auditor", "你是证据覆盖判定员。covered/partial/missing 三选一。",
                prompt, choices, reason))

    # 插槽2 · citation_support 引用支撑判断
    def citation_support(self, quoted_text: str, material_text: str) -> GateResult:
        choices = ["supports", "unsupported", "irrelevant"]
        prompt = (f"判断引用原文是否被材料原文支撑（逐字/语义一致）。\n"
                  f"引用：{quoted_text[:200]}\n材料：{material_text[:400]}")
        return self._with_fallback(
            lambda: _via_jev(self.client, prompt, choices),
            lambda reason: _via_llm(
                "auditor", "判断引用与材料的关系：supports/unsupported/irrelevant。",
                prompt, choices, reason))

    # 插槽3 · severity_score 严重度评分
    def severity_score(self, finding_statement: str, rules_context: str) -> GateResult:
        choices = ["high", "medium", "low"]
        prompt = (f"给案审结论定严重度。\n结论：{finding_statement[:200]}\n"
                  f"规则上下文：{rules_context[:300]}\n"
                  "high=影响批捕起诉的实质问题；medium=程序/数额瑕疵；low=完备性建议。")
        return self._with_fallback(
            lambda: _via_jev(self.client, prompt, choices),
            lambda reason: _via_llm(
                "auditor", "给案审结论定严重度：high/medium/low。",
                prompt, choices, reason))

    # 插槽4 · escalate 升级门
    def escalate(self, low_conf_result: str, context_summary: str) -> GateResult:
        choices = ["escalate", "maintain"]
        prompt = (f"低置信判断是否需要升级旗舰模型复审？\n"
                  f"判断：{low_conf_result[:200]}\n上下文：{context_summary[:300]}\n"
                  "escalate=需要复审；maintain=可维持。")
        return self._with_fallback(
            lambda: _via_jev(self.client, prompt, choices),
            lambda reason: _via_llm(
                "auditor", "判断是否升级复审：escalate/maintain。",
                prompt, choices, reason))


def _via_llm_stub(role: str, system: str, user: str, choices: list[str],
                  reason: str) -> GateResult:   # pragma: no cover
    raise NotImplementedError
