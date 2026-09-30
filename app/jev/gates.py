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
from .client import JevClient

MIN_CONFIDENCE = 0.6  # 低于此值降级 LLM（与 judge_agreement κ=0.6 线呼应）

# ---- 四插槽实质 criteria（D26 契约 §五：禁止占位描述，必须可据以区分相邻选项）----
# 事故复盘（2026-09-25）：criteria 曾传 f"选项「{c}」" 占位 = 让 Jev 凭先验从严，
# 导致"责任能力材料缺失"被误判 high。以下为标准文案，接线直接引用。

CRITERIA_COVERAGE = {
    "covered": "该要件的法定证据类型齐备且形式合法（含机构资质/签名/盖章等必备形式要件）",
    "partial": "证据存在但①形式合法性未定（缺资质/签名/盖章）或②要件证据类型有缺",
    "missing": "该要件对应的法定证据类型全缺",
    "not_applicable": "本案情形不考察该要件（如电信诈骗案的单位主体要件）",
    "disputed": "学理/实务对要件成立存在争议，不属证据缺口",
}

CRITERIA_SEVERITY = {
    "high": "影响定性或移送：如主体身份不明导致'冒用他人名义'难以认定；"
    "关键要件证据完全缺失且无法通过补充形式材料消解",
    "medium": "影响证明力或需实质补证：如数额勾稽缺口、物证来源链断裂、需重新鉴定或补充侦查",
    "low": "可形式补正的完备性问题：如无异常情形下的责任能力情况说明、"
    "文书要素遗漏（补充即可，不影响认定与移送）",
}

CRITERIA_CITATION = {
    "supports": "引文与材料原文逐字或语义一致，且可定位到原文位置",
    "unsupported": "引文与材料原文存在实质出入（数字/时间/主体不符）",
    "irrelevant": "引文虽出自材料，但不支撑所引结论",
}

CRITERIA_ESCALATE = {
    "escalate": "置信度低于阈值，或判断与案件上下文明显矛盾，需旗舰模型复审",
    "maintain": "置信度达标且与上下文无矛盾，可维持本判断",
}


@dataclass
class GateResult:
    choice: str
    confidence: float
    engine: str  # jev(...) / llm_fallback
    degraded: bool  # True=Jev 失败走了 LLM（→ jev_degraded 事件）
    degrade_reason: str = ""
    raw: dict | None = None


def _via_jev(
    client: JevClient, prompt: str, choices: list[str], criteria: dict[str, str] | None = None
) -> GateResult:
    r = client.judge(prompt, choices, criteria=criteria)
    return GateResult(
        choice=r.choice, confidence=r.confidence, engine=r.engine, degraded=False, raw=r.raw
    )


def _via_llm(
    fallback_role: str, system: str, user: str, choices: list[str], reason: str = ""
) -> GateResult:
    """降级路径：同一插槽改走 LLM（GLM-Flash 起步，契约 §二）。"""
    reply = llm.chat(
        fallback_role,
        system,
        user + f'\n只能选：{choices}，输出 JSON {{"choice":"…","confidence":0-1}}',
        json_mode=True,
        force_mock=False,
    )
    try:
        data = json.loads(reply.content)
        choice = str(data.get("choice", "")).strip()
        if choice not in choices:
            raise ValueError(choice)
        conf = float(data.get("confidence", 0.5))
    except Exception:
        choice, conf = choices[0], 0.0
    return GateResult(
        choice=choice, confidence=conf, engine="llm_fallback", degraded=True, degrade_reason=reason
    )


