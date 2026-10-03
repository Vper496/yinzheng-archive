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
import math
from dataclasses import dataclass

from ..agents import llm
from ..review_context import checked_coverage_choice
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
    review_required: bool = False
    review_reason: str = ""
    provider: str = ""
    model: str = ""
    http_attempts: int | None = None


def _scope_status(value: object) -> str | None:
    """Read conservative branch facts; listed not-applicable branches are not exhaustive proof."""
    if isinstance(value, str):
        if value == "applicable":
            return "applicable"
        return "uncertain"
    if not isinstance(value, dict):
        return None
    declared = value.get("status")
    if declared not in {"applicable", "not_applicable", "uncertain"}:
        return "uncertain"
    branches = value.get("branches")
    if not isinstance(branches, list) or not branches:
        return "applicable" if declared == "applicable" else "uncertain"
    statuses = []
    invalid_status = False
    for branch in branches:
        if not isinstance(branch, dict) or branch.get("status") not in {
            "applicable",
            "not_applicable",
            "uncertain",
        }:
            invalid_status = True
            continue
        statuses.append(branch["status"])
    if any(status == "applicable" for status in statuses):
        return "applicable"
    if invalid_status:
        return "uncertain"
    if any(status == "uncertain" for status in statuses):
        return "uncertain"
    if len(statuses) == len(branches) and all(status == "not_applicable" for status in statuses):
        if value.get("branches_complete") is not True:
            return "uncertain"
        reported_status = value.get("reported_status", declared)
        if reported_status not in {"not_applicable", "uncertain"}:
            return "uncertain"
        # Even a complete-looking list is only a report. New summaries mark this
        # explicitly; old reviewer summaries may declare either not_applicable
        # or uncertain without the marker, so accept only the former as legacy.
        if value.get("exhaustiveness_unverified") is True:
            return None
        if declared == "not_applicable":
            return None
    return "uncertain"


def _coverage_scope(evidence_digest: str) -> tuple[str | None, str]:
    try:
        payload = json.loads(evidence_digest)
    except (TypeError, ValueError):
        return None, ""
    if not isinstance(payload, dict):
        return None, ""
    summaries = []
    status = _scope_status(payload.get("applicability"))
    if status is not None:
        summaries.append(status)
    review = payload.get("coverage_review")
    if isinstance(review, dict):
        advice = review.get("applicability_advice")
        review_status = _scope_status(advice)
        if review_status is not None:
            summaries.append(review_status)
    if not summaries:
        return None, ""
    if len(set(summaries)) > 1:
        return "uncertain", "builder and independent applicability summaries disagree"
    return summaries[0], ""


