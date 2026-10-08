"""Separate source extraction, specialist reasoning and dossier assembly."""

from __future__ import annotations

import hashlib
import inspect
import json
import time
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, TypeVar

from ..diagnostics import exception_details, log_diagnostic
from ..jev.context_router import ContextRouter, routing_event
from ..schemas import Citation, Finding
from . import builder, llm

PROMPT_VERSION = "functional-builder-v12-element-repair"
T = TypeVar("T")
APPLICABILITY_STATUSES = {"applicable", "not_applicable", "uncertain"}
FACT_BATCH_SOURCE_CHARS = 20_000
MAX_INPUT_CHARS_PER_CALL = 80_000
MAX_TOTAL_INPUT_CHARS = 1_000_000
MAX_OUTPUT_CHARS_PER_CALL = 100_000
MAX_TOTAL_OUTPUT_CHARS = 1_000_000
MAX_COMPLETION_TOKENS_PER_CALL = 16_384
MAX_TOTAL_COMPLETION_TOKENS = 262_144
MAX_MODEL_CALLS = 64
MAX_BUILD_SECONDS = 900.0


@dataclass(frozen=True)
class BuilderBudget:
    """Uncalibrated safety ceilings; source content is never silently clipped."""

    fact_batch_source_chars: int = FACT_BATCH_SOURCE_CHARS
    input_chars_per_call: int = MAX_INPUT_CHARS_PER_CALL
    total_input_chars: int = MAX_TOTAL_INPUT_CHARS
    output_chars_per_call: int = MAX_OUTPUT_CHARS_PER_CALL
    total_output_chars: int = MAX_TOTAL_OUTPUT_CHARS
    completion_tokens_per_call: int = MAX_COMPLETION_TOKENS_PER_CALL
    total_completion_tokens: int = MAX_TOTAL_COMPLETION_TOKENS
    model_calls: int = MAX_MODEL_CALLS
    duration_seconds: float = MAX_BUILD_SECONDS

    def __post_init__(self) -> None:
        if any(
            value <= 0
            for value in (
                self.fact_batch_source_chars,
                self.input_chars_per_call,
                self.total_input_chars,
                self.output_chars_per_call,
                self.total_output_chars,
                self.completion_tokens_per_call,
                self.total_completion_tokens,
                self.model_calls,
                self.duration_seconds,
            )
        ):
            raise ValueError("Builder budget limits must be positive")


class BuilderBudgetExceeded(RuntimeError):
    def __init__(self, budget_name: str, limit: int | float, observed: int | float) -> None:
        super().__init__(f"Builder budget exceeded: {budget_name}")
        self.budget_name = budget_name
        self.limit = limit
        self.observed = observed


class BuilderIncompleteError(RuntimeError):
    """The Builder stopped safely and carries its latest validated checkpoint."""

    def __init__(self, phase: str, reason_code: str, checkpoint: dict[str, Any]) -> None:
        super().__init__(f"Functional Builder incomplete during {phase}: {reason_code}")
        self.phase = phase
        self.reason_code = reason_code
        self.checkpoint = checkpoint


