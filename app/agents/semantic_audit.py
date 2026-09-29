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

PROMPT_VERSION = "semantic-audit-v1"
MAX_BATCH = 16

SYSTEM = (
    "你是独立案审复核员。只能根据输入的候选结论、所引卷宗原文和该罪名规则判断，"
    "不能假定未提供的页、签名、附件或法条已被检查。逐条判断结论是否由所引原文支持："
    "本卷为全合成测试材料，『模拟』『虚构』『测试』等标签仅为安全演示标识，"
    "不得仅凭这些标签推断案中证据违法、失真或应排除；只针对材料内部的事实链审查。"
    "每条输入附有被引文书可解析的全文段落；若其他段明确载有结论声称缺失的内容，"
    "应判 unsupported。仅因摘录未出现签名、附件或资质，不能断言整份文书缺失。"
    "supported=引文足以支持结论的事实、问题类型和严重后果；"
    "unsupported=引文不足以支持结论，或把可并存的时间/不同口径金额当矛盾，"
    "或从局部摘录断言整份文书缺签名/附件，或无依据断言必须排除；"
    "uncertain=确有疑点但现有引文不足以断定真假，应由人工核对。"
    "不要把'引用能在原文找到'等同于'结论成立'。只输出 JSON："
    '{"decisions":[{"id":"q0","verdict":"supported|unsupported|uncertain",'
    '"reason":"简短、具体的依据"}]}。每个输入 id 必须恰好出现一次。'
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


def _item(
    index: int,
    finding: Finding,
    materials: dict[str, dict],
    document_context: dict[str, str],
    crime_rules: dict,
) -> dict:
    element_id = finding.rule_ref.rsplit("-", 1)[-1]
    element = next(
        (e for e in crime_rules.get("elements", []) if e.get("element_id") == element_id), {}
    )
    sources = []
    for citation in finding.citations[:5]:
        source = materials.get(citation.material_id, {})
        sources.append(
            {
                "material_id": citation.material_id,
                "doc_type": source.get("doc_type", ""),
                "title": source.get("title", ""),
                "quoted_text": citation.quoted_text[:900],
                "document_context": document_context.get(source.get("source_file", ""), "")[:2400],
            }
        )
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
                _item(index, finding, by_id, document_context, crime_rules)
                for index, finding in batch
            ]
            expected_ids = {item["id"] for item in items}
            reply = model_chat(
                "auditor",
                SYSTEM,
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
    )
