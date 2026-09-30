"""Separate source extraction, specialist reasoning and dossier assembly."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

from ..schemas import Citation, Finding
from . import builder, llm

PROMPT_VERSION = "functional-builder-v6"
T = TypeVar("T")
FACT_SYSTEM = (
    "[functional:extract] 你只整理这一整份文书中的原子事实，不提出问题或法律结论。"
    "每个material_id是一段，同一文书各段须一起读取。保留人物、对象、编号、数值、时间、"
    "明确缺少或未查清的事项，以及更正、说明、正常手续和模拟字段的用途。"
    "言词材料只说某人陈述了什么，不把其陈述当成已证明事实。"
    "每条事实尽量只谈一个对象的一项属性，引用逐字原文；不能创造编号或页码。"
    "kind可用event/number/identifier/procedure/unresolved/context。"
    '只输出JSON：{"read_material_ids":["所有读过的段落编号"],"facts":['
    '{"subject":"对象","aspect":"属性","claim":"忠于原文的事实",'
    '"kind":"context","citations":[{"material_id":"...","quoted_text":"逐字片段"}]}]}。'
)
COMMON_SYSTEM = (
    "你是案审候选问题发现员，只完成本次指定的任务。事实卡均附已核对的原文，"
    "卡中的概括仍需服从引文。材料目录只说明范围，不证明某个手续或事实不存在。"
    "不从安全演示编号、化名、模拟哈希推断真实取证缺陷；演示材料内部记载可互相核对。"
    "只提出具体、有材料依据且与当前要件相关的候选。正常流程、已解释的差异、"
    "未触发的替代犯罪路径不得报缺；没有凶器线索不能要求凶器扣押。"
    "禁止直接推出有罪、无罪、调包、造假、排除证据或补正的确定法律后果。"
    "用fact_ids指向所给事实，不自造引文、材料位置或检索日志。"
    "事实编号只放fact_ids数组，statement、remediation和analysis.note使用自然语言，不夹带fNN编号。"
    "type只能gap/conflict/procedure；rule_ref严格使用本次给出的编号。"
    "rule_ref是内部R-罪名-要件编号，不是法条名称、条号或legal_basis；"
    "只能逐字选用输入rules中的rule_ref（单要件任务使用输入rule_ref）。"
    "gap表述以'在已检索范围内未发现'开头，只能描述本次输入范围，"
    "已有初步线索但待查的情况必须保留已有线索，不能说全卷全无。"
    '输出JSON：{"findings":[{"type":"conflict","statement":"具体候选",'
    '"severity":"medium","rule_ref":"所给编号","fact_ids":["..."],'
    '"remediation":"需核查事项"}]}。没有具体问题则findings为空。'
)
CONFLICT_SYSTEM = (
    (
        "[functional:conflicts] 你只比对跨文书事实，包括同一对象的编号、数值、部位、等级、"
        "时间及统计口径。先核对是否同一对象、同一时点或同一版本，"
        "不同时间或可并存事实不必矛盾。问题应引用差异两侧的fact_ids。"
    )
    + COMMON_SYSTEM
    + (
        "本任务type只允许conflict，不报缺口或程序。每项独立差异单独一个候选，"
        "不能把不同属性的两项差异塞进一句结论；rule_ref选择与该差异最直接相关的要件，"
        "不能因其可能间接影响多个要件就复制多份候选。"
    )
)
PROCEDURE_SYSTEM = (
    (
        "[functional:procedure] 你只根据程序事实卡和程序核对规则找具体程序待查事项。"
        "相邻段落记录的签名、资质、交接、告知与时机均有效，不能要求每段重复。"
        "条件性核对项先判断本案是否触发；规则法条未核实或后果附条件时不得作确定推断。"
    )
    + COMMON_SYSTEM
    + (
        "本任务type只允许procedure。跨文书编号、部位、数值或等级差异由独立任务负责，"
        "本任务不得重复产出这些冲突。只是法律评价尚待综合审查而取证已齐备时，不构成程序缺陷。"
    )
)
ELEMENT_SYSTEM = (
    (
        "[functional:element] 你只分析当前一个要件与全卷事实的关系。"
        "逐类说明哪些证据已有、哪些关键环节明确待查，识别本案实际适用的路径；"
        "本案没有加重结果或特定程序线索时，不能把其材料列为必缺。"
        "不要给covered/partial/missing分类，该分类由独立判断门完成。"
        '除findings外增加analysis对象：{"fact_ids":["与要件相关的事实"],'
        '"note":"逐类说明已有证据、待查环节以及不适用路径及理由"}。'
    )
    + COMMON_SYSTEM
    + (
        "本任务findings只允许gap：仅报告当前要件实际适用路径的必要证据或明确待查环节。"
        "analysis.note开头先说明本案是否触发当前要件的路径，再解释证据；"
        "未触发时明确写本案不适用该路径，不能称实际适用路径缺失认定基础或应补材料。"
        "跨文书差异和程序手续由其他专项任务负责，不在此重复产出，必要时在analysis.note说明影响。"
        "输入specialist_findings列出专项已发现的问题；这些问题所缺的解释、更正、复核或告知记录"
        "也属于原专项问题，不得换成gap重复报告。只在analysis.note说明其对本要件的影响。"
        "已经明确的成年人年龄不会因其他要件的等级差异变成不确定年龄；"
        "未触发加重结果时在analysis.note解释不适用，findings为空，不能先报缺再说不适用。"
    )
)
MERGE_SYSTEM = (
    "[functional:assemble] 你只汇总已有候选，识别同一事实问题的重复项。"
    "不生成新结论、不改变候选内容，不合并不同数值、部位、时间或独立争点。"
    '只输出JSON：{"duplicate_groups":[["c0","c1"]],"note":"汇总依据"}。'
)
RULE_SYSTEM = (
    "[functional:rule_assignment] 你只核对已有候选应归属哪个要件，不增删问题或改写内容。"
    "结合要件描述、适用性分析与候选的事实核心，选最直接相关的内部rule_ref。"
    "allowed_rules只包含本案实际适用或仍需核查的要件；未触发的加重或替代路径不得选用。"
    "普通构成的疑点不能仅因涉及结果或等级，就挂到未触发的加重路径。"
    "每个候选编号恰好出现一次，不创造规则或编号。"
    '只输出JSON：{"assignments":[{"id":"c0","rule_ref":"所给编号"}]}。'
)


def _object(reply: llm.LLMReply) -> dict:
    if reply.mock:
        raise RuntimeError("Functional Builder requires a real model response")
    data = builder._loads_model_json(reply.content)
    if not isinstance(data, dict):
        raise ValueError("Functional Builder output must be an object")
    return data


def _facts(data: dict, document: list[dict], offset: int) -> list[dict]:
    by_id = {material["material_id"]: material for material in document}
    read_ids = data.get("read_material_ids")
    if (
        not isinstance(read_ids, list)
        or any(not isinstance(mid, str) for mid in read_ids)
        or set(read_ids) != set(by_id)
    ):
        raise ValueError("Fact extraction did not account for every document paragraph")
    raw = data.get("facts")
    if not isinstance(raw, list):
        raise ValueError("Fact extraction requires a facts array")
    facts = []
    for item in raw:
        if not isinstance(item, dict) or any(
            not isinstance(item.get(key), str) or not item[key].strip()
            for key in ("subject", "aspect", "claim", "kind")
        ):
            raise ValueError("Invalid atomic fact")
        citations = item.get("citations")
        if not isinstance(citations, list) or not citations:
            raise ValueError("Atomic fact requires original citations")
        for citation in citations:
            if not isinstance(citation, dict):
                raise ValueError("Atomic fact citation must be an object")
            mid = citation.get("material_id")
            quote = citation.get("quoted_text")
            if (
                not isinstance(mid, str)
                or mid not in by_id
                or not isinstance(quote, str)
                or not quote.strip()
            ):
                raise ValueError("Atomic fact references an unknown source")
            if quote not in by_id[mid]["text"]:
                raise ValueError("Atomic fact quote is not verbatim in its source")
        facts.append(
            {
                "fact_id": f"f{offset + len(facts)}",
                **{key: item[key] for key in ("subject", "aspect", "claim", "kind")},
                "citations": [
                    {"material_id": c["material_id"], "quoted_text": c["quoted_text"]}
                    for c in citations
                ],
            }
        )
    return facts


def _fact_ids(value: object, facts: dict[str, dict]) -> list[str]:
    if not isinstance(value, list) or any(
        not isinstance(item, str) or item not in facts for item in value
    ):
        raise ValueError("Specialist references unknown facts")
    return list(dict.fromkeys(value))


def _candidates(
    data: dict, facts: dict[str, dict], refs: set[str], logs: dict, allowed_types: set[str]
) -> list[dict]:
    raw = data.get("findings")
    if not isinstance(raw, list):
        raise ValueError("Specialist requires a findings array")
    result = []
    for candidate in raw:
        if not isinstance(candidate, dict):
            raise ValueError("Specialist candidate must be an object")
        if not isinstance(candidate.get("type"), str) or candidate["type"] not in allowed_types:
            raise ValueError("Specialist exceeded its assigned finding type")
        if not isinstance(candidate.get("rule_ref"), str) or candidate["rule_ref"] not in refs:
            raise ValueError("Specialist rule_ref must be one of: " + ", ".join(sorted(refs)))
        if not isinstance(candidate.get("statement"), str) or not candidate["statement"].strip():
            raise ValueError("Specialist requires a nonempty statement")
        ids = _fact_ids(candidate.get("fact_ids"), facts)
        if candidate.get("type") != "gap" and not ids:
            raise ValueError("Cited specialist finding requires source facts")
        citations = list(
            {
                (c["material_id"], c["quoted_text"]): c
                for fid in ids
                for c in facts[fid]["citations"]
            }.values()
        )
        finding = Finding(
            type=candidate["type"],
            statement=candidate["statement"],
            severity=candidate.get("severity", "medium"),
            rule_ref=candidate["rule_ref"],
            citations=[Citation(**citation) for citation in citations],
            search_log_ids=logs.get(candidate["rule_ref"], []),
            remediation=candidate.get("remediation", ""),
        )
        result.append({"finding": finding, "fact_ids": ids})
    return result


def _analysis(data: dict, facts: dict[str, dict]) -> tuple[list[str], str]:
    analysis = data.get("analysis")
    if not isinstance(analysis, dict):
        raise ValueError("Element requires an analysis object")
    linked = _fact_ids(analysis.get("fact_ids"), facts)
    note = analysis.get("note")
    if not isinstance(note, str) or not note.strip():
        raise ValueError("Element analysis requires an evidence explanation")
    return linked, note


def _assign_rules(data: dict, candidates: list[dict], refs: set[str], logs: dict) -> list[dict]:
    assignments = data.get("assignments")
    if not isinstance(assignments, list):
        raise ValueError("Rule assignment requires an assignments array")
    by_id = {f"c{index}": item for index, item in enumerate(candidates)}
    assigned = {}
    for item in assignments:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("id"), str)
            or item["id"] not in by_id
            or item["id"] in assigned
            or not isinstance(item.get("rule_ref"), str)
            or item["rule_ref"] not in refs
        ):
            raise ValueError("Rule assignment must use each candidate once and an allowed rule")
        assigned[item["id"]] = item["rule_ref"]
    if set(assigned) != set(by_id):
        raise ValueError("Rule assignment omitted candidates")
    return [
        {
            **item,
            "finding": item["finding"].model_copy(
                update={"rule_ref": assigned[mid], "search_log_ids": logs[assigned[mid]]}
            ),
        }
        for mid, item in by_id.items()
    ]


def _assemble(data: dict, candidates: list[dict]) -> list[Finding]:
    groups = data.get("duplicate_groups")
    if not isinstance(groups, list):
        raise ValueError("Assembly requires duplicate groups")
    by_id = {f"c{index}": candidate for index, candidate in enumerate(candidates)}
    representatives = {mid: mid for mid in by_id}

    def representative(mid: str) -> str:
        while representatives[mid] != mid:
            mid = representatives[mid]
        return mid

    for group in groups:
        if (
            not isinstance(group, list)
            or any(not isinstance(mid, str) for mid in group)
            or len(group) < 2
            or len(group) != len(set(group))
        ):
            raise ValueError("Invalid assembly duplicate group")
        if any(mid not in by_id for mid in group):
            raise ValueError("Assembly references an unknown candidate")
        first = by_id[group[0]]
        # A model's duplicate proposal cannot suppress an independent source fact.
        if all(
            item["finding"].type == first["finding"].type
            and item["finding"].rule_ref == first["finding"].rule_ref
            and set(item["fact_ids"]) == set(first["fact_ids"])
            for item in (by_id[mid] for mid in group)
        ):
            roots = {representative(mid) for mid in group}
            winner = min(roots, key=lambda mid: int(mid[1:]))
            for mid in roots:
                representatives[mid] = winner
    return [item["finding"] for mid, item in by_id.items() if representative(mid) == mid]


def build(
    materials: list[dict],
    rules: dict,
    crime_id: str,
    run_id: str,
    search_log_ids: list[str],
    *,
    chat_fn: Callable | None = None,
    gates: object | None = None,
) -> tuple[list[Finding], list[dict], list[dict], dict]:
    """A failed stage propagates; never fall back to an unverified old Builder."""
    from ..jev import JevGates

    model_chat = chat_fn or llm.chat
    coverage_gate = gates or JevGates()
    crime = rules[crime_id]
    elements = crime.get("elements", [])
    refs = {f"R-{crime_id}-{element['element_id']}" for element in elements}
    logs = {
        f"R-{crime_id}-{element['element_id']}": [log_id]
        for element, log_id in zip(elements, search_log_ids, strict=True)
    }
    events: list[dict] = []
    phases: list[str] = []
    provider = model = ""

    def call(phase: str, system: str, payload: dict, validate: Callable[[dict], T]) -> T:
        nonlocal provider, model
        request = payload
        for attempt in range(2):
            reply = model_chat("builder", system, json.dumps(request, ensure_ascii=False))
            provider, model = reply.provider, reply.model
            phases.append(phase)
            try:
                value = validate(_object(reply))
            except ValueError as exc:
                events.append(
                    {
                        "stage": "builder",
                        "event_type": "builder_progress",
                        "payload": {
                            "mode": "functional",
                            "task": phase,
                            "calls": len(phases),
                            "output_valid": False,
                            "validation_error": str(exc),
                        },
                        "message": f"GLM 输出校验未通过：{phase}",
                    }
                )
                if attempt:
                    raise
                # Ask the responsible task to repair; code never remaps rules or citations.
                request = {
                    **payload,
                    "output_validation_error": str(exc),
                    "previous_invalid_output": reply.content,
                    "correction_instruction": (
                        "上一份输出未通过校验。按原任务和原输入重新生成完整JSON，"
                        "修正错误字段；不得创造规则编号、事实编号或引文。"
                    ),
                }
                continue
            events.append(
                {
                    "stage": "builder",
                    "event_type": "builder_progress",
                    "payload": {
                        "mode": "functional",
                        "task": phase,
                        "calls": len(phases),
                        "output_valid": True,
                    },
                    "message": f"GLM 功能任务完成：{phase}",
                }
            )
            return value
        raise AssertionError("Unreachable validation retry state")

    documents: dict[str, list[dict]] = {}
    for material in materials:
        documents.setdefault(material.get("source_file") or material["material_id"], []).append(
            material
        )
    inventory = [
        {
            "source_file": Path(source).name,
            "title": doc[0].get("title", ""),
            "doc_type": doc[0].get("doc_type", ""),
            "material_ids": [m["material_id"] for m in doc],
        }
        for source, doc in documents.items()
    ]
    facts: list[dict] = []
    for source, document in documents.items():
        extracted = call(
            "extract",
            FACT_SYSTEM,
            {
                "document": Path(source).name,
                "paragraphs": [
                    {"material_id": m["material_id"], "text": m["text"]} for m in document
                ],
            },
            lambda data, document=document: _facts(data, document, len(facts)),
        )
        facts.extend(extracted)
    by_fact = {fact["fact_id"]: fact for fact in facts}
    rule_brief = [
        {"rule_ref": f"R-{crime_id}-{e['element_id']}", "desc": e.get("desc", "")} for e in elements
    ]
    candidates = call(
        "conflicts",
        CONFLICT_SYSTEM,
        {
            "crime_id": crime_id,
            "rules": rule_brief,
            "facts": facts,
        },
        lambda data: _candidates(data, by_fact, refs, logs, {"conflict"}),
    )
    procedure_facts = [
        fact
        for fact in facts
        if fact["kind"] in {"procedure", "unresolved", "identifier", "context"}
    ]
    procedure_by_id = {fact["fact_id"]: fact for fact in procedure_facts}
    candidates.extend(
        call(
            "procedure",
            PROCEDURE_SYSTEM,
            {
                "crime_id": crime_id,
                "rules": rule_brief,
                "procedure_checks": crime.get("procedure_checks", []),
                "document_inventory": inventory,
                "facts": procedure_facts,
            },
            lambda data: _candidates(data, procedure_by_id, refs, logs, {"procedure"}),
        )
    )
    specialist_findings = [
        {
            "type": item["finding"].type,
            "statement": item["finding"].statement,
            "rule_ref": item["finding"].rule_ref,
            "fact_ids": item["fact_ids"],
        }
        for item in candidates
    ]
    coverage = []
    for element in elements:
        ref = f"R-{crime_id}-{element['element_id']}"
        element_candidates, (linked, note) = call(
            "element:" + element["element_id"],
            ELEMENT_SYSTEM,
            {
                "crime_id": crime_id,
                "rule_ref": ref,
                "element": element,
                "document_inventory": inventory,
                "facts": facts,
                "specialist_findings": specialist_findings,
            },
            lambda data, ref=ref: (
                _candidates(data, by_fact, {ref}, logs, {"gap"}),
                _analysis(data, by_fact),
            ),
        )
        gate = coverage_gate.coverage_verdict(element.get("desc", ""), note)
        if gate.choice not in builder._COVERAGE_VERDICTS:
            raise ValueError("Coverage gate returned an invalid verdict")
        if gate.choice != "not_applicable":
            candidates.extend(element_candidates)
        coverage.append(
            {
                "element_id": element["element_id"],
                "verdict": gate.choice,
                "linked_material_ids": list(
                    dict.fromkeys(
                        citation["material_id"]
                        for fid in linked
                        for citation in by_fact[fid]["citations"]
                    )
                ),
                "search_log_ids": logs[ref],
                "note": note,
            }
        )
        events.append(
            {
                "stage": "builder",
                "event_type": "jev_degraded" if gate.degraded else "builder_progress",
                "payload": {
                    "task": "coverage",
                    "element_id": element["element_id"],
                    "engine": gate.engine,
                    "degraded": gate.degraded,
                    "reason": gate.degrade_reason,
                },
                "message": f"要件覆盖判断完成：{element['element_id']}（{gate.engine}）",
            }
        )
    active_refs = {
        f"R-{crime_id}-{item['element_id']}"
        for item in coverage
        if item["verdict"] != "not_applicable"
    }
    candidates = call(
        "rule_assignment",
        RULE_SYSTEM,
        {
            "allowed_rules": [item for item in rule_brief if item["rule_ref"] in active_refs],
            "coverage": coverage,
            "candidates": [
                {"id": f"c{index}", **item["finding"].model_dump(mode="json")}
                for index, item in enumerate(candidates)
            ],
        },
        lambda data: _assign_rules(data, candidates, active_refs, logs),
    )
    findings = call(
        "assemble",
        MERGE_SYSTEM,
        {
            "candidates": [
                {
                    "id": f"c{index}",
                    **item["finding"].model_dump(mode="json"),
                    "fact_ids": item["fact_ids"],
                }
                for index, item in enumerate(candidates)
            ]
        },
        lambda data: _assemble(data, candidates),
    )
    events.append(
        {
            "stage": "builder",
            "event_type": "stage_completed",
            "payload": {
                "mode": "functional",
                "documents": len(documents),
                "facts": len(facts),
                "candidates": len(findings),
                "tasks": phases,
            },
            "message": f"GLM 分工完成：{len(documents)} 份文书、{len(facts)} 条事实、{len(findings)} 条候选",
        }
    )
    return (
        findings,
        coverage,
        events,
        {
            "provider": provider,
            "model": model,
            "prompt_version": PROMPT_VERSION,
        },
    )