FACT_SYSTEM = (
    "[functional:extract] 你只整理当前文档批次中的原子事实，不提出问题或法律结论。"
    "批次由完整源段落组成；只逐段抽取输入中可见内容，不把批次缺项说成整份文书或全卷不存在。"
    "保留人物、对象、编号、数值、时间、"
    "明确缺少或未查清的事项，以及更正、说明、正常手续和模拟字段的用途。"
    "言词材料只说某人陈述了什么，不把其陈述当成已证明事实。"
    "每条事实尽量只谈一个对象的一项属性，引用逐字原文；不能创造编号或页码。"
    "quoted_text必须是对应text中连续出现的完整片段，标点、空格、换行也照抄；"
    "不得用省略号拼接两段原文，也不得将概括或改写当作引文。"
    "kind可用event/number/identifier/procedure/unresolved/context。"
    '只输出JSON：{"read_material_ids":["所有读过的段落编号"],"facts":['
    '{"subject":"对象","aspect":"属性","claim":"忠于原文的事实",'
    '"kind":"context","citations":[{"material_id":"...","quoted_text":"逐字片段"}]}]}。'
)
COMMON_SYSTEM = (
    "输入facts是Jev针对本专项分拣的材料包，不是全卷全部事实。"
    "支持、反证、解释和不确定关联均可能保留，分拣不证明事实成立。"
    "材料包未见某事项不等于全卷已证明不存在；缺口必须说明当前核查范围与待核事实。"
    "你是案审候选问题发现员，只完成本次指定的任务。事实卡均附已核对的原文，"
    "卡中的概括仍需服从引文。材料目录只说明范围，不证明某个手续或事实不存在。"
    "不从安全演示编号、化名、模拟哈希推断真实取证缺陷；演示材料内部记载可互相核对。"
    "只提出具体、有材料依据且与当前要件相关的候选。正常流程、已解释的差异、"
    "未触发的替代犯罪路径不得报缺；没有凶器线索不能要求凶器扣押。"
    "禁止直接推出有罪、无罪、调包、造假、排除证据或补正的确定法律后果。"
    "rule_ref是内部R-罪名-要件编号，只表示候选来源任务的提议关联；"
    "编号存在不证明候选对该要件有法律影响，也不是法条名称、条号或legal_basis。"
    "只能逐字选用本次输入提供的rule_ref，不能据此推导法律归属或覆盖结论。"
)
FINDING_ITEM_CONTRACT = (
    "每项候选都包含type、statement、severity、rule_ref、fact_ids和remediation；"
    "type与rule_ref只能取本任务允许的值。fact_ids只指向所给事实，"
    "不得自造引文、材料位置或检索日志；statement和remediation使用自然语言，"
    "不得夹带fNN编号。"
)
FINDINGS_OUTPUT_CONTRACT = (
    FINDING_ITEM_CONTRACT + '只输出一个JSON对象，顶层只有findings：{"findings":[{"type":"conflict",'
    '"statement":"具体候选","severity":"medium","rule_ref":"所给编号",'
    '"fact_ids":["f0"],"remediation":"需核查事项"}]}。没有具体问题时findings为空数组。'
)
ELEMENT_OUTPUT_CONTRACT = (
    FINDING_ITEM_CONTRACT
    + "本任务findings只允许gap；每项fact_ids至少包含一条kind=unresolved的事实卡，"
    "且该事实必须明确记载待核事项。"
    "输入没有kind=unresolved事实，或没有与候选直接相关的明确待核事实时，findings必须为空数组。"
    "不得将event/number/identifier/procedure/context事实冒充unresolved，也不得新建或修改事实卡；"
    "没有缺口候选仍须完整输出analysis，说明已有事实及本次材料范围。"
    "不得按规则表要求清单自行判定缺失，也不复述conflict或procedure候选。"
    "不得从本专项材料包未提及某项推断缺失；已有线索但待查时须保留该线索。"
    "gap表述以'在已检索范围内未发现'开头，只能描述本次输入范围，不能说全卷全无。"
    "只输出一个JSON对象，顶层必须且只能包含findings和analysis，且不得省略任一字段。"
    '唯一JSON结构：{"findings":[{"type":"gap","statement":"在已检索范围内未发现……",'
    '"severity":"medium","rule_ref":"所给编号","fact_ids":["f0"],'
    '"remediation":"需核查事项"}],"analysis":{"fact_ids":["f0"],"note":"事实关系说明"}}。'
    "findings无具体候选时仍须输出空数组；analysis始终是对象，包含fact_ids数组和非空note。"
    "analysis.fact_ids只列与当前要件简述直接相关的事实；没有直接关联事实时给空数组，"
    "note仍须说明本次材料范围及关系判断。"
)
CONFLICT_SYSTEM = (
    (
        "[functional:conflicts] 你只比对跨文书事实，包括同一对象的编号、数值、部位、等级、"
        "时间及统计口径。先核对是否同一对象、同一时点或同一版本，"
        "不同时间或可并存事实不必矛盾。问题应引用差异两侧的fact_ids。"
    )
    + COMMON_SYSTEM
    + FINDINGS_OUTPUT_CONTRACT
    + (
        "本任务type只允许conflict，不报缺口或程序。只输出与本任务当前rule直接相关的差异；"
        "若差异与该要件无直接联系则findings留空，不为其他要件代写候选。"
        "每项独立差异单独一个候选，不能把不同属性的两项差异塞进一句结论；"
        "不能因一项差异可能间接影响多个要件就复制多份候选。"
    )
)
PROCEDURE_SYSTEM = (
    (
        "[functional:procedure] 你只根据程序事实卡和程序核对规则找具体程序待查事项。"
        "相邻段落记录的签名、资质、交接、告知与时机均有效，不能要求每段重复。"
        "条件性核对项先判断本案是否触发；规则法条未核实或后果附条件时不得作确定推断。"
    )
    + COMMON_SYSTEM
    + FINDINGS_OUTPUT_CONTRACT
    + (
        "本任务type只允许procedure。跨文书编号、部位、数值或等级差异由独立任务负责，"
        "本任务不得重复产出这些冲突。只是法律评价尚待综合审查而取证已齐备时，不构成程序缺陷。"
    )
)
ELEMENT_SYSTEM = (
    (
        "[functional:element_relation] 你只把输入的事实卡与当前要件简述作直接关联。"
        "最多指出原文明确记载的待核事项；不从事实包未提及某项推断证据缺失。"
        "不判断要件必要性、整体适用性或covered/partial/missing，不穷尽替代或加重路径。"
        "完整要求与覆盖状态留给后续唯一规则审查。"
    )
    + COMMON_SYSTEM
    + ELEMENT_OUTPUT_CONTRACT
)
# Retired prompts remain importable for old test fixtures; the active build path
# never asks GLM to assign every rule or merge candidate findings.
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


def _quote_ids(material_id: str, source_text: str, quote: str) -> list[str]:
    ids = []
    start = 0
    while True:
        offset = source_text.find(quote, start)
        if offset < 0:
            return ids
        digest = hashlib.sha256(f"{material_id}\0{offset}\0{quote}".encode()).hexdigest()[:20]
        ids.append(f"q-{digest}")
        start = offset + 1


