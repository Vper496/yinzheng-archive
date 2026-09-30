"""Task-scoped second opinion for findings that survived structural review.

Each candidate gets a source check and then a conclusion check. Suggested
narrower issues are kept as pending notes, never promoted to confirmed findings.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from ..schemas import Finding
from . import llm

PROMPT_VERSION = "scoped-review-v9"

SOURCE_SYSTEM = (
    "你只负责核对卷内事实，不判断罪名、证据排除或最终结论。"
    "只核对当前candidate包含的事实主张；相邻段落用于核实或反驳这些主张，"
    "不得另外发掘不属于当前候选的其他异常或冲突。"
    "每个 material_id 是一段材料；同一个 source_file 的多个编号属于同一文书。"
    "文书目录覆盖本次输入的全部文书，摘录只覆盖所选段落。"
    "同一个 source_file 的相邻段落也可能记载候选声称缺失的手续，须逐段核对。"
    "不能把摘录没显示的内容说成全卷不存在；明确记载'尚无/未附/未查实'时，"
    "须同时保留卷内已经存在的线索。"
    "明确标注仅供模拟、演示或测试的字段，须标记其用途；不能仅凭占位内容推断真实取证缺陷。"
    "把候选结论拆成可核对的事实主张，逐项给 supported/contradicted/not_shown。"
    "仅使用提供的 material_id；不要自报页码。"
    '只输出 JSON：{"facts":[{"claim":"...","status":"supported|contradicted|not_shown",'
    '"source_ids":["..."]}],"source_limit":"一句话说明摘录边界"}。'
)
REASON_SYSTEM = (
    "你只负责审查这一条候选结论是否能按原有类型和措辞发布。"
    "依据材料核对结果、当前少量原文和规则摘要；不要推定未展示材料全卷不存在。"
    "若一句话混有正确线索和错误推断，原结论判 unsupported 或 uncertain，"
    "在 preserve_point 中保留有据线索。"
    "preserve_point与narrow_issue只能保留原候选内部的有据子主张，"
    "不能从随附文书换成另一项原候选没有提出的问题。"
    "材料只支持某人陈述未收到通知时，不能据此确认机关实际上未送达、未告知或未保障权利；"
    "含这些扩展的原结论应判uncertain，保留当事人陈述并收窄为核查通知记录。"
    "conflict 要区分不能并存的事实与统计分类口径错误；收到款项不等于知道付款人具体遭遇。"
    "procedure 不能从同文书其他段落未重复签名或哈希推定违规。"
    "若候选只是说'本块未见'，而同一文书另一段已记载该手续，原结论不成立；"
    "不能把这个已查明的假缺口继续放进 preserve_point 或 narrow_issue。"
    "明确仅供测试字段抽取的模拟校验值属于演示占位，不是待核的真实哈希缺失；"
    "不得在 preserve_point 或 narrow_issue 中把这种占位继续写成取证疑点。"
    "如果同条候选还包含独立的设备时钟、校时记录等线索，应单独保留那些线索。"
    "gap 要区分完全没有材料与已有初步线索但关键环节仍待核实。"
    "不自行断言定罪、证据排除或补正的确定法律后果。"
    '只输出 JSON：{"verdict":"supported|unsupported|uncertain","reason":"...",'
    '"preserve_point":"有据部分或空串","narrow_issue":"可核对的收窄表述或空串"}。'
)
TRIAGE_SYSTEM = (
    "你只判断上一层收窄建议是否含有值得进入待人工核验列表的具体问题。"
    "仅处理原candidate及上一层preserve_point/narrow_issue中的问题；"
    "禁止另找所附事实表中的其他异常，不能用另一问题替代当前被否定的候选。"
    "当事人明确陈述尚未收到应核对的通知，属于具体待核线索，可保留该陈述并核验通知记录；"
    "不能认定机关实际上未通知或违法。全合成标注只限制外推，不能否定材料内部明示事实。"
    "保留条件：所给材料明确支持两项不能并存的记载、同一对象的编号/数值不一致，"
    "或材料明确记载关键事实尚未查清且与当前要件直接相关。"
    "也保留材料明确记载、会影响证据解释的具体异常事实，且相关核验依据明确未附或未查清的线索；"
    "这类线索不必同时构成两项互相矛盾的记载。只描述异常及待核依据，不推定程序违法。"
    "若差异已有完整解释或更正，不再重复提为待核；不能仅凭缺少某份文件推定存在异常。"
    "演示编号的内部记载仍可互相核对，但不能据此推定真实证据被调包或违法。"
    "只有正常流程、已有手续、泛称'本块未见'、摘录不完整、假设性违法、"
    "需要进一步核对才能知道是否有问题的空泛建议，均不保留。"
    "如果原结论内部同时包含错误部分和另一项独立、具体且有原文支持的异常，只保留后者。"
    "issue 只写需要核查的事实差异或明确待查环节，不写定罪、排除或补正的确定后果。"
    '只输出 JSON：{"keep_pending":true|false,"issue":"具体待核问题或空串",'
    '"source_ids":["所给material_id"],"reason":"简短理由"}。'
)
DEDUP_SYSTEM = (
    "你只负责比较这些已单独核对的候选结论是否针对同一事实核心。"
    "以effective_issue为当前有效表述：已确认项取statement，待核项取triage.issue；"
    "原statement或type不同不能阻止同一有效事实问题合并。"
    "不同金额、时间、资金方向、取证步骤或法律争点不得合并；"
    "同一问题换说法可以合并，即使引用段落不完全相同。"
    '只输出 JSON：{"groups":[{"ids":["...","..."],"reason":"..."}]}。'
    "未分组的结论即保持独立。"
)


@dataclass
class ScopedReviewResult:
    findings: list[Finding]
    pending: list[dict] = field(default_factory=list)
    rejected: list[tuple[Finding, str]] = field(default_factory=list)
    duplicate_groups: list[dict] = field(default_factory=list)
    provider: str = ""
    model: str = ""
    performed: bool = False
    error: str = ""
    prompt_version: str = PROMPT_VERSION
    calls: int = 0


def _bigrams(value: str) -> set[str]:
    normalized = re.sub(r"[\W_]+", "", value.casefold())
    return {normalized[index : index + 2] for index in range(len(normalized) - 1)}


def _issue_anchors(value: str) -> set[str]:
    amounts = re.findall(r"\d+(?:\.\d+)?\s*(?:mg/100ml|万元|元)", value, flags=re.I)
    codes = re.findall(r"(?<![A-Za-z0-9])[A-Z]{1,5}\d{2,}(?![A-Za-z0-9])", value, flags=re.I)
    return {token.replace(" ", "").casefold() for token in amounts + codes}


def _same_pending_problem(left: dict, right: dict) -> bool:
    left_triage = left["triage"]
    right_triage = right["triage"]
    left_sources = set(left_triage["source_ids"])
    right_sources = set(right_triage["source_ids"])
    if len(left_sources & right_sources) < min(2, len(left_sources), len(right_sources)):
        return False
    left_anchors = _issue_anchors(left_triage["issue"])
    right_anchors = _issue_anchors(right_triage["issue"])
    if left_anchors and right_anchors:
        return len(left_anchors & right_anchors) >= 2
    left_pairs = _bigrams(left_triage["issue"])
    right_pairs = _bigrams(right_triage["issue"])
    total = len(left_pairs) + len(right_pairs)
    return bool(total) and 2 * len(left_pairs & right_pairs) / total >= 0.5


def _reviewed_core(item: dict) -> dict:
    if item["reason_check"]["verdict"] != "supported":
        return item["triage"]
    checked = list(
        dict.fromkeys(
            mid
            for fact in item["source_check"]["facts"]
            if fact["status"] == "supported"
            for mid in fact["source_ids"]
        )
    )
    cited = {citation.material_id for citation in item["finding"].citations}
    return {
        "issue": item["finding"].statement,
        "source_ids": [mid for mid in checked if not cited or mid in cited],
    }


def _same_reviewed_problem(left: dict, right: dict) -> bool:
    if all(item["reason_check"]["verdict"] != "supported" for item in (left, right)):
        return _same_pending_problem(left, right)
    if left["finding"].rule_ref != right["finding"].rule_ref:
        return False
    left_core, right_core = _reviewed_core(left), _reviewed_core(right)
    left_ids, right_ids = set(left_core["source_ids"]), set(right_core["source_ids"])
    if (
        not left_ids
        or not right_ids
        or len(left_ids & right_ids) < min(2, len(left_ids), len(right_ids))
    ):
        return False
    left_issue, right_issue = left_core["issue"], right_core["issue"]
    left_anchors, right_anchors = _issue_anchors(left_issue), _issue_anchors(right_issue)
    if left_anchors - right_anchors and right_anchors - left_anchors:
        return False
    from .adjudicator import Adjudicator

    left_numbers = Adjudicator._statement_numeric_anchors(left_issue)
    right_numbers = Adjudicator._statement_numeric_anchors(right_issue)
    if any(
        values and right_numbers[kind] and values != right_numbers[kind]
        for kind, values in left_numbers.items()
    ):
        return False
    left_topics = Adjudicator._statement_topics(left_issue)
    right_topics = Adjudicator._statement_topics(right_issue)
    if left_topics and right_topics and left_topics.isdisjoint(right_topics):
        return False
    left_tags = Adjudicator._statement_issue_tags(left_issue)
    right_tags = Adjudicator._statement_issue_tags(right_issue)
    if left_tags and right_tags and left_tags != right_tags:
        return False
    # An explicit model group with the same two grounded sources need not use
    # similar words; numeric, object and independent-topic guards still apply.
    if left_ids == right_ids and len(left_ids) >= 2:
        return True
    left_pairs, right_pairs = _bigrams(left_issue), _bigrams(right_issue)
    # A gap can repeat the same core inside a longer explanation of missing records.
    smaller = min(len(left_pairs), len(right_pairs))
    return bool(smaller) and len(left_pairs & right_pairs) / smaller >= 0.5


def _inventory(materials: list[dict]) -> list[dict]:
    documents: dict[str, dict] = {}
    for material in materials:
        source = str(material.get("source_file", ""))
        item = documents.setdefault(
            source,
            {
                "source_file": Path(source).name,
                "doc_type": material.get("doc_type", ""),
                "title": material.get("title", ""),
                "paragraph_count": 0,
            },
        )
        item["paragraph_count"] += 1
    return list(documents.values())


def _sources(finding: Finding, materials: list[dict]) -> list[dict]:
    by_id = {material["material_id"]: material for material in materials}
    cited = [citation.material_id for citation in finding.citations]
    query = _bigrams(finding.statement)

    def rank(material: dict) -> int:
        value = " ".join(str(material.get(key, "")) for key in ("title", "doc_type", "text"))
        return len(query & _bigrams(value))

    ranked = sorted(materials, key=rank, reverse=True)
    best_score = rank(ranked[0]) if ranked else 0
    related = [material for material in ranked if rank(material) >= max(1, best_score // 3)]
    seeds = list(dict.fromkeys(cited + [item["material_id"] for item in related]))
    source_files = {by_id[mid].get("source_file", "") for mid in seeds if mid in by_id}
    selected_ids = list(
        dict.fromkeys(
            seeds
            + [
                material["material_id"]
                for material in materials
                if material.get("source_file", "") in source_files
            ]
        )
    )
    return [
        {
            "material_id": mid,
            "source_file": Path(str(by_id[mid].get("source_file", ""))).name,
            "text": str(by_id[mid].get("text", "")),
        }
        for mid in selected_ids
        if mid in by_id
    ]


def _rule_brief(rules: dict, crime_id: str, finding: Finding) -> dict:
    element_id = finding.rule_ref.rsplit("-", 1)[-1]
    element = next(
        (
            item
            for item in rules.get(crime_id, {}).get("elements", [])
            if item.get("element_id") == element_id
        ),
        {},
    )
    return {
        "element_id": element_id,
        "desc": element.get("desc", ""),
        "required_evidence": element.get("required_evidence", []),
    }


def _json_object(content: str) -> dict:
    body = content.strip()
    if body.startswith("```"):
        body = body.split("\n", 1)[-1]
        if body.rstrip().endswith("```"):
            body = body.rstrip()[:-3]
    result = json.loads(body.strip())
    if not isinstance(result, dict):
        raise ValueError("scoped review returned a non-object JSON value")
    return result


def _source_check(content: str, allowed_ids: set[str]) -> dict:
    result = _json_object(content)
    facts = result.get("facts")
    if not isinstance(facts, list) or not isinstance(result.get("source_limit"), str):
        raise ValueError("scoped source check has invalid structure")
    for fact in facts:
        if (
            not isinstance(fact, dict)
            or not isinstance(fact.get("claim"), str)
            or fact.get("status") not in {"supported", "contradicted", "not_shown"}
            or not isinstance(fact.get("source_ids"), list)
            or any(mid not in allowed_ids for mid in fact["source_ids"])
        ):
            raise ValueError("scoped source check contains invalid fact or source")
    return result


def _reason_check(content: str) -> dict:
    result = _json_object(content)
    if result.get("verdict") not in {"supported", "unsupported", "uncertain"} or any(
        not isinstance(result.get(key), str) for key in ("reason", "preserve_point", "narrow_issue")
    ):
        raise ValueError("scoped reason check has invalid structure")
    if result["verdict"] != "supported" and not result["reason"].strip():
        raise ValueError("scoped reason check has no explanation")
    return result


def _triage_check(content: str, allowed_ids: set[str]) -> dict:
    result = _json_object(content)
    if (
        not isinstance(result.get("keep_pending"), bool)
        or not isinstance(result.get("issue"), str)
        or not isinstance(result.get("source_ids"), list)
        or not isinstance(result.get("reason"), str)
        or any(mid not in allowed_ids for mid in result["source_ids"])
        or (result["keep_pending"] and not result["issue"].strip())
    ):
        raise ValueError("scoped triage has invalid structure or sources")
    return result


def _dedup_check(content: str, allowed_ids: set[str]) -> list[dict]:
    groups = _json_object(content).get("groups")
    if not isinstance(groups, list):
        raise ValueError("scoped dedup has invalid structure")
    seen: set[str] = set()
    for group in groups:
        if not isinstance(group, dict) or not isinstance(group.get("ids"), list):
            raise ValueError("scoped dedup has invalid group")
        ids = group["ids"]
        if (
            len(ids) < 2
            or len(ids) != len(set(ids))
            or any(not isinstance(mid, str) or mid not in allowed_ids or mid in seen for mid in ids)
        ):
            raise ValueError("scoped dedup has invalid ids")
        seen.update(ids)
    return groups


def review(
    findings: list[Finding],
    materials: list[dict],
    rules: dict,
    crime_id: str,
    *,
    chat_fn: Callable | None = None,
) -> ScopedReviewResult:
    """Review each finding; a failed call marks all candidates as unverified."""
    if not findings:
        return ScopedReviewResult(findings=[])
    model_chat = chat_fn or llm.chat
    inventory = _inventory(materials)
    results: list[dict] = []
    provider = model = ""
    calls = 0
    try:
        for index, finding in enumerate(findings):
            item_id = f"q{index}"
            sources = _sources(finding, materials)
            candidate = {"id": item_id, "type": finding.type, "statement": finding.statement}
            source_user = json.dumps(
                {
                    "candidate": candidate,
                    "document_inventory": inventory,
                    "selected_excerpts": sources,
                },
                ensure_ascii=False,
            )
            reply = model_chat("auditor", SOURCE_SYSTEM, source_user)
            calls += 1
            if reply.mock:
                raise RuntimeError("scoped review unexpectedly used a Mock response")
            evidence = _source_check(reply.content, {source["material_id"] for source in sources})
            reasoning_user = json.dumps(
                {
                    "candidate": {**candidate, "remediation": finding.remediation},
                    "rule": _rule_brief(rules, crime_id, finding),
                    "source_check": evidence,
                    "key_excerpts": sources,
                },
                ensure_ascii=False,
            )
            reply = model_chat("auditor", REASON_SYSTEM, reasoning_user)
            calls += 1
            if reply.mock:
                raise RuntimeError("scoped review unexpectedly used a Mock response")
            judgment = _reason_check(reply.content)
            provider, model = reply.provider, reply.model
            if judgment["verdict"] == "supported" and (
                not evidence["facts"]
                or any(fact["status"] != "supported" for fact in evidence["facts"])
            ):
                # A conclusion check cannot override an unresolved source claim.
                judgment = {
                    **judgment,
                    "verdict": (
                        "unsupported"
                        if any(fact["status"] == "contradicted" for fact in evidence["facts"])
                        else "uncertain"
                    ),
                    "reason": (
                        "材料核对未支持全部事实主张，原结论不得作为已确认结果。结论层原意见："
                        + judgment["reason"]
                    ),
                }
            triage = None
            if judgment["verdict"] != "supported":
                triage_user = json.dumps(
                    {
                        "candidate": candidate,
                        "source_check": evidence,
                        "reason_check": judgment,
                        "selected_source_ids": [source["material_id"] for source in sources],
                    },
                    ensure_ascii=False,
                )
                reply = model_chat("auditor", TRIAGE_SYSTEM, triage_user)
                calls += 1
                if reply.mock:
                    raise RuntimeError("scoped review unexpectedly used a Mock response")
                triage = _triage_check(reply.content, {source["material_id"] for source in sources})
                provider, model = reply.provider, reply.model
            results.append(
                {
                    "id": item_id,
                    "finding": finding,
                    "sources": sources,
                    "source_check": evidence,
                    "reason_check": judgment,
                    "triage": triage,
                }
            )

        groups: list[dict] = []
        eligible = [
            item
            for item in results
            if item["reason_check"]["verdict"] == "supported"
            or (item["triage"] and item["triage"]["keep_pending"])
        ]
        if len(eligible) > 1:
            dedup_user = json.dumps(
                {
                    "issues": [
                        {
                            "id": item["id"],
                            "type": item["finding"].type,
                            "rule_ref": item["finding"].rule_ref,
                            "statement": item["finding"].statement,
                            "reason_check": item["reason_check"],
                            "triage": item["triage"],
                            "checked_source_ids": _reviewed_core(item)["source_ids"],
                            "effective_issue": _reviewed_core(item)["issue"],
                        }
                        for item in eligible
                    ]
                },
                ensure_ascii=False,
            )
            reply = model_chat("auditor", DEDUP_SYSTEM, dedup_user)
            calls += 1
            if reply.mock:
                raise RuntimeError("scoped review unexpectedly used a Mock response")
            groups = _dedup_check(reply.content, {item["id"] for item in eligible})
            provider, model = reply.provider, reply.model
    except Exception as exc:
        error = f"{type(exc).__name__}: {str(exc)[:160]}"
        return ScopedReviewResult(
            findings=[],
            pending=[
                {
                    "candidate_id": f"q{index}",
                    "original_finding": finding.model_dump(mode="json"),
                    "verdict": "unverified",
                    "reason": f"分层复核未完成：{error}",
                    "preserve_point": "",
                    "narrow_issue": "",
                    "source_ids": [citation.material_id for citation in finding.citations],
                }
                for index, finding in enumerate(findings)
            ],
            error=error,
            calls=calls,
        )

    by_result_id = {item["id"]: item for item in results}
    duplicate_of: dict[str, str] = {}
    for group in groups:
        members = [by_result_id[item_id] for item_id in group["ids"]]
        # Cross-type copies also need a common grounded core; model groups alone
        # cannot erase a separate amount, time, object or source-supported issue.
        if any(not _same_reviewed_problem(members[0], item) for item in members[1:]):
            continue

        def rank(item: dict) -> tuple[bool, int, int]:
            cited = {citation.material_id for citation in item["finding"].citations}
            supported = set(_reviewed_core(item)["source_ids"])
            return (
                item["reason_check"]["verdict"] == "supported",
                len(cited & supported),
                len(supported),
            )

        winner = max(members, key=rank)
        duplicate_of.update(
            {item["id"]: winner["id"] for item in members if item["id"] != winner["id"]}
        )
    kept: list[Finding] = []
    pending: list[dict] = []
    rejected: list[tuple[Finding, str]] = []
    for item in results:
        finding = item["finding"]
        judgment = item["reason_check"]
        item_id = item["id"]
        if item_id in duplicate_of:
            rejected.append((finding, f"duplicate of {duplicate_of[item_id]}"))
            continue
        if judgment["verdict"] == "supported":
            kept.append(finding)
            continue
        rejected.append((finding, judgment["reason"]))
        triage = item["triage"]
        if not triage or not triage["keep_pending"]:
            continue
        pending.append(
            {
                "candidate_id": item_id,
                "original_finding": finding.model_dump(mode="json"),
                "verdict": judgment["verdict"],
                "reason": judgment["reason"],
                "preserve_point": judgment["preserve_point"],
                "narrow_issue": triage["issue"],
                "source_ids": triage["source_ids"],
                "triage_reason": triage["reason"],
            }
        )
    return ScopedReviewResult(
        findings=kept,
        pending=pending,
        rejected=rejected,
        duplicate_groups=groups,
        provider=provider,
        model=model,
        performed=True,
        calls=calls,
    )