class JevGates:
    """四插槽门。client 传 None 时自动构造（key 缺失时 judge 会抛 JevError → 降级）。"""

    def __init__(self, client: JevClient | None = None, min_confidence: float = MIN_CONFIDENCE):
        self.client = client or JevClient()
        self.min_confidence = min_confidence

    def _with_fallback(self, jev_fn, fallback_llm) -> GateResult:
        try:
            r = jev_fn()
            if r.confidence < self.min_confidence:
                return fallback_llm(f"置信度{r.confidence:.2f}<{self.min_confidence}")
            return r
        except Exception as e:  # JevError/超时/网络/非法输出——一刀切降级
            return fallback_llm(f"jev不可用:{str(e)[:60]}")

    # 插槽1 · coverage_verdict 要件覆盖判定
    def coverage_verdict(self, element_desc: str, evidence_digest: str) -> GateResult:
        choices = list(CRITERIA_COVERAGE)
        prompt = (
            f"判断要件「{element_desc}」的证据覆盖情况。\n现有证据摘要：{evidence_digest}\n"
            "判定标准：" + json.dumps(CRITERIA_COVERAGE, ensure_ascii=False) + "\n"
            "先判断本案是否触发当前要件的加重或替代路径。未触发就选not_applicable，"
            "该路径的材料没有提供不能改选missing或partial。"
            "只有本案实际要审查的适用要件，才继续判断材料覆盖程度。"
            "材料记载冲突或关键核验尚待补充属于证据未完整覆盖，应判partial；"
            "disputed仅用于明确的学理或实务法律争议，不能用它代替事实待查。"
            "不能只因材料类型已经存在就忽略其中未解释的关键差异而判covered。"
        )
        return self._with_fallback(
            lambda: _via_jev(self.client, prompt, choices, CRITERIA_COVERAGE),
            lambda reason: _via_llm(
                "auditor",
                "你是证据覆盖判定员。证据存在但形式合法性未定（缺资质/签名/"
                "盖章）应判 partial，不得判 covered。",
                prompt,
                choices,
                reason,
            ),
        )

    # 插槽2 · citation_support 引用支撑判断
    def citation_support(self, quoted_text: str, material_text: str) -> GateResult:
        choices = list(CRITERIA_CITATION)
        prompt = (
            f"判断引用原文是否被材料原文支撑（逐字/语义一致）。\n"
            f"引用：{quoted_text[:200]}\n材料：{material_text[:400]}"
        )
        return self._with_fallback(
            lambda: _via_jev(self.client, prompt, choices, CRITERIA_CITATION),
            lambda reason: _via_llm(
                "auditor",
                "判断引用与材料的关系：supports/unsupported/irrelevant。",
                prompt,
                choices,
                reason,
            ),
        )

    # 插槽3 · severity_score 严重度评分（D26：实质 criteria 修复误判根因）
    def severity_score(self, finding_statement: str, rules_context: str) -> GateResult:
        choices = list(CRITERIA_SEVERITY)
        prompt = (
            "给案审结论定严重度。判定顺序：先问'能否通过补充形式材料消解'——"
            "能则最高 medium；再问'是否影响定性或移送'——是则 high。"
            "禁止以'要件级缺口'为由一律判 high。\n"
            f"结论：{finding_statement[:200]}\n规则上下文：{rules_context[:300]}"
        )
        return self._with_fallback(
            lambda: _via_jev(self.client, prompt, choices, CRITERIA_SEVERITY),
            lambda reason: _via_llm(
                "auditor",
                "给案审结论定严重度：high/medium/low。"
                "可形式补正者最高 medium；影响定性或移送才判 high。",
                prompt,
                choices,
                reason,
            ),
        )

    # 插槽4 · escalate 升级门
    def escalate(self, low_conf_result: str, context_summary: str) -> GateResult:
        choices = list(CRITERIA_ESCALATE)
        prompt = (
            f"低置信判断是否需要升级旗舰模型复审？\n"
            f"判断：{low_conf_result[:200]}\n上下文：{context_summary[:300]}\n"
            "escalate=需要复审；maintain=可维持。"
        )
        return self._with_fallback(
            lambda: _via_jev(self.client, prompt, choices, CRITERIA_ESCALATE),
            lambda reason: _via_llm(
                "auditor", "判断是否升级复审：escalate/maintain。", prompt, choices, reason
            ),
        )


def _via_llm_stub(
    role: str, system: str, user: str, choices: list[str], reason: str
) -> GateResult:  # pragma: no cover
    raise NotImplementedError