def _fact_registry(materials: list[dict], facts: list[dict]) -> dict[str, Any]:
    documents: dict[str, list[str]] = {}
    for material in materials:
        documents.setdefault(material.get("source_file") or material["material_id"], []).append(
            material["material_id"]
        )

    quotes: dict[str, dict[str, Any]] = {}
    registered_facts = []
    for fact in facts:
        citations = []
        for citation in fact["citations"]:
            for quote_id in citation["quote_ids"]:
                quote = {
                    "quote_id": quote_id,
                    "material_id": citation["material_id"],
                    "quoted_text": citation["quoted_text"],
                    "source_match_status": "verbatim",
                    "citation_state": "claim",
                }
                quotes[quote_id] = quote
                citations.append({"quote_id": quote_id, **quote})
        registered_facts.append(
            {
                "fact_id": fact["fact_id"],
                "subject": fact["subject"],
                "aspect": fact["aspect"],
                "claim": fact["claim"],
                "kind": fact["kind"],
                "citations": citations,
            }
        )
    return {
        "schema_version": "builder.fact_registry.v1",
        "documents": [
            {
                "document_id": "d-" + hashlib.sha256(source_file.encode("utf-8")).hexdigest()[:20],
                "source_file": source_file,
                "material_ids": material_ids,
            }
            for source_file, material_ids in documents.items()
        ],
        "facts": registered_facts,
        "quotes": list(quotes.values()),
    }


def _paragraph_batches(document: list[dict], max_source_chars: int) -> Iterator[list[dict]]:
    batch: list[dict] = []
    source_chars = 0
    for material in document:
        text = material["text"]
        if len(text) > max_source_chars:
            raise BuilderBudgetExceeded("fact_batch_source_chars", max_source_chars, len(text))
        if batch and source_chars + len(text) > max_source_chars:
            yield batch
            batch = []
            source_chars = 0
        batch.append(material)
        source_chars += len(text)
    if batch:
        yield batch


