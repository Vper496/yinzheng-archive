"""Independent, source-grounded review of already located findings.

The structural Auditor proves that a citation exists. This step asks whether the
cited text actually supports the proposed conflict or procedural conclusion.
It never asks the model to invent a new finding or a source location.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field

from ..schemas import Finding
from . import llm

PROMPT_VERSION = "semantic-audit-v2"
GENERAL_PROMPT_VERSION = "semantic-audit-v6-general"
# Each finding repeats its document excerpt, so keep the model payload bounded.
MAX_BATCH = 7

_SYSTEM_PREFIX = (
    "你是独立案审复核员。只能根据输入的候选结论、所引卷宗原文和该罪名规则判断，"
    "不能假定未提供的事实已被检查。逐条核对结论中的每个独立理由，不要把一条结论中的"
    "占位标签、事实主张和法律后果捆成一个判断。"
)
_SYNTHETIC_POLICY = (
    "【全合成材料标签】本卷是全合成测试材料。『模拟』『虚构』『测试』『演示』以及"
    "SIM、SHA256-SIM 等字样表示安全演示占位字段；它们本身不能证明真实证据被非法制作、"
    "篡改或污染，也不能单独证明材料内部存在事实冲突、当然不可靠或应予排除。"
    "不得把缺少真实哈希、真实平台价格或真实鉴定数据直接升级为本合成卷中的取证违法、"
    "真实性冲突或排除结论；也不得把虚构金额当作真实涉案金额或定案数额。"
    "如果结论唯一依据是这类占位值/安全标签，并据此声称存在上述缺陷，判 unsupported。"
    "但不要因为材料出现合成标签就一概否定其他事实：有具体、独立且不能并存的事实陈述时，"
    "仍须按其内容和来源判断；占位标签不抹去真实的内部矛盾。"
)
_GENERAL_POLICY = (
    "【材料来源】不得预设本卷是全合成测试材料。『模拟』『虚构』『测试』『演示』"
    "以及 SIM、SHA256-SIM 等字样只有在所引原文明确说明其为安全演示占位时，"
    "才按该限定用途理解；字样本身也可能属于案件事实，须结合来源和上下文审查。"
    "确属安全占位的字段不能单独证明真实证据被非法制作、篡改或污染；"
    "但不能因此忽略其他文书明确记载的取证缺项或相互矛盾的事实。"
    "【问题类型】conflict 必须指出两项不能同时成立的具体事实；收款事实本身不证明"
    "收款人知悉付款人的具体遭遇，身份或后续去向未查清只是待核关联。"
    "统计分类口径也是可核对的主张：若统计把总量归入某项法律要件，而原始记录说明"
    "其中有不属于该类的部分，即使两处总数相等，仍可能存在分类口径问题；"
    "不得把待剔除部分直接算作最终法定数额。"
    "没有具体不相容事实的 conflict，即使提出了值得核对的线索，也判 unsupported。"
    "procedure 必须有已记载的违规事实；已经记载合规手续，或只是本块未显示其他手续，"
    "不能作为已成立的程序问题发布。"
    "同一个 source_file 下的多个 material_id 是同一文书的不同段落，不是多份文书；"
    "签名、封存和哈希写在该文书一段即可，不能要求每个聊天内容段落重复记载。"
    "把这些段落当成不同提取笔录的结论判 unsupported。"
    "【逐个理由】一条结论即使包含正确线索，只要核心冲突或违规判断没有原文支持，"
    "就不能判 supported；应判 unsupported，或者在事实仍可能成立但材料不足时判 uncertain。"
)
_SYSTEM_SUFFIX = (
    "【摘录边界】quoted_text 是局部引文；document_context 只是本次输入中可用材料段落的"
    "拼接摘录，完整性未经确认，并可能被截断，不代表已核查原文书全文或签章页。"
    "未在引文/上下文看到签名、资质、附件或其他要素，不等于原文书不存在该要素。"
    "若结论仅凭局部未显示就断言整份文书缺项、程序违法或应排除，判 unsupported。"
    "若结论明确承认材料不全、只请求人工核验全文且不把缺项当作已证实，判 uncertain。"
    "只有输入明确提供全文或明确记载全文核查结果时，才可据此判断整份文书确实缺项。"
    "supported=引文支持结论中的具体事实、问题类型和所称后果；"
    "unsupported=引文不足以支持结论，或把可并存的时间/不同口径金额当矛盾，"
    "或把合成占位标签当缺陷，或从不完整摘录断言整份文书缺项；"
    "uncertain=疑点可能成立但现有材料不足以确认，应由人工核对。"
    "不要把'引用能在原文找到'等同于'结论成立'。只输出 JSON："
    '{"decisions":[{"id":"q0","verdict":"supported|unsupported|uncertain",'
    '"reason":"简短、具体的依据"}]}。每个输入 id 必须恰好出现一次。'
)
SYSTEM = _SYSTEM_PREFIX + _SYNTHETIC_POLICY + _SYSTEM_SUFFIX
GENERAL_SYSTEM = (
    _SYSTEM_PREFIX
    + _GENERAL_POLICY
    + _SYSTEM_SUFFIX.replace("或把合成占位标签当缺陷", "或把已核实的合成占位标签当缺陷")
)


@dataclass
class SemanticAuditResult:
    findings: list[Finding]
    rejected: list[tuple[Finding, str]] = field(default_factory=list)
    uncertain: list[tuple[Finding, str]] = field(default_factory=list)
    provider: str = ""
    model: str = ""
    performed: bool = False
    error: str = ""
    prompt_version: str = PROMPT_VERSION


def _item(
    index: int,
    finding: Finding,
    materials: dict[str, dict],
    document_context: dict[str, str],
    crime_rules: dict,
    *,
    include_document_identity: bool,
) -> dict:
    element_id = finding.rule_ref.rsplit("-", 1)[-1]
    element = next(
        (e for e in crime_rules.get("elements", []) if e.get("element_id") == element_id), {}
    )
    sources = []
    for citation in finding.citations[:5]:
        source = materials.get(citation.material_id, {})
        source_file = source.get("source_file", "")
        context = document_context.get(source_file, "")
        item = {
            "material_id": citation.material_id,
            "doc_type": source.get("doc_type", ""),
            "title": source.get("title", ""),
            "quoted_text": citation.quoted_text[:900],
            "document_context": context[:2400],
            "document_context_truncated": len(context) > 2400,
            "document_context_scope": "本次可用材料段落摘录；是否为全文/含签章页未核实",
        }
        if include_document_identity:
            item["source_file"] = source_file
            item["same_document_material_ids"] = [
                mid
                for mid, material in materials.items()
                if material.get("source_file") == source_file
            ]
        sources.append(item)
    return {
        "id": f"q{index}",
        "type": finding.type,
        "statement": finding.statement[:700],
        "severity": finding.severity,
        "remediation": finding.remediation[:350],
        "rule_ref": finding.rule_ref,
        "element_desc": element.get("desc", "")[:450],
        "procedure_checks": crime_rules.get("procedure_checks", [])[:6],
        "sources": sources,
    }


def _read_decisions(content: str, expected_ids: set[str]) -> dict[str, tuple[str, str]]:
    response = content.strip()
    if response.startswith("```"):
        response = response.split("\n", 1)[-1]
        if response.rstrip().endswith("```"):
            response = response.rstrip()[:-3]
    data = json.loads(response.strip())
    if not isinstance(data, dict):
        raise ValueError("semantic audit response is not an object")
    raw = data.get("decisions")
    if not isinstance(raw, list):
        raise ValueError("semantic audit response has no decisions list")
    decisions: dict[str, tuple[str, str]] = {}
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("semantic audit decision is not an object")
        item_id = item.get("id")
        verdict = item.get("verdict")
        reason = item.get("reason", "")
        if (
            item_id not in expected_ids
            or item_id in decisions
            or verdict not in {"supported", "unsupported", "uncertain"}
            or not isinstance(reason, str)
            or (verdict != "supported" and not reason.strip())
        ):
            raise ValueError("semantic audit returned an invalid or duplicate decision")
        decisions[item_id] = (verdict, reason.strip()[:300])
    if set(decisions) != expected_ids:
        raise ValueError("semantic audit omitted findings")
    return decisions


def _all_documents_marked_synthetic(materials: list[dict]) -> bool:
    """Only explicit labels in every supplied document support a dossier-wide premise."""
    by_document: dict[str, list[str]] = {}
    for material in materials:
        source_file = str(material.get("source_file", ""))
        if not source_file:
            return False
        by_document.setdefault(source_file, []).append(str(material.get("text", "")))
    return bool(by_document) and all(
        any("全合成测试材料" in text for text in paragraphs) for paragraphs in by_document.values()
    )


def review(
    findings: list[Finding],
    materials: list[dict],
    rules: dict,
    crime_id: str,
    *,
    chat_fn: Callable | None = None,
) -> SemanticAuditResult:
    """Batch semantic review; an unavailable or malformed model leaves inputs intact.

    Only an explicit unsupported verdict removes a finding. An uncertain verdict
    remains visible for human review and is recorded separately in the event log.
    All batches must succeed before any verdict is applied.
    """
    candidates = [
        (index, finding) for index, finding in enumerate(findings) if finding.type != "gap"
    ]
    if not candidates:
        return SemanticAuditResult(findings=list(findings), error="no cited findings to review")

    model_chat = chat_fn or llm.chat
    all_synthetic = _all_documents_marked_synthetic(materials)
    system = SYSTEM if all_synthetic else GENERAL_SYSTEM
    prompt_version = PROMPT_VERSION if all_synthetic else GENERAL_PROMPT_VERSION
    by_id = {m.get("material_id"): m for m in materials}
    by_document: dict[str, list[str]] = {}
    for material in materials:
        source_file = material.get("source_file", "")
        if source_file:
            by_document.setdefault(source_file, []).append(
                f"[{material.get('material_id', '')}] {material.get('text', '')}"
            )
    document_context = {source: "\n".join(rows) for source, rows in by_document.items()}
    crime_rules = rules.get(crime_id, {})
    decisions: dict[str, tuple[str, str]] = {}
    provider = model = ""
    try:
        for start in range(0, len(candidates), MAX_BATCH):
            batch = candidates[start : start + MAX_BATCH]
            items = [
                _item(
                    index,
                    finding,
                    by_id,
                    document_context,
                    crime_rules,
                    include_document_identity=not all_synthetic,
                )
                for index, finding in batch
            ]
            expected_ids = {item["id"] for item in items}
            reply = model_chat(
                "auditor",
                system,
                json.dumps({"crime_id": crime_id, "findings": items}, ensure_ascii=False),
            )
            if reply.mock:
                raise RuntimeError(
                    "auditor model unavailable; mock response was not used for review"
                )
            decisions.update(_read_decisions(reply.content, expected_ids))
            provider, model = reply.provider, reply.model
    except Exception as exc:  # A failed second opinion must be visible but cannot erase findings.
        return SemanticAuditResult(findings=list(findings), error=type(exc).__name__)

    kept: list[Finding] = []
    rejected: list[tuple[Finding, str]] = []
    uncertain: list[tuple[Finding, str]] = []
    for index, finding in enumerate(findings):
        decision = decisions.get(f"q{index}")
        if decision is None:
            kept.append(finding)  # gap findings have no cited excerpt to evaluate here
        elif decision[0] == "unsupported":
            rejected.append((finding, decision[1]))
        else:
            kept.append(finding)
            if decision[0] == "uncertain":
                uncertain.append((finding, decision[1]))
    return SemanticAuditResult(
        findings=kept,
        rejected=rejected,
        uncertain=uncertain,
        provider=provider,
        model=model,
        performed=True,
        prompt_version=prompt_version,
    )