def _via_jev(
    client: JevClient, prompt: str, choices: list[str], criteria: dict[str, str] | None = None
) -> GateResult:
    r = client.judge(prompt, choices, criteria=criteria)
    return GateResult(
        choice=r.choice,
        confidence=r.confidence,
        engine=r.engine,
        degraded=False,
        raw=r.raw,
        provider=r.provider,
        model=r.model,
        http_attempts=r.request_attempts,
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
    if getattr(reply, "mock", True) is not False:
        raise GateUnavailableError("LLM fallback returned Mock output")
    try:
        data = json.loads(reply.content)
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise GateUnavailableError("LLM fallback returned invalid JSON") from exc
    if not isinstance(data, dict):
        raise GateUnavailableError("LLM fallback answer must be an object")
    choice = data.get("choice")
    if not isinstance(choice, str) or choice not in choices:
        raise GateUnavailableError("LLM fallback returned an invalid choice")
    raw_confidence = data.get("confidence")
    if isinstance(raw_confidence, bool) or not isinstance(raw_confidence, (int, float)):
        raise GateUnavailableError("LLM fallback confidence must be numeric")
    conf = float(raw_confidence)
    if not math.isfinite(conf) or not 0 <= conf <= 1:
        raise GateUnavailableError("LLM fallback confidence is outside 0..1")
    provider = getattr(reply, "provider", "")
    model = getattr(reply, "model", "")
    stream_attempts = getattr(reply, "stream_attempts", None)
    http_attempts = (
        len(stream_attempts)
        if isinstance(stream_attempts, list) and stream_attempts
        else 0
        if getattr(reply, "mock", False)
        else None
    )
    return GateResult(
        choice=choice,
        confidence=conf,
        engine=f"llm_fallback({provider}/{model})",
        degraded=True,
        degrade_reason=reason,
        provider=provider,
        model=model,
        http_attempts=http_attempts,
    )


class GateUnavailableError(RuntimeError):
    """Neither Jev nor a validated real LLM fallback produced a safe choice."""


class JevGates:
    """四插槽门。client 传 None 时自动构造（key 缺失时 judge 会抛 JevError → 降级）。"""

    def __init__(self, client: JevClient | None = None, min_confidence: float = MIN_CONFIDENCE):
        self.client = client or JevClient()
        self.min_confidence = min_confidence

    def _with_fallback(self, jev_fn, fallback_llm) -> GateResult:
        try:
            r = jev_fn()
        except Exception as e:  # JevError/超时/网络/非法输出——一刀切降级
            reason = f"jev不可用:{type(e).__name__}"
        else:
            if r.confidence >= self.min_confidence:
                return r
            reason = f"置信度{r.confidence:.2f}<{self.min_confidence}"

        result = fallback_llm(reason)
        if result.confidence < self.min_confidence:
            raise GateUnavailableError("LLM fallback confidence below gate threshold")
        return result

    # 插槽1 · coverage_verdict 要件覆盖判定
    def coverage_verdict(self, element_desc: str, evidence_digest: str) -> GateResult:
        choices = list(CRITERIA_COVERAGE)
        prompt = (
            "context_scope=jev_routed_packet时，all_materials/all_facts指本次相关材料包内的全部内容，"
            "不是全卷。result_catalog及all_final_findings/all_pending是完整最终结果目录，"
            "不受相关材料筛选影响。未见不能证明全卷不存在，分拣结果不能证明候选正确；按当前证据边界判定，"
            "反证、更正、解释及不确定关联必须一同考虑。\n"
            f"判断完整要件「{element_desc}」的证据覆盖情况。\n"
            f"现有证据摘要与结构化整体适用范围：{evidence_digest}\n"
            "判定标准：" + json.dumps(CRITERIA_COVERAGE, ensure_ascii=False) + "\n"
            "逐字引文只用于核验材料来源和定位，不是证据内容必须逐字复述法条或规则术语的条件；"
            "按材料记载的法律事实语义和证明功能判断，不以规则关键词、文书标题或词面命中作为覆盖门槛。"
            "规则中的required_evidence类型说明证明功能或证据类别，通常不限定唯一文书名称。"
            "只有材料原文明确记载了必要事实，并且所引内容实际支持该事实及所需证据功能，"
            "或有可靠且内容等价的材料明确支持，才可据此判covered；泛称材料齐全、存在某类文书或有一条相关记录，"
            "不等于核心事实、证据功能或必备形式已满足。若材料本身记载的身份、年龄、行为、结果等信息足以证明同一必要事实，"
            "即使没有出现规则所用名词，也可以计为支持；不得因此要求某个特定证件或文书，也不得编造未提供的材料、事实或等价关系。"
            "先区分本案实际适用路径的核心必要事实、规则明确必备的形式条件，以及有触发条件的可选、从宽或替代路径。"
            "可选、从宽或替代路径仅出现在通用规则中，不等于本案必须补该路径材料；须有本案材料可追溯的触发事实、"
            "材料中可定位的具体主张，或基于本案材料且理由具体的审查意见证明本案实际采用该路径，才按其条件审查。"
            "当前element_candidates、all_final_findings、all_pending及既有说明均是待核意见，不是已证事实或规则解释；"
            "须核对其材料根据、事实与法律理由。不得仅因候选或旧说明写着‘需补该条件/材料缺失’，"
            "就推定路径已触发、已被主张/采用，或该条件为本案必需。"
            "未触发/未主张/未采用的路径不构成本案缺口；"
            "但这不能排除或免除本案实际适用要件的基础必要事实和证据。"
            "对本案实际适用路径，必要事实确实未知、相互矛盾或没有可靠且内容等价的材料支持时判partial；"
            "法律明确要求的资质、签名、盖章、提取/保管手续等实际必备形式缺失或未核实时也判partial。"
            "反之，不得仅因某种常见文书名未出现、未逐字引用规则词，或未触发可选路径而降为partial/missing。"
            "若摘要提供element_rule、all_materials、all_facts、element_candidates，必须逐项通读并作为本次判断的规则与事实上下文；"
            "若提供all_final_findings和all_pending，也须逐项核对。element_candidates是当前已知候选，"
            "不能把尚未生成的最终结论臆造出来。"
            "适用范围摘要里的branches_complete是模型自报，不是机器证明；"
            "exhaustiveness_unverified=true表示已列出的分支均被报告为未触发，但机器不能证明分支列表穷尽。"
            "该marker以及与它配套的status=uncertain只表示穷尽性未获机器证明，不表示案件事实存在实际适用性未知；"
            "不得仅凭该marker或该status自动判partial，也不得仅凭已列分支全为not_applicable就判整体not_applicable。"
            "独立阅读完整element_rule（含desc、law_basis、required_evidence、checks），"
            "结合全部材料、事实和当前候选，识别并判断整个要件的每条实际规则路径。"
            "某一个自然人/单位、行为方式或加重分支不适用，不能推出整个要件not_applicable；"
            "只要任一实际分支适用，就不能排除整个要件；若事实不足以判断某条实际路径是否发生，"
            "该事实不确定仍应判partial。仅当完整规则的所有路径都能结合材料明确确认未触发时，才可判not_applicable。"
            "真正适用的要件继续判断证据覆盖，"
            "并保留真正未触发的加重路径，不要求补交该路径材料。"
            "存在适用性与覆盖判断冲突时选partial以待独立核查。"
            "只有本案实际要审查的适用要件，才继续判断材料覆盖程度。"
            "材料记载冲突或关键核验尚待补充属于证据未完整覆盖，应判partial；"
            "disputed仅用于明确的学理或实务法律争议，不能用它代替事实待查。"
            "不能只因材料类型已经存在就忽略其中未解释的关键差异而判covered。"
            "coverage_requirements列出已复核的事实、必备形式及名称核对。"
            "document_label未知只表示具体名称未单列，不构成必要事实或必备形式障碍；"
            "reassess也可能仅用于修正文句，不能直接当成partial。必须逐项核对规则、原文和必要性理由，"
            "仅对实际适用的fact/mandatory_form未知、缺失或冲突作覆盖降级。"
        )
        result = self._with_fallback(
            lambda: _via_jev(self.client, prompt, choices, CRITERIA_COVERAGE),
            lambda reason: _via_llm(
                "auditor",
                "你是证据覆盖判定员。按法律事实语义和证明功能判断，不要求材料标题或原文逐字出现规则术语；"
                "有可靠、内容等价的材料可支持必要事实，但不能编造材料或等价关系。仅对本案实际适用路径，"
                "真实的必要事实缺失/未明或法律明确要求的必备形式（资质/签名/盖章等）缺失/未核实才判partial。"
                "可选、从宽或替代路径须有本案材料可追溯的触发事实、可定位的具体主张，或基于材料且理由具体的采用意见；"
                "当前候选、既有结论和pending均是待核意见，需核对材料根据和理由；仅写‘需补该条件/材料缺失’"
                "不能自证路径已触发、已被主张/采用或该条件必需；"
                "规则列出本身不使路径成为必补项；"
                "这也不免除实际适用要件的基础必需事实和证据。",
                prompt,
                choices,
                reason,
            ),
        )
        scope, scope_reason = _coverage_scope(evidence_digest)
        conflict = (
            bool(scope_reason)
            or (scope in {"applicable", "uncertain"} and result.choice == "not_applicable")
            or (scope == "not_applicable" and result.choice != "not_applicable")
        )
        if not conflict:
            try:
                payload = json.loads(evidence_digest)
            except (TypeError, ValueError):
                payload = {}
            choice, basis_reason = checked_coverage_choice(
                result.choice, payload if isinstance(payload, dict) else {}
            )
            if not basis_reason:
                return result
            return GateResult(
                choice=choice,
                confidence=result.confidence,
                engine=result.engine,
                degraded=result.degraded,
                degrade_reason=result.degrade_reason,
                raw=result.raw,
                review_required=True,
                review_reason=basis_reason,
            )
        reason = (
            f"coverage applicability conflict: whole_element={scope}, gate={result.choice}; "
            "downgraded to partial for independent review"
        )
        if scope_reason:
            reason = f"{reason}; {scope_reason}"
        return GateResult(
            choice="partial",
            confidence=result.confidence,
            engine=result.engine,
            degraded=result.degraded,
            degrade_reason=result.degrade_reason,
            raw=result.raw,
            review_required=True,
            review_reason=reason,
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