def _facts(data: dict, document: list[dict], offset: int) -> list[dict]:
    by_id = {material["material_id"]: material for material in document}
    read_ids = data.get("read_material_ids")
    if (
        not isinstance(read_ids, list)
        or any(not isinstance(mid, str) for mid in read_ids)
        or len(read_ids) != len(by_id)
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
        normalized_citations = []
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
            quote_ids = _quote_ids(mid, by_id[mid]["text"], quote)
            if not quote_ids:
                raise ValueError("Atomic fact quote has no stable source match")
            normalized_citations.append(
                {"material_id": mid, "quoted_text": quote, "quote_ids": quote_ids}
            )
        facts.append(
            {
                "fact_id": f"f{offset + len(facts)}",
                **{key: item[key] for key in ("subject", "aspect", "claim", "kind")},
                "citations": normalized_citations,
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
        if candidate.get("type") == "gap" and (
            not ids or not any(facts[fid].get("kind") == "unresolved" for fid in ids)
        ):
            raise ValueError("Gap drafts require an explicit unresolved source fact")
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
            citations=[
                Citation(
                    state="claim",
                    material_id=citation["material_id"],
                    quoted_text=citation["quoted_text"],
                )
                for citation in citations
            ],
            search_log_ids=logs.get(candidate["rule_ref"], []),
            remediation=candidate.get("remediation", ""),
        )
        result.append({"finding": finding, "fact_ids": ids})
    return result


def _applicability(raw: object, facts: dict[str, dict]) -> dict:
    """Normalize whole-element scope; an incomplete branch list cannot exclude an element."""
    if raw is None:
        return {
            "scope": "whole_element",
            "status": "uncertain",
            "branches_complete": False,
            "branches": [],
            "basis_fact_ids": [],
            "reason": "未提供结构化适用范围，需要按完整要件独立核查。",
        }
    if not isinstance(raw, dict):
        raise ValueError("Element applicability must be an object")
    if raw.get("scope") != "whole_element":
        raise ValueError("Element applicability must cover the whole element")

    declared_status = raw.get("status")
    if declared_status is not None and declared_status not in APPLICABILITY_STATUSES:
        raise ValueError("Element applicability has an invalid status")
    branches_complete = raw.get("branches_complete", False)
    if not isinstance(branches_complete, bool):
        raise ValueError("Element applicability branches_complete must be a boolean")
    raw_branches = raw.get("branches", [])
    if not isinstance(raw_branches, list):
        raise ValueError("Element applicability branches must be an array")

    branches = []
    names = set()
    for item in raw_branches:
        if not isinstance(item, dict):
            raise ValueError("Element applicability branch must be an object")
        name = item.get("name")
        status = item.get("status")
        if not isinstance(name, str) or not name.strip() or name in names:
            raise ValueError("Element applicability branches require unique names")
        if status not in APPLICABILITY_STATUSES:
            raise ValueError("Element applicability branch has an invalid status")
        names.add(name)
        basis_fact_ids = _fact_ids(item.get("basis_fact_ids", []), facts)
        branches.append({"name": name, "status": status, "basis_fact_ids": basis_fact_ids})

    basis_fact_ids = _fact_ids(raw.get("basis_fact_ids", []), facts)
    all_basis_ids = list(
        dict.fromkeys(
            basis_fact_ids
            + [fact_id for branch in branches for fact_id in branch["basis_fact_ids"]]
        )
    )
    statuses = [branch["status"] for branch in branches]
    if "applicable" in statuses:
        status = "applicable"
    elif "uncertain" in statuses:
        status = "uncertain"
    elif statuses and branches_complete and all(s == "not_applicable" for s in statuses):
        status = "not_applicable"
    else:
        status = "uncertain"

    # A branch summary can prove that an element is in scope, but an omitted or
    # conflicting aggregate cannot prove that every route is out of scope.
    if declared_status == "applicable" and status != "applicable":
        status = "uncertain"
    if declared_status == "not_applicable" and status != "not_applicable":
        status = "applicable" if "applicable" in statuses else "uncertain"
    if declared_status == "uncertain" or (declared_status is None and status == "not_applicable"):
        status = "uncertain"
    reason = raw.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("Element applicability requires a reason")
    result = {
        "scope": "whole_element",
        "status": status,
        "branches_complete": branches_complete,
        "branches": branches,
        "basis_fact_ids": all_basis_ids,
        "reason": reason.strip(),
    }
    if statuses and branches_complete and all(s == "not_applicable" for s in statuses):
        # The model's completeness flag is useful audit context, not a machine
        # proof that it enumerated every route in the rule.
        result["exhaustiveness_unverified"] = True
        result["reported_status"] = declared_status or status
    return result


def _analysis(data: dict, facts: dict[str, dict]) -> tuple[list[str], str, dict]:
    analysis = data.get("analysis")
    if not isinstance(analysis, dict):
        raise ValueError("Element requires an analysis object")
    linked = _fact_ids(analysis.get("fact_ids"), facts)
    note = analysis.get("note")
    if not isinstance(note, str) or not note.strip():
        raise ValueError("Element analysis requires an evidence explanation")
    reported = analysis.get("applicability")
    model_draft = {}
    if isinstance(reported, dict):
        status = reported.get("status")
        if isinstance(status, str) and status in APPLICABILITY_STATUSES:
            model_draft["reported_status"] = status
        branches_complete = reported.get("branches_complete")
        if isinstance(branches_complete, bool):
            model_draft["reported_branches_complete"] = branches_complete
    applicability = {
        "scope": "whole_element",
        "status": "uncertain",
        "branches_complete": False,
        "branches": [],
        "basis_fact_ids": [],
        "reason": "整体适用性留给后续规则审查；Functional Builder仅整理事实关系草稿。",
        "authority": "code_conservative_default",
    }
    if model_draft:
        applicability["reported_model_draft"] = model_draft
    return linked, note, applicability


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


def _assemble(candidates: list[dict], legacy_candidates: list[dict] | None = None) -> list[Finding]:
    """Assemble validated candidates, collapsing only exact deterministic repeats.

    The optional first argument preserves the former private helper shape for
    callers that still pass a retired model grouping proposal.
    """
    if legacy_candidates is not None:
        candidates = legacy_candidates
    assembled: dict[tuple, dict] = {}
    for item in candidates:
        finding: Finding = item["finding"]
        fact_ids = tuple(sorted(set(item.get("fact_ids", []))))
        key = (
            finding.type,
            finding.rule_ref,
            finding.statement.strip(),
            finding.remediation.strip(),
            fact_ids,
        )
        previous = assembled.get(key)
        if previous is None:
            assembled[key] = item
            continue
        old = previous["finding"]
        citations = list(
            {
                (citation.material_id, citation.quoted_text): citation
                for citation in [*old.citations, *finding.citations]
            }.values()
        )
        search_log_ids = list(dict.fromkeys([*old.search_log_ids, *finding.search_log_ids]))
        previous["finding"] = old.model_copy(
            update={"citations": citations, "search_log_ids": search_log_ids}
        )
    return [item["finding"] for item in assembled.values()]


def build(
    materials: list[dict],
    rules: dict,
    crime_id: str,
    run_id: str,
    search_log_ids: list[str],
    *,
    chat_fn: Callable | None = None,
    gates: object | None = None,
    router: ContextRouter | None = None,
    budget: BuilderBudget | None = None,
    event_callback: Callable[[dict], None] | None = None,
    checkpoint_callback: Callable[[dict], None] | None = None,
) -> tuple[list[Finding], list[dict], list[dict], dict]:
    """Extract grounded drafts under explicit budgets; final coverage is downstream-owned."""
    model_chat = chat_fn or llm.chat
    context_router = router or ContextRouter(chat_fn=model_chat)
    active_budget = budget or BuilderBudget()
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
    started = time.monotonic()
    facts: list[dict] = []
    candidates: list[dict] = []
    coverage_drafts: list[dict] = []
    element_applicabilities: list[dict] = []
    element_contexts: dict[str, dict] = {}
    callback_state = {"event": event_callback, "checkpoint": checkpoint_callback}
    callback_errors = 0
    budget_state: dict[str, Any] = {
        "calls": 0,
        "input_chars": 0,
        "output_chars": 0,
        "completion_tokens_used": 0,
        "completion_tokens_reserved": 0,
        "reported_usage": {},
        "usage_estimated": False,
    }
    model_calls: list[dict[str, Any]] = []

    def safe_copy(value: Any) -> Any:
        return json.loads(json.dumps(value, ensure_ascii=False))

    def candidate_drafts() -> list[dict]:
        return [
            {
                "candidate_id": f"c{index}",
                "status": "pending_semantic_review",
                "finding": item["finding"].model_dump(mode="json"),
                "fact_ids": list(item["fact_ids"]),
            }
            for index, item in enumerate(candidates)
        ]

    def checkpoint(phase: str, status: str, reason_code: str | None = None) -> dict[str, Any]:
        result = {
            "schema_version": "functional_builder.checkpoint.v1",
            "phase": phase,
            "status": status,
            "facts": safe_copy(facts),
            "fact_registry": _fact_registry(materials, facts),
            "candidate_drafts": candidate_drafts(),
            "coverage_drafts": safe_copy(coverage_drafts),
            "builder_status": {
                "state": status,
                "phase": phase,
                "calls": budget_state["calls"],
                "elapsed_seconds": round(time.monotonic() - started, 3),
                "reason_code": reason_code,
            },
            "metadata": {
                "provider": provider,
                "model": model,
                "prompt_version": PROMPT_VERSION,
                "budget_usage": safe_copy(budget_state),
                "model_calls": safe_copy(model_calls),
            },
        }
        if reason_code:
            result["reason_code"] = reason_code
        return result

    def emit_event(event: dict) -> None:
        nonlocal callback_errors
        events.append(event)
        callback = callback_state["event"]
        if callback is None:
            return
        try:
            callback(safe_copy(event))
        except Exception:
            callback_errors += 1
            callback_state["event"] = None

    def emit_checkpoint(phase: str, status: str = "in_progress") -> dict[str, Any]:
        nonlocal callback_errors
        value = checkpoint(phase, status)
        callback = callback_state["checkpoint"]
        if callback is None:
            return value
        try:
            callback(value)
        except Exception:
            callback_errors += 1
            callback_state["checkpoint"] = None
        return value

    def stop_incomplete(phase: str, error: Exception) -> BuilderIncompleteError:
        nonlocal callback_errors
        if isinstance(error, BuilderBudgetExceeded):
            reason_code = error.budget_name
        else:
            reason_code = type(error).__name__
        diagnostics = exception_details(error, phase=phase)
        log_diagnostic({"role": "builder", "task": phase, **diagnostics})
        value = checkpoint(phase, "incomplete", reason_code)
        status_event = {
            "stage": "builder",
            "event_type": "stage_completed",
            "payload": {
                "mode": "functional",
                "status": "incomplete",
                "phase": phase,
                "task": phase,
                "reason_code": reason_code,
                **diagnostics,
                "calls": budget_state["calls"],
            },
            "message": f"GLM 功能任务未完成：{phase}（{reason_code}）",
        }
        emit_event(status_event)
        callback = callback_state["checkpoint"]
        if callback is not None:
            try:
                callback(value)
            except Exception:
                callback_errors += 1
                callback_state["checkpoint"] = None
        return BuilderIncompleteError(phase, reason_code, value)

    def ensure_run_budget(phase: str) -> None:
        elapsed = time.monotonic() - started
        if elapsed >= active_budget.duration_seconds:
            raise stop_incomplete(
                phase,
                BuilderBudgetExceeded("duration_seconds", active_budget.duration_seconds, elapsed),
            )

    def _merge_usage(target: dict[str, Any], usage: dict[str, Any]) -> None:
        for key, value in usage.items():
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                target[key] = target.get(key, 0) + value
            elif isinstance(value, dict):
                details = target.setdefault(key, {})
                for detail_key, count in value.items():
                    if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
                        details[detail_key] = details.get(detail_key, 0) + count

    def call(
        phase: str,
        system: str,
        payload: dict,
        validate: Callable[[dict], T],
        *,
        repair_attempt: int = 0,
    ) -> T:
        nonlocal provider, model
        ensure_run_budget(phase)
        request_text = json.dumps(payload, ensure_ascii=False)
        input_chars = len(system) + len(request_text)
        if input_chars > active_budget.input_chars_per_call:
            raise stop_incomplete(
                phase,
                BuilderBudgetExceeded(
                    "input_chars_per_call", active_budget.input_chars_per_call, input_chars
                ),
            )
        if budget_state["input_chars"] + input_chars > active_budget.total_input_chars:
            raise stop_incomplete(
                phase,
                BuilderBudgetExceeded(
                    "total_input_chars",
                    active_budget.total_input_chars,
                    budget_state["input_chars"] + input_chars,
                ),
            )
        if budget_state["calls"] >= active_budget.model_calls:
            raise stop_incomplete(
                phase,
                BuilderBudgetExceeded(
                    "model_calls", active_budget.model_calls, budget_state["calls"] + 1
                ),
            )
        remaining_tokens = (
            active_budget.total_completion_tokens
            - budget_state["completion_tokens_used"]
            - budget_state["completion_tokens_reserved"]
        )
        if remaining_tokens <= 0:
            raise stop_incomplete(
                phase,
                BuilderBudgetExceeded(
                    "total_completion_tokens",
                    active_budget.total_completion_tokens,
                    budget_state["completion_tokens_used"],
                ),
            )
        token_cap = min(active_budget.completion_tokens_per_call, remaining_tokens)
        remaining_seconds = active_budget.duration_seconds - (time.monotonic() - started)
        if remaining_seconds <= 0:
            raise stop_incomplete(
                phase,
                BuilderBudgetExceeded(
                    "duration_seconds", active_budget.duration_seconds, time.monotonic() - started
                ),
            )

        budget_state["calls"] += 1
        budget_state["input_chars"] += input_chars
        budget_state["completion_tokens_reserved"] += token_cap
        phases.append(phase)
        call_record = {
            "phase": phase,
            "role": "builder",
            "provider": None,
            "model": None,
            "input_chars": input_chars,
            "max_tokens": token_cap,
            "usage": {},
            "status": "in_progress",
            "repair_attempt": repair_attempt,
        }
        model_calls.append(call_record)
        call_started = time.monotonic()
        options = {
            "deadline_seconds": remaining_seconds,
            "max_input_chars": active_budget.input_chars_per_call,
            "max_output_chars": active_budget.output_chars_per_call,
            "max_tokens": token_cap,
            "max_attempts": 1,
        }
        validating = False
        try:
            try:
                signature = inspect.signature(model_chat)
                parameters = signature.parameters
                accepts_kwargs = any(
                    parameter.kind == inspect.Parameter.VAR_KEYWORD
                    for parameter in parameters.values()
                )
                call_options = {
                    key: value
                    for key, value in options.items()
                    if accepts_kwargs or key in parameters
                }
            except (TypeError, ValueError):
                call_options = {}
            request_started = time.monotonic()
            reply = model_chat("builder", system, request_text, **call_options)
            provider, model = reply.provider, reply.model
            call_record["provider"] = provider
            call_record["model"] = model
            usage = getattr(reply, "usage", {})
            usage = usage if isinstance(usage, dict) else {}
            call_record["usage"] = safe_copy(usage)
            reported_completion = usage.get("completion_tokens")
            has_reported_completion = (
                isinstance(reported_completion, int)
                and not isinstance(reported_completion, bool)
                and reported_completion >= 0
            )
            budget_state["completion_tokens_reserved"] -= token_cap
            if has_reported_completion:
                budget_state["completion_tokens_used"] += reported_completion
                _merge_usage(budget_state["reported_usage"], usage)
                if reported_completion > token_cap:
                    if reported_completion > active_budget.completion_tokens_per_call:
                        budget_name = "completion_tokens_per_call"
                        limit = active_budget.completion_tokens_per_call
                        observed = reported_completion
                    else:
                        budget_name = "total_completion_tokens"
                        limit = active_budget.total_completion_tokens
                        observed = budget_state["completion_tokens_used"]
                    raise BuilderBudgetExceeded(budget_name, limit, observed)
            else:
                budget_state["completion_tokens_used"] += token_cap
                budget_state["usage_estimated"] = True
            output_chars = len(getattr(reply, "content", ""))
            budget_state["output_chars"] += output_chars
            call_record["elapsed_seconds"] = round(time.monotonic() - request_started, 3)
            call_record["status"] = "response_received"
            if output_chars > active_budget.output_chars_per_call:
                raise BuilderBudgetExceeded(
                    "output_chars_per_call", active_budget.output_chars_per_call, output_chars
                )
            if budget_state["output_chars"] > active_budget.total_output_chars:
                raise BuilderBudgetExceeded(
                    "total_output_chars",
                    active_budget.total_output_chars,
                    budget_state["output_chars"],
                )
            validating = True
            value = validate(_object(reply))
        except BuilderIncompleteError:
            raise
        except Exception as exc:
            call_record["elapsed_seconds"] = round(time.monotonic() - call_started, 3)
            call_record["status"] = "failed"
            call_record.update(exception_details(exc, phase=phase))
            if hasattr(exc, "stream_attempts"):
                call_record["stream_attempts"] = safe_copy(exc.stream_attempts)
            emit_event(
                {
                    "stage": "builder",
                    "event_type": "builder_progress",
                    "payload": {
                        "mode": "functional",
                        "task": phase,
                        "calls": budget_state["calls"],
                        "output_valid": False,
                        **exception_details(exc, phase=phase),
                        "reason_code": (
                            exc.budget_name
                            if isinstance(exc, BuilderBudgetExceeded)
                            else type(exc).__name__
                        ),
                    },
                    "message": f"GLM 输出未完成或校验未通过：{phase}",
                }
            )
            # Extraction and element drafts may be regenerated once after validation failure.
            # The replacement is checked against the same untouched source and budgets.
            if (
                (phase == "extract" or phase.startswith("element:"))
                and validating
                and isinstance(exc, ValueError)
                and not repair_attempt
            ):
                emit_event(
                    {
                        "stage": "builder",
                        "event_type": "builder_progress",
                        "payload": {"mode": "functional", "task": phase, "repair_attempt": 1},
                        "message": ("抽取结果未通过原文校验，正在按原文重新抽取一次"
                                    if phase == "extract" else
                                    "要件草稿未通过校验，正在按原事实重新生成一次"),
                    }
                )
                instruction = (
                    "上次输出未通过校验：" + str(exc) + "。请重新生成本批次完整JSON。"
                )
                if phase == "extract":
                    instruction += (
                        "不沿用上次引文。read_material_ids逐一列出全部输入段落；"
                        "每条quoted_text必须直接复制对应段落text的连续片段，"
                        "保留标点和空白，不能拼接、概括或改写。不得删掉输入段落或编造事实。"
                    )
                else:
                    instruction += (
                        "顶层必须包含findings和analysis，不能省略分析。"
                        "缺口候选的fact_ids必须引用本次输入中kind=unresolved且明确记载"
                        "该待核事项的事实；没有这种事实时findings必须为空数组，"
                        "analysis仍须列出直接相关事实并说明已有线索及本次范围。"
                        "不得推断全卷缺失，不得编造或修改事实ID、kind、原文、规则或来源。"
                    )
                repair_payload = {**payload, "repair_instruction": instruction}
                return call(phase, system, repair_payload, validate, repair_attempt=1)
            raise stop_incomplete(phase, exc) from None
        call_record["status"] = "validated"
        emit_event(
            {
                "stage": "builder",
                "event_type": "builder_progress",
                "payload": {
                    "mode": "functional",
                    "task": phase,
                    "calls": budget_state["calls"],
                    "output_valid": True,
                },
                "message": f"GLM 功能任务完成：{phase}",
            }
        )
        return value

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
        try:
            batches = list(_paragraph_batches(document, active_budget.fact_batch_source_chars))
        except BuilderBudgetExceeded as exc:
            raise stop_incomplete("extract", exc) from None
        for batch_index, batch in enumerate(batches):
            ensure_run_budget("extract")
            extracted = call(
                "extract",
                FACT_SYSTEM,
                {
                    "document": Path(source).name,
                    "document_id": "d-" + hashlib.sha256(source.encode("utf-8")).hexdigest()[:20],
                    "document_material_count": len(document),
                    "batch_index": batch_index,
                    "batch_count": len(batches),
                    "paragraphs": [
                        {"material_id": m["material_id"], "text": m["text"]} for m in batch
                    ],
                },
                lambda data, batch=batch: _facts(data, batch, len(facts)),
            )
            facts.extend(extracted)
            emit_checkpoint("extract")
    by_fact = {fact["fact_id"]: fact for fact in facts}

    source_by_id = {m["material_id"]: m.get("source_file") for m in materials}

    def routing_fact(fact: dict) -> dict:
        return {
            "id": fact["fact_id"],
            "kind": "fact",
            "content": fact,
            "source_files": sorted(
                {
                    source_by_id[c["material_id"]]
                    for c in fact["citations"]
                    if source_by_id.get(c["material_id"])
                }
            ),
        }

    def route_facts(target: dict, pinned: set[str] | None = None) -> list[dict]:
        ensure_run_budget(str(target.get("id", "routing")))
        try:
            packet = context_router.route(
                target,
                [routing_fact(fact) for fact in facts],
                pinned_ids=pinned,
            )
        except Exception as exc:
            raise stop_incomplete(str(target.get("id", "routing")), exc) from None
        ensure_run_budget(str(target.get("id", "routing")))
        selected = [item["content"] for item in packet.items]
        expanded = selected
        packet.audit["document_context_fact_ids"] = [
            fact["fact_id"] for fact in expanded if fact not in selected
        ]
        packet.audit["delivered_count"] = len(expanded)
        emit_event(routing_event(packet.audit))
        return expanded

    ensure_run_budget("routing_prepare")
    try:
        prepared_routes = context_router.prepare(
            [{"element_rule": element} for element in elements]
            + [{"procedure_checks": crime.get("procedure_checks", [])}],
            [routing_fact(fact) for fact in facts],
        )
    except Exception as exc:
        raise stop_incomplete("routing_prepare", exc) from None
    emit_event(routing_event(prepared_routes))
    ensure_run_budget("routing_prepare")

    def source_materials(selected: list[dict]) -> list[dict]:
        mids = {c["material_id"] for fact in selected for c in fact["citations"]}
        return [m for m in materials if m["material_id"] in mids]

    rule_brief = [
        {"rule_ref": f"R-{crime_id}-{e['element_id']}", "desc": e.get("desc", "")} for e in elements
    ]
    # Compare one rule domain at a time; the code binds each result to that domain.
    seen_packets: set[tuple[str, tuple[str, ...]]] = set()
    for element in elements:
        ref = f"R-{crime_id}-{element['element_id']}"
        selected = route_facts(
            {
                "id": "conflicts:" + element["element_id"],
                "element_rule": element,
                "task": "比较同一对象属性的跨文书记载；包括别名、"
                "不同数值、不同版本、更正及解释，不判断是否真的冲突。",
            },
        )
        packet_key = (ref, tuple(fact["fact_id"] for fact in selected))
        if len(selected) < 2 or packet_key in seen_packets:
            continue
        seen_packets.add(packet_key)
        selected_by_id = {fact["fact_id"]: fact for fact in selected}
        candidates.extend(
            call(
                "conflicts",
                CONFLICT_SYSTEM,
                {
                    "crime_id": crime_id,
                    "rule": next(r for r in rule_brief if r["rule_ref"] == ref),
                    "facts": selected,
                },
                lambda data, selected_by_id=selected_by_id, ref=ref: _candidates(
                    data, selected_by_id, {ref}, logs, {"conflict"}
                ),
            )
        )
        emit_checkpoint("conflicts")
    procedure_facts = route_facts(
        {
            "id": "procedure",
            "procedure_checks": crime.get("procedure_checks", []),
            "task": "程序检查及条件是否触发，含签名资质、正常手续、更正、说明和反证。",
        }
    )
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
    emit_checkpoint("procedure")
    specialist_findings = [
        {
            "type": item["finding"].type,
            "statement": item["finding"].statement,
            "rule_ref": item["finding"].rule_ref,
            "fact_ids": item["fact_ids"],
        }
        for item in candidates
    ]
    for element in elements:
        ref = f"R-{crime_id}-{element['element_id']}"
        ensure_run_budget("element:" + element["element_id"])
        try:
            packet = context_router.route(
                {"id": "element:" + element["element_id"], "element_rule": element},
                [routing_fact(fact) for fact in facts]
                + [
                    {"id": f"s{index}", "kind": "candidate", "content": item}
                    for index, item in enumerate(specialist_findings)
                ],
                pinned_ids={
                    f"s{index}"
                    for index, item in enumerate(specialist_findings)
                    if item["rule_ref"] == ref
                }
                | {
                    fid
                    for item in specialist_findings
                    if item["rule_ref"] == ref
                    for fid in item["fact_ids"]
                    if fid in by_fact
                },
            )
        except Exception as exc:
            raise stop_incomplete("element_route:" + element["element_id"], exc) from None
        ensure_run_budget("element:" + element["element_id"])
        selected_specialists = [
            item["content"] for item in packet.items if item["kind"] == "candidate"
        ]
        selected_ids = {item["id"] for item in packet.items if item["kind"] == "fact"}
        dependencies = {fid for item in selected_specialists for fid in item["fact_ids"]}
        selected_facts = [fact for fact in facts if fact["fact_id"] in selected_ids | dependencies]
        expanded = selected_facts
        packet.audit["dependency_fact_ids"] = sorted(dependencies - selected_ids)
        packet.audit["document_context_fact_ids"] = [
            fact["fact_id"] for fact in expanded if fact not in selected_facts
        ]
        selected_facts = expanded
        packet.audit["delivered_count"] = len(selected_facts) + len(selected_specialists)
        emit_event(routing_event(packet.audit))
        selected_by_id = {fact["fact_id"]: fact for fact in selected_facts}
        selected_materials = source_materials(selected_facts)
        element_contexts[element["element_id"]] = {
            "all_materials": selected_materials,
            "all_facts": selected_facts,
        }
        element_candidates, (linked, note, applicability) = call(
            "element:" + element["element_id"],
            ELEMENT_SYSTEM,
            {
                "crime_id": crime_id,
                "rule_ref": ref,
                "element_brief": {
                    "element_id": element["element_id"],
                    "description": element.get("desc", ""),
                },
                "facts": selected_facts,
                "specialist_findings": selected_specialists,
            },
            lambda data, ref=ref, selected_by_id=selected_by_id: (
                _candidates(data, selected_by_id, {ref}, logs, {"gap"}),
                _analysis(data, selected_by_id),
            ),
        )
        element_applicabilities.append(applicability)
        candidates.extend(element_candidates)
        linked_material_ids = list(
            dict.fromkeys(
                citation["material_id"]
                for fact_id in linked
                for citation in by_fact[fact_id]["citations"]
            )
        )
        coverage_drafts.append(
            {
                "element_id": element["element_id"],
                "review_status": "draft",
                "requirements": {
                    "desc": element.get("desc", ""),
                    "law_basis": element.get("law_basis", ""),
                    "required_evidence": element.get("required_evidence", []),
                    "checks": element.get("checks", []),
                },
                "fact_ids": linked,
                # Review the delivered packet independently; an empty model-selected
                # relevance list must not erase the source scope for the next reviewer.
                "review_scope_fact_ids": [fact["fact_id"] for fact in selected_facts],
                "candidate_ids": [
                    f"c{index}"
                    for index, candidate in enumerate(candidates)
                    if candidate["finding"].rule_ref == ref
                ],
                "applicability_draft": applicability,
                "linked_material_ids": linked_material_ids,
                "search_log_ids": logs[ref],
                "note": note,
            }
        )
        emit_event(
            {
                "stage": "builder",
                "event_type": "builder_progress",
                "payload": {
                    "task": "requirement_draft",
                    "element_id": element["element_id"],
                    "review_status": "draft",
                    "linked_fact_count": len(linked),
                },
                "message": f"要件事实与要求草稿完成：{element['element_id']}，等待后续权威审查",
            }
        )
        emit_checkpoint("element:" + element["element_id"])
    findings = _assemble(candidates)
    emit_checkpoint("assemble")
    emit_event(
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
    elapsed_seconds = round(time.monotonic() - started, 3)
    build_meta = {
        "provider": provider,
        "model": model,
        "prompt_version": PROMPT_VERSION,
        "builder_status": {
            "state": "complete",
            "phase": "assemble",
            "calls": budget_state["calls"],
            "elapsed_seconds": elapsed_seconds,
            "callback_errors": callback_errors,
        },
        "budget": {
            "limits": asdict(active_budget),
            "usage": safe_copy(budget_state),
        },
        "checkpoint": {
            "schema_version": "functional_builder.checkpoint.v1",
            "phase": "complete",
            "status": "complete",
            "fact_count": len(facts),
            "quote_count": len(_fact_registry(materials, facts)["quotes"]),
            "candidate_count": len(candidates),
            "coverage_draft_count": len(coverage_drafts),
        },
        "model_calls": model_calls,
        "fact_registry": _fact_registry(materials, facts),
        "element_applicability": {
            element["element_id"]: applicability
            for element, applicability in zip(elements, element_applicabilities, strict=True)
        },
        "element_contexts": element_contexts,
    }
    final_checkpoint = checkpoint("complete", "complete")
    final_checkpoint["metadata"]["budget"] = build_meta["budget"]
    final_checkpoint["metadata"]["builder_status"] = build_meta["builder_status"]
    callback = callback_state["checkpoint"]
    if callback is not None:
        try:
            callback(final_checkpoint)
        except Exception:
            callback_errors += 1
            build_meta["builder_status"]["callback_errors"] = callback_errors
    return (
        findings,
        coverage_drafts,
        events,
        build_meta,
    )
