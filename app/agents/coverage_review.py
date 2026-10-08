"""Review coverage drafts against source-checked facts and compiled rule IDs."""

from __future__ import annotations

import copy
import inspect
import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from ..config import AUDITOR_MAX_TOKENS
from ..review_context import FinalResultSnapshot, result_inventory_note
from ..rules.coverage import compile_coverage_rule

PROMPT_VERSION = "coverage-review-v2-explicit-output-contract"
MAX_ELEMENT_INPUT_CHARS = 80_000
MAX_ELEMENT_FACTS = 80
MAX_ELEMENT_OUTPUT_CHARS = 65_536
DEFAULT_STAGE_BUDGET_SECONDS = 300.0
MAX_STAGE_BUDGET_SECONDS = 1800.0
PER_ELEMENT_BUDGET_SECONDS = 120.0


def default_deadline_seconds(element_count: int) -> float:
    """Allow each sequential element its existing request cap, within a stage ceiling."""
    if isinstance(element_count, bool) or not isinstance(element_count, int) or element_count < 0:
        raise ValueError("element_count must be a non-negative integer")
    return min(
        MAX_STAGE_BUDGET_SECONDS,
        max(DEFAULT_STAGE_BUDGET_SECONDS, 60.0 + element_count * PER_ELEMENT_BUDGET_SECONDS),
    )


_SAFE_NOTE = (
    "本项覆盖审查未完成或必要性规则未经人工核验；当前不得据此确认覆盖状态。"
    "请按所列原文、规则版本和待核问题进行人工核对。"
)

SYSTEM = (
    "你只做指定要件内的事实与已编译规则语义核对。规则必要性以编译器给出的ID和来源为准；"
    "不得增加检查点、推断强制文书、补造规则、判断规则已由人工审核，或自行给covered/partial/missing。"
    "仅引用输入中的fact_id、quote_id、reference_id、branch_id、requirement_id和option_id。"
    "quote_id代表对应原文逐字匹配，不代表事实语义已经证实；你只返回ID，代码将回填原文。"
    "问题目录中的rule_ref只是候选发现任务的来源，affected_rule_refs只是待核提议；"
    "编号存在、同一争点去重或原文见证都不证明该问题影响某个要件，不能凭这些字段降级覆盖。"
    "材料或事实库未提及条件时必须用unknown，不能据沉默声称未触发、缺失或不存在。"
    "not_triggered、missing和conflicting必须有直接支持相应状态的fact_id及quote_id。"
    "只输出一个JSON对象，包含element_id、fact_links、branch_states、requirement_states；"
    "备选项与备选组状态由代码按其子要求聚合。不得输出完整说明、引文原文、全局问题清单或未输入的ID。"
    "fact_links每项只对应一个fact_id且不重复；relation只能是supports/contradicts/uncertain/unrelated，"
    "reference_ids只能取evidence_catalog中的reference_id或输入规则中的branch/requirement/option的id。"
    "非unrelated关系必须至少有一个reference_id；supports/contradicts必须有该fact的citations内quote_id。"
    "branch_states逐一覆盖response_ids.branch_ids，每项branch_id唯一，trigger_status只能是"
    "triggered/not_triggered/unknown；requirement_states逐一覆盖response_ids.requirement_ids，"
    "每项requirement_id唯一，status只能是supported/missing/unknown/conflicting。"
    "所有fact_ids和quote_ids均为不重复的字符串数组，quote_ids须属于同项fact_ids的citations。"
    "triggered/not_triggered和supported/missing/conflicting均须有非空fact_ids及quote_ids；"
    "unknown可用空数组。没有分支或要求时对应数组为空。示例中的占位ID须替换为实际输入ID。"
    '唯一JSON结构：{"element_id":"输入element_id","fact_links":[{"fact_id":"输入fact_id",'
    '"relation":"uncertain","reference_ids":["输入reference_id"],"quote_ids":["输入quote_id"]}],'
    '"branch_states":[{"branch_id":"输入branch_id","trigger_status":"unknown",'
    '"fact_ids":[],"quote_ids":[]}],"requirement_states":[{"requirement_id":"输入requirement_id",'
    '"status":"unknown","fact_ids":[],"quote_ids":[]}]}。'
)

_LINK_RELATIONS = {"supports", "contradicts", "uncertain", "unrelated"}
_TRIGGER_STATES = {"triggered", "not_triggered", "unknown"}
_OBLIGATION_STATES = {"supported", "missing", "unknown", "conflicting"}


@dataclass
class CoverageItemReview:
    element_id: str
    status: str
    note: str
    applicability_advice: dict[str, Any] = field(default_factory=dict)
    coverage_advice: dict[str, Any] = field(default_factory=dict)
    evidence_basis: list[dict[str, str]] = field(default_factory=list)
    error: str = ""


@dataclass
class CoverageReviewResult:
    coverage: list[dict[str, Any]]
    reviews: list[CoverageItemReview]
    performed: bool
    calls: int = 0
    provider: str = ""
    model: str = ""
    error: str = ""
    events: list[dict[str, Any]] = field(default_factory=list)
    prompt_version: str = PROMPT_VERSION
    contexts: dict[str, dict] = field(default_factory=dict)
    routing_events: list[dict] = field(default_factory=list)
    state: str = "unverified"
    aggregation: dict[str, dict[str, Any]] = field(default_factory=dict)
    semantic_uncertainties: list[dict[str, Any]] = field(default_factory=list)
    human_approval_required: bool = True


def _plain(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return _plain(value.model_dump(mode="json"))
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise TypeError("input_not_json_compatible")


def _json_object(content: str) -> dict[str, Any]:
    def reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate_json_key")
            result[key] = value
        return result

    def reject_non_finite(_: str) -> None:
        raise ValueError("non_finite_json_number")

    data = json.loads(
        content,
        object_pairs_hook=reject_duplicate_keys,
        parse_constant=reject_non_finite,
    )
    if not isinstance(data, dict):
        raise ValueError("invalid_response_shape")
    return data


def _material_inventory(materials: list[Any]) -> tuple[dict[str, dict[str, Any]], set[str]]:
    by_id: dict[str, dict[str, Any]] = {}
    invalid: set[str] = set()
    for raw in materials:
        try:
            material = _plain(raw)
        except Exception:
            continue
        if not isinstance(material, dict):
            continue
        material_id = material.get("material_id")
        if not isinstance(material_id, str) or not material_id:
            continue
        if not isinstance(material.get("text"), str):
            invalid.add(material_id)
            continue
        if material_id in by_id:
            invalid.add(material_id)
            by_id.pop(material_id, None)
        elif material_id not in invalid:
            by_id[material_id] = material
    return by_id, invalid


def _validated_registry(
    raw: Any, materials_by_id: dict[str, dict[str, Any]], invalid_material_ids: set[str]
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], dict[str, str]]:
    """Validate exact source matching while keeping semantic verification separate."""
    if not isinstance(raw, Mapping) or raw.get("schema_version") != "builder.fact_registry.v1":
        return {}, {}, {"*": "fact_registry_missing_or_invalid"}
    raw_quotes = raw.get("quotes")
    raw_facts = raw.get("facts")
    if not isinstance(raw_quotes, list) or not isinstance(raw_facts, list):
        return {}, {}, {"*": "fact_registry_missing_indexes"}

    quotes: dict[str, dict[str, Any]] = {}
    errors: dict[str, str] = {}
    duplicate_quote_ids: set[str] = set()
    for value in raw_quotes:
        if not isinstance(value, Mapping):
            errors["*"] = "invalid_quote_registry_item"
            continue
        quote_id = value.get("quote_id")
        material_id = value.get("material_id")
        quoted_text = value.get("quoted_text")
        if not isinstance(quote_id, str) or not quote_id:
            errors["*"] = "invalid_quote_id"
            continue
        if quote_id in quotes:
            duplicate_quote_ids.add(quote_id)
            continue
        material = materials_by_id.get(material_id) if isinstance(material_id, str) else None
        if (
            material_id in invalid_material_ids
            or material is None
            or not isinstance(quoted_text, str)
            or not quoted_text
            or quoted_text not in material.get("text", "")
        ):
            errors[quote_id] = "quote_not_verbatim_in_material"
            continue
        if value.get("source_match_status") != "verbatim":
            errors[quote_id] = "quote_source_match_unverified"
            continue
        quotes[quote_id] = {
            "quote_id": quote_id,
            "material_id": material_id,
            "quoted_text": quoted_text,
            "source_match_status": "verbatim",
            "semantic_status": "unverified",
        }
    for quote_id in duplicate_quote_ids:
        quotes.pop(quote_id, None)
        errors[quote_id] = "duplicate_quote_id"

    facts: dict[str, dict[str, Any]] = {}
    duplicate_fact_ids: set[str] = set()
    for value in raw_facts:
        if not isinstance(value, Mapping):
            errors["*"] = "invalid_fact_registry_item"
            continue
        fact_id = value.get("fact_id")
        if not isinstance(fact_id, str) or not fact_id:
            errors["*"] = "invalid_fact_id"
            continue
        if fact_id in facts:
            duplicate_fact_ids.add(fact_id)
            continue
        claim = value.get("claim")
        citations = value.get("citations")
        if not isinstance(claim, str) or not claim.strip() or not isinstance(citations, list):
            errors[fact_id] = "invalid_fact_shape"
            continue
        resolved_citations = []
        citation_error = ""
        for citation in citations:
            if not isinstance(citation, Mapping):
                citation_error = "invalid_fact_citation"
                break
            quote_id = citation.get("quote_id")
            quote = quotes.get(quote_id) if isinstance(quote_id, str) else None
            if quote is None:
                citation_error = errors.get(quote_id, "unknown_fact_quote_id")
                break
            if (
                citation.get("material_id") != quote["material_id"]
                or citation.get("quoted_text") != quote["quoted_text"]
                or citation.get("source_match_status") != "verbatim"
            ):
                citation_error = "fact_quote_registry_mismatch"
                break
            resolved_citations.append(copy.deepcopy(quote))
        if citation_error:
            errors[fact_id] = citation_error
            continue
        if not resolved_citations:
            errors[fact_id] = "fact_has_no_source_quotes"
            continue
        facts[fact_id] = {
            "fact_id": fact_id,
            "subject": value.get("subject", ""),
            "aspect": value.get("aspect", ""),
            "claim": claim.strip(),
            "kind": value.get("kind", ""),
            "citations": resolved_citations,
            "semantic_status": "unverified",
        }
    for fact_id in duplicate_fact_ids:
        facts.pop(fact_id, None)
        errors[fact_id] = "duplicate_fact_id"
    return facts, quotes, errors


def _element_rule(rules: dict[str, Any], crime_id: str, element_id: str) -> dict[str, Any]:
    crime = rules.get(crime_id, {})
    if not isinstance(crime, dict):
        raise ValueError("invalid_crime_rule")
    elements = crime.get("elements", [])
    if not isinstance(elements, list):
        raise ValueError("invalid_element_rules")
    matches = [
        item for item in elements if isinstance(item, dict) and item.get("element_id") == element_id
    ]
    if len(matches) != 1:
        raise ValueError("unknown_or_ambiguous_rule_element")
    return matches[0]


def _related_issues(
    crime_id: str,
    element_id: str,
    findings: list[dict[str, Any]],
    pending: list[dict[str, Any]],
    quote_ids: set[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    rule_ref = f"R-{crime_id}-{element_id}"
    unverified_effects: list[dict[str, Any]] = []
    for item in [*findings, *pending]:
        original = item.get("original_finding")
        origin = original if isinstance(original, dict) else item
        declared = item.get("affected_rule_refs", [])
        declared = declared if isinstance(declared, list) else []
        effects = item.get("related_effects", [])
        effects = effects if isinstance(effects, list) else []
        matching = [
            effect
            for effect in effects
            if isinstance(effect, dict) and effect.get("rule_ref") == rule_ref
        ]
        if origin.get("rule_ref") != rule_ref and rule_ref not in declared and not matching:
            continue
        witnesses = [
            witness
            for effect in matching
            for witness in (
                effect["source_witness_ids"]
                if isinstance(effect.get("source_witness_ids"), list)
                else []
            )
            if isinstance(witness, str)
        ]
        unverified_effects.append(
            {
                "target_rule_ref": rule_ref,
                "candidate_id": item.get("candidate_id"),
                "finding_id": item.get("finding_id"),
                "reason": "issue_element_relation_not_reviewed",
                "source_witness_status": "available"
                if any(w in quote_ids for w in witnesses)
                else "unavailable",
                "association_status": "unverified",
            }
        )
    # Scoped source review proves an issue's factual support, not its legal effect.
    # No authenticated issue-to-element review is supplied by the current pipeline.
    return [], [], unverified_effects


def _all_requirements(compiled: dict[str, Any]) -> list[dict[str, Any]]:
    result = list(compiled.get("common_requirements", []))
    for branch in compiled.get("branches", []):
        result.extend(branch["requirements"])
        for group in branch["alternatives"]:
            for option in group["options"]:
                result.extend(option["requirements"])
    return result


def _expected_ids(compiled: dict[str, Any]) -> tuple[set[str], set[str], set[str]]:
    core_branches = compiled.get("branches", [])
    branches = {item["id"] for item in core_branches}
    requirements = {item["id"] for item in _all_requirements(compiled)}
    options = {
        option["id"]
        for branch in core_branches
        for group in branch["alternatives"]
        for option in group["options"]
    }
    return branches, requirements, options


def _fact_quote_ids(fact: dict[str, Any]) -> set[str]:
    return {item["quote_id"] for item in fact["citations"]}


def _check_fact_refs(
    raw_ids: Any,
    raw_quote_ids: Any,
    *,
    facts: dict[str, dict[str, Any]],
    fact_ids: set[str],
    require_source: bool,
) -> tuple[list[str], list[str]]:
    if (
        not isinstance(raw_ids, list)
        or not isinstance(raw_quote_ids, list)
        or any(not isinstance(item, str) or item not in fact_ids for item in raw_ids)
        or len(raw_ids) != len(set(raw_ids))
    ):
        raise ValueError("invalid_semantic_fact_reference")
    permitted_quotes = (
        set().union(*(_fact_quote_ids(facts[item]) for item in raw_ids)) if raw_ids else set()
    )
    if any(
        not isinstance(item, str) or item not in permitted_quotes for item in raw_quote_ids
    ) or len(raw_quote_ids) != len(set(raw_quote_ids)):
        raise ValueError("invalid_semantic_quote_reference")
    if require_source and (not raw_ids or not raw_quote_ids):
        raise ValueError("semantic_state_missing_source")
    return list(raw_ids), list(raw_quote_ids)


def _validate_model_result(
    raw: Any,
    *,
    element_id: str,
    facts: dict[str, dict[str, Any]],
    compiled: dict[str, Any],
) -> dict[str, Any]:
    if not isinstance(raw, dict) or raw.get("element_id") != element_id:
        raise ValueError("element_id_mismatch")
    selected_fact_ids = set(facts)
    legacy_ids = {item["reference_id"] for item in compiled.get("evidence_catalog", [])}
    branch_ids, requirement_ids, option_ids = _expected_ids(compiled)
    all_reference_ids = legacy_ids | branch_ids | requirement_ids | option_ids

    links = raw.get("fact_links")
    if not isinstance(links, list):
        raise ValueError("invalid_fact_links")
    checked_links = []
    seen_facts = set()
    for link in links:
        if not isinstance(link, dict):
            raise ValueError("invalid_fact_link")
        fact_id = link.get("fact_id")
        relation = link.get("relation")
        reference_ids = link.get("reference_ids")
        if (
            not isinstance(fact_id, str)
            or fact_id not in selected_fact_ids
            or fact_id in seen_facts
            or relation not in _LINK_RELATIONS
            or not isinstance(reference_ids, list)
            or any(
                not isinstance(item, str) or item not in all_reference_ids for item in reference_ids
            )
            or len(reference_ids) != len(set(reference_ids))
        ):
            raise ValueError("invalid_fact_link")
        fact_ids, quote_ids = _check_fact_refs(
            [fact_id],
            link.get("quote_ids"),
            facts=facts,
            fact_ids=selected_fact_ids,
            require_source=relation in {"supports", "contradicts"},
        )
        if relation != "unrelated" and not reference_ids:
            raise ValueError("fact_link_missing_rule_reference")
        seen_facts.add(fact_id)
        checked_links.append(
            {
                "fact_id": fact_id,
                "relation": relation,
                "reference_ids": list(reference_ids),
                "quote_ids": quote_ids,
            }
        )

    branch_states = raw.get("branch_states")
    requirement_states = raw.get("requirement_states")
    if not all(isinstance(value, list) for value in (branch_states, requirement_states)):
        raise ValueError("invalid_rule_state_lists")
    checked_branches = {}
    for state in branch_states:
        if not isinstance(state, dict):
            raise ValueError("invalid_branch_state")
        branch_id = state.get("branch_id")
        trigger_status = state.get("trigger_status")
        if (
            branch_id not in branch_ids
            or branch_id in checked_branches
            or trigger_status not in _TRIGGER_STATES
        ):
            raise ValueError("invalid_branch_state")
        fact_ids, quote_ids = _check_fact_refs(
            state.get("fact_ids"),
            state.get("quote_ids"),
            facts=facts,
            fact_ids=selected_fact_ids,
            require_source=trigger_status in {"triggered", "not_triggered"},
        )
        checked_branches[branch_id] = {
            "trigger_status": trigger_status,
            "fact_ids": fact_ids,
            "quote_ids": quote_ids,
        }
    if set(checked_branches) != branch_ids:
        raise ValueError("incomplete_branch_states")

    checked_requirements = {}
    for state in requirement_states:
        if not isinstance(state, dict):
            raise ValueError("invalid_requirement_state")
        requirement_id = state.get("requirement_id")
        status = state.get("status")
        if (
            requirement_id not in requirement_ids
            or requirement_id in checked_requirements
            or status not in _OBLIGATION_STATES
        ):
            raise ValueError("invalid_requirement_state")
        fact_ids, quote_ids = _check_fact_refs(
            state.get("fact_ids"),
            state.get("quote_ids"),
            facts=facts,
            fact_ids=selected_fact_ids,
            require_source=status in {"supported", "missing", "conflicting"},
        )
        checked_requirements[requirement_id] = {
            "status": status,
            "fact_ids": fact_ids,
            "quote_ids": quote_ids,
        }
    if set(checked_requirements) != requirement_ids:
        raise ValueError("incomplete_requirement_states")

    return {
        "fact_links": checked_links,
        "branch_states": checked_branches,
        "requirement_states": checked_requirements,
    }


def _display_advisories(compiled: dict[str, Any]) -> list[dict[str, Any]]:
    """Keep optional references visible without asking the model to assess them."""
    status = (
        "reference_not_assessed"
        if compiled.get("status") == "reviewable"
        else "unreviewed_reference"
    )
    return [
        {
            **branch,
            "status": status,
            "trigger_status": "not_assessed",
            "fact_ids": [],
            "quote_ids": [],
            "non_blocking": True,
        }
        for branch in compiled.get("advisory_branches", [])
    ]


def _applicability_status(compiled: dict[str, Any], branches: list[dict[str, Any]]) -> str:
    if compiled.get("common_requirements") or any(
        branch.get("trigger_status") == "triggered" for branch in branches
    ):
        return "applicable"
    if (
        compiled.get("branches_exhaustive") is True
        and branches
        and all(branch.get("trigger_status") == "not_triggered" for branch in branches)
    ):
        return "not_applicable"
    return "uncertain"


def _aggregate_requirements(
    requirements: list[dict[str, Any]], states: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    child_states = [states[item["id"]] for item in requirements]
    statuses = [item["status"] for item in child_states]
    if not statuses:
        status = "unknown"
    elif all(item == "supported" for item in statuses):
        status = "supported"
    elif "missing" in statuses:
        status = "missing"
    elif "conflicting" in statuses:
        status = "conflicting"
    else:
        status = "unknown"
    return {
        "status": status,
        "requirements": [
            {**requirement, **states[requirement["id"]]} for requirement in requirements
        ],
        "fact_ids": list(
            dict.fromkeys(fact_id for item in child_states for fact_id in item["fact_ids"])
        ),
        "quote_ids": list(
            dict.fromkeys(quote_id for item in child_states for quote_id in item["quote_ids"])
        ),
    }


def _aggregate_group(
    group: dict[str, Any], requirement_states: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    option_states = {
        option["id"]: {
            **_aggregate_requirements(option["requirements"], requirement_states),
            "statement": option["statement"],
            "source_quote": option["source_quote"],
        }
        for option in group["options"]
    }
    statuses = [option_states[item["id"]]["status"] for item in group["options"]]
    if group["mode"] == "any":
        if "supported" in statuses:
            status = "supported"
        elif all(item == "missing" for item in statuses):
            status = "missing"
        elif any(item == "conflicting" for item in statuses):
            status = "conflicting"
        else:
            status = "unknown"
    elif all(item == "supported" for item in statuses):
        status = "supported"
    elif "missing" in statuses:
        status = "missing"
    elif "conflicting" in statuses:
        status = "conflicting"
    else:
        status = "unknown"
    related = [option_states[item["id"]] for item in group["options"]]
    return {
        "id": group["id"],
        "kind": "alternative_group",
        "mode": group["mode"],
        "statement": "／".join(option["statement"] for option in group["options"]),
        "source_quotes": list(dict.fromkeys(option["source_quote"] for option in group["options"])),
        "status": status,
        "option_states": {item["id"]: option_states[item["id"]] for item in group["options"]},
        "fact_ids": list(
            dict.fromkeys(fact_id for state in related for fact_id in state["fact_ids"])
        ),
        "quote_ids": list(
            dict.fromkeys(quote_id for state in related for quote_id in state["quote_ids"])
        ),
    }


def _aggregate_rule(
    compiled: dict[str, Any], model_result: dict[str, Any]
) -> tuple[str | None, list[dict[str, Any]], list[dict[str, Any]]]:
    if compiled.get("status") != "reviewable":
        return None, [], []
    branch_states = model_result["branch_states"]
    requirement_states = model_result["requirement_states"]
    obligations = []
    uncertainties = []

    def add_requirement(requirement: dict[str, Any]) -> None:
        state = requirement_states[requirement["id"]]
        obligation = {**requirement, **state}
        obligations.append(obligation)
        if state["status"] == "unknown":
            uncertainties.append(
                {
                    "question_id": requirement["id"],
                    "kind": "necessary_requirement",
                    "statement": requirement["statement"],
                    "fact_ids": state["fact_ids"],
                    "quote_ids": state["quote_ids"],
                    "jev_eligible": True,
                }
            )

    for requirement in compiled["common_requirements"]:
        add_requirement(requirement)
    for branch in compiled["branches"]:
        branch_state = branch_states[branch["id"]]
        trigger_status = branch_state["trigger_status"]
        if trigger_status == "unknown":
            uncertainties.append(
                {
                    "question_id": branch["trigger"]["id"],
                    "kind": "branch_trigger",
                    "statement": branch["trigger"]["statement"],
                    "rule_quote": branch["trigger"]["source_quote"],
                    "fact_ids": branch_state["fact_ids"],
                    "quote_ids": branch_state["quote_ids"],
                    "jev_eligible": True,
                }
            )
            continue
        if trigger_status == "not_triggered":
            continue
        for requirement in branch["requirements"]:
            add_requirement(requirement)
        for group in branch["alternatives"]:
            aggregate = _aggregate_group(group, requirement_states)
            obligations.append(aggregate)
            if aggregate["status"] == "unknown":
                uncertainties.append(
                    {
                        "question_id": group["id"],
                        "kind": "alternative_group",
                        "statement": "／".join(option["statement"] for option in group["options"]),
                        "fact_ids": aggregate["fact_ids"],
                        "quote_ids": aggregate["quote_ids"],
                        "jev_eligible": True,
                    }
                )

    if compiled.get("branches_exhaustive") is not True:
        uncertainties.append(
            {
                "question_id": "branch-inventory",
                "kind": "rule_branch_inventory",
                "statement": "规则分支目录未由人工声明为穷尽，不能据已列分支聚合整个要件",
                "fact_ids": [],
                "quote_ids": [],
                "jev_eligible": False,
            }
        )
    statuses = [item["status"] for item in obligations]
    if (
        compiled.get("branches_exhaustive") is True
        and not compiled["common_requirements"]
        and compiled["branches"]
        and all(
            branch_states[branch["id"]]["trigger_status"] == "not_triggered"
            for branch in compiled["branches"]
        )
    ):
        return "not_applicable", obligations, uncertainties
    if uncertainties or not statuses:
        return None, obligations, uncertainties
    if all(status == "supported" for status in statuses):
        return "covered", obligations, uncertainties
    if all(status == "missing" for status in statuses):
        return "missing", obligations, uncertainties
    if any(status in {"missing", "conflicting"} for status in statuses):
        return "partial", obligations, uncertainties
    return None, obligations, uncertainties


def _backfill_basis(fact_ids: list[str], facts: dict[str, dict[str, Any]]) -> list[dict[str, str]]:
    result = []
    seen = set()
    for fact_id in fact_ids:
        for citation in facts[fact_id]["citations"]:
            key = (citation["material_id"], citation["quoted_text"])
            if key not in seen:
                seen.add(key)
                result.append(
                    {
                        "material_id": citation["material_id"],
                        "quote": citation["quoted_text"],
                    }
                )
    return result


def _semantic_links(
    model_result: dict[str, Any], facts: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    result = []
    for link in model_result["fact_links"]:
        fact = facts[link["fact_id"]]
        citations = [
            citation for citation in fact["citations"] if citation["quote_id"] in link["quote_ids"]
        ]
        result.append(
            {
                **link,
                "claim": fact["claim"],
                "citations": [
                    {
                        "quote_id": citation["quote_id"],
                        "material_id": citation["material_id"],
                        "quote": citation["quoted_text"],
                        "source_match_status": "verbatim",
                        "semantic_status": "unverified",
                    }
                    for citation in citations
                ],
            }
        )
    return result


def _render_note(
    *,
    all_findings: list[dict[str, Any]],
    all_pending: list[dict[str, Any]],
    findings: list[dict[str, Any]],
    pending: list[dict[str, Any]],
    facts: dict[str, dict[str, Any]],
    model_result: dict[str, Any] | None,
    aggregation: dict[str, Any],
) -> tuple[str, list[dict[str, str]]]:
    if all(
        isinstance(item.get("finding_id"), str) and item["finding_id"] for item in all_findings
    ) and all(
        isinstance(item.get("candidate_id"), str) and item["candidate_id"] for item in all_pending
    ):
        inventory = result_inventory_note(all_findings, all_pending)
    else:
        inventory = "全案问题目录未通过ID核验；本项关联结果按代码可验证范围单列"
    all_fact_ids = list(facts)
    basis = _backfill_basis(all_fact_ids, facts)
    fact_lines = []
    links_by_fact = {item["fact_id"]: item for item in (model_result or {}).get("fact_links", [])}
    for fact_id, fact in facts.items():
        link = links_by_fact.get(fact_id)
        relation = link["relation"] if link else "未关联"
        citation_text = "；".join(
            f"{citation['material_id']}「{citation['quoted_text']}」"
            for citation in fact["citations"]
        )
        targets = "、".join(link["reference_ids"]) if link else ""
        fact_lines.append(
            f"{fact_id}：{fact['claim']}（语义关系：{relation}"
            + (f"；规则线索：{targets}" if targets else "")
            + f"；原文：{citation_text}）"
        )
    related_findings = [item["finding_id"] for item in aggregation["related_findings"]]
    related_pending = [item["candidate_id"] for item in aggregation["related_pending"]]
    lines = [
        inventory,
        "事实与原文："
        + ("；".join(fact_lines) if fact_lines else "本要件未取得可用的fact_registry事实"),
        "规则状态：" + aggregation["rule_status"] + "；" + aggregation["reason"],
        "证据映射：" + aggregation["evidence_map_status"] + "；仅为规则表线索，不表示必要性已审核",
        "本要件已审核关联问题："
        + ("、".join(related_findings) or "无")
        + "；已审核关联待核："
        + ("、".join(related_pending) or "无"),
    ]
    if aggregation.get("unverified_effects"):
        lines.append(
            "待核提议关联（不作为覆盖影响）："
            + "；".join(
                f"{item.get('finding_id') or item.get('candidate_id')}→{item['target_rule_ref']}（{item['reason']}）"
                for item in aggregation["unverified_effects"]
            )
        )
    if aggregation["obligations"]:
        lines.append(
            "已编译要求状态："
            + "；".join(f"{item['id']}={item['status']}" for item in aggregation["obligations"])
        )
    if aggregation.get("advisory_branches"):
        lines.append(
            "非阻断参考路径（可选、从宽、加重或解释因素；不构成必要覆盖义务）："
            + "；".join(
                f"{item['id']}={item['status']}" for item in aggregation["advisory_branches"]
            )
        )
    if aggregation.get("advisory_status") == "invalid_reference":
        lines.append("可选参考路径目录异常，已隔离，不影响核心必要项聚合")
    if aggregation["coverage_state"] == "unverified":
        lines.append("最终覆盖状态：未核验；法律规则必要性未获人工批准，不自动判为缺口或已覆盖")
    elif aggregation["coverage_state"] == "aggregated":
        lines.append(f"规则状态聚合：{aggregation['verdict']}；结果尚待法律人工批准")
    if aggregation["human_review_required"]:
        lines.append("人工核验：待具备依据的人员确认规则版本、必要性、分支及最终法律判断")
    return "。".join(lines) + "。", basis


def _call_with_budgets(model_chat: Callable[..., Any], user: str, remaining_seconds: float) -> Any:
    options = {
        "deadline_seconds": min(PER_ELEMENT_BUDGET_SECONDS, remaining_seconds),
        "max_input_chars": MAX_ELEMENT_INPUT_CHARS,
        "max_output_chars": 65_536,
        "max_tokens": AUDITOR_MAX_TOKENS,
        "max_attempts": 1,
    }
    try:
        parameters = inspect.signature(model_chat).parameters.values()
    except (TypeError, ValueError):
        parameters = ()
    accepts_kwargs = any(item.kind == inspect.Parameter.VAR_KEYWORD for item in parameters)
    accepted = {item.name for item in parameters}
    kwargs = {key: value for key, value in options.items() if accepts_kwargs or key in accepted}
    return model_chat("auditor", SYSTEM, user, **kwargs)


def _review_event(
    item: CoverageItemReview, calls: int, aggregation: dict[str, Any]
) -> dict[str, Any]:
    return {
        "stage": "auditor",
        "mode": "coverage_review",
        "payload": {
            "element_id": item.element_id,
            "status": item.status,
            "performed": item.status == "success",
            "calls": calls,
            "error": item.error,
            "coverage_state": aggregation.get("coverage_state", "unverified"),
            "rule_status": aggregation.get("rule_status", "invalid"),
            "evidence_map_status": aggregation.get("evidence_map_status", "unavailable"),
            "human_review_required": aggregation.get("human_review_required", True),
            "basis": item.evidence_basis,
        },
    }


def review(
    coverage: list[dict[str, Any]],
    materials: list[dict[str, Any]],
    rules: dict[str, Any],
    crime_id: str,
    final_findings: list[Any],
    pending: list[dict[str, Any]],
    chat_fn: Callable[..., Any] | None = None,
    router: Any = None,
    issue_links: list[dict] | None = None,
    *,
    fact_registry: dict[str, Any] | None = None,
    deadline_seconds: float | None = None,
) -> CoverageReviewResult:
    """Review drafts and return one code-aggregated state per element.

    The router argument remains accepted for callers migrating from the prior API.
    Fact IDs already scope the Builder's packet, so this pass does not spend another
    routing call or treat global result IDs as element-related evidence.
    """
    del router
    stage_started = time.monotonic()
    stage_budget = (
        max(0.0, deadline_seconds)
        if isinstance(deadline_seconds, (int, float))
        else default_deadline_seconds(len(coverage))
    )
    originals = [_plain(item) for item in coverage]
    if not originals:
        return CoverageReviewResult(
            coverage=[],
            reviews=[],
            performed=True,
            state="complete",
            aggregation={},
            semantic_uncertainties=[],
        )

    result_coverage = copy.deepcopy(originals)
    item_ids = [item.get("element_id") for item in originals]
    if any(not isinstance(item_id, str) or not item_id for item_id in item_ids) or len(
        item_ids
    ) != len(set(item_ids)):
        return _failed_result(result_coverage, "invalid_coverage_ids")

    try:
        normalized_rules = _plain(rules)
        normalized_findings = [_plain(item) for item in final_findings]
        normalized_pending = [_plain(item) for item in pending]
    except Exception:
        return _failed_result(result_coverage, "result_snapshot_unavailable")
    try:
        snapshot = FinalResultSnapshot.build(normalized_findings, normalized_pending, issue_links)
        snapshot_context = snapshot.context()
    except Exception:
        snapshot_context = {"result_catalog": {"scope": "unavailable", "sha256": ""}}
        snapshot_error = "result_snapshot_unavailable"
    else:
        normalized_findings = snapshot_context["all_final_findings"]
        normalized_pending = snapshot_context["all_pending"]
        snapshot_error = ""

    materials_by_id, invalid_material_ids = _material_inventory(materials)
    facts_by_id, quotes_by_id, registry_errors = _validated_registry(
        fact_registry, materials_by_id, invalid_material_ids
    )
    if chat_fn is None:
        from .llm import chat as model_chat
    else:
        model_chat = chat_fn

    reviews: list[CoverageItemReview] = []
    aggregations: dict[str, dict[str, Any]] = {}
    contexts: dict[str, dict[str, Any]] = {}
    uncertainties: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    total_calls = 0
    provider = model = ""
    errors: list[str] = []

    for output_item in result_coverage:
        element_id = output_item["element_id"]
        aggregation: dict[str, Any] = {}
        related_findings: list[dict[str, Any]] = []
        related_pending: list[dict[str, Any]] = []
        selected_facts: dict[str, dict[str, Any]] = {}
        prior_verdict = output_item.get("verdict")
        if prior_verdict is not None:
            output_item["previous_value"] = prior_verdict
        output_item["verdict"] = None
        output_item["review_status"] = "draft"
        output_item["coverage_state"] = "unverified"
        output_item["human_approval"] = {"status": "pending", "required": True}

        calls = 0
        model_result = None
        try:
            element = _element_rule(normalized_rules, crime_id, element_id)
            compiled = compile_coverage_rule(crime_id, element)
            related_findings, related_pending, unverified_effects = _related_issues(
                crime_id,
                element_id,
                normalized_findings,
                normalized_pending,
                set(quotes_by_id),
            )
            if snapshot_error:
                local_snapshot_error = snapshot_error
            else:
                local_snapshot_error = ""

            raw_fact_ids = output_item.get("review_scope_fact_ids", output_item.get("fact_ids"))
            if not isinstance(raw_fact_ids, list) or any(
                not isinstance(item, str) or not item for item in raw_fact_ids
            ):
                raw_fact_ids = []
                fact_scope_error = "builder_fact_ids_missing"
            elif len(raw_fact_ids) != len(set(raw_fact_ids)):
                fact_scope_error = "duplicate_builder_fact_ids"
            else:
                fact_scope_error = ""
            selected_facts: dict[str, dict[str, Any]] = {}
            for fact_id in raw_fact_ids:
                if fact_id in registry_errors:
                    fact_scope_error = registry_errors[fact_id]
                    break
                fact = facts_by_id.get(fact_id)
                if fact is None:
                    fact_scope_error = "builder_fact_id_not_in_registry"
                    break
                selected_facts[fact_id] = fact

            aggregation = {
                "element_id": element_id,
                "rule_ref": f"R-{crime_id}-{element_id}",
                "rule_status": compiled["status"],
                "rule_review_status": compiled["review_status"],
                "rule_reason": compiled["reason"],
                "advisory_status": compiled.get("advisory_status", "unavailable"),
                "advisory_reason": compiled.get("advisory_reason", ""),
                "law_version": compiled["law_version"],
                "branches_exhaustive": compiled.get("branches_exhaustive"),
                "source_refs": compiled["source_refs"],
                "evidence_map_status": "available_unreviewed"
                if compiled["evidence_catalog"]
                else "unavailable",
                "evidence_catalog": compiled["evidence_catalog"],
                "facts": [copy.deepcopy(item) for item in selected_facts.values()],
                "fact_links": [],
                "branches": [],
                "obligations": [],
                "related_findings": related_findings,
                "related_pending": related_pending,
                "unverified_effects": unverified_effects,
                "verdict": None,
                "coverage_state": "unverified",
                "human_review_required": True,
                "reason": compiled["reason"] or "semantic_coverage_aggregation_not_run",
                "input_error": fact_scope_error or local_snapshot_error,
            }
            context = {
                **copy.deepcopy(snapshot_context),
                "element_rule": element,
                "compiled_rule": compiled,
                "fact_registry": {
                    "schema_version": "builder.fact_registry.v1",
                    "facts": [copy.deepcopy(item) for item in selected_facts.values()],
                },
                "related_finding_ids": [item["finding_id"] for item in related_findings],
                "related_pending_ids": [item["candidate_id"] for item in related_pending],
            }
            contexts[element_id] = context

            if fact_scope_error:
                raise ValueError(fact_scope_error)
            if not selected_facts:
                raise ValueError("no_registered_facts_for_semantic_review")
            if len(selected_facts) > MAX_ELEMENT_FACTS:
                raise ValueError("element_fact_budget_exceeded")
            if compiled["status"] == "invalid":
                raise ValueError(compiled["reason"])
            if local_snapshot_error:
                raise ValueError(local_snapshot_error)

            # Legacy prose remains a non-authoritative evidence map. Only explicitly
            # human-reviewed metadata can contribute mandatory obligations.
            semantic_rule = {
                **compiled,
                "advisory_branches": [],
            }
            if compiled["status"] != "reviewable":
                semantic_rule.update(
                    branches=[],
                    common_requirements=[],
                )
            expected_branches, expected_requirements, _ = _expected_ids(semantic_rule)
            user_object = {
                "element_id": element_id,
                "rule_status": compiled["status"],
                "law_version": compiled["law_version"],
                "source_refs": compiled["source_refs"],
                "evidence_catalog": compiled["evidence_catalog"],
                "branches": semantic_rule["branches"],
                "common_requirements": (semantic_rule["common_requirements"]),
                "facts": [copy.deepcopy(item) for item in selected_facts.values()],
                "response_ids": {
                    "branch_ids": sorted(expected_branches),
                    "requirement_ids": sorted(expected_requirements),
                },
            }
            user = json.dumps(user_object, ensure_ascii=False, separators=(",", ":"))
            if len(user) > MAX_ELEMENT_INPUT_CHARS:
                raise ValueError("element_input_budget_exceeded")
            remaining_seconds = stage_budget - (time.monotonic() - stage_started)
            if remaining_seconds <= 0:
                raise ValueError("coverage_stage_deadline_exceeded")

            total_calls += 1
            calls += 1
            reply = _call_with_budgets(model_chat, user, remaining_seconds)
            if getattr(reply, "mock", True):
                raise ValueError("mock_response_rejected")
            provider = provider or str(getattr(reply, "provider", ""))
            model = model or str(getattr(reply, "model", ""))
            content = getattr(reply, "content", None)
            if not isinstance(content, str) or len(content) > MAX_ELEMENT_OUTPUT_CHARS:
                raise ValueError("element_output_budget_exceeded")
            response = _json_object(content)
            if set(response) - {"element_id", "fact_links", "branch_states", "requirement_states"}:
                raise ValueError("unexpected_semantic_output_fields")
            model_result = _validate_model_result(
                response,
                element_id=element_id,
                facts=selected_facts,
                compiled=semantic_rule,
            )
            aggregation["fact_links"] = _semantic_links(model_result, selected_facts)
            aggregation["branches"] = [
                {
                    **branch,
                    **model_result["branch_states"][branch["id"]],
                }
                for branch in semantic_rule["branches"]
            ]
            aggregation["advisory_branches"] = _display_advisories(compiled)
            verdict, obligations, local_uncertainties = _aggregate_rule(compiled, model_result)
            if local_snapshot_error:
                verdict = None
            aggregation["obligations"] = obligations
            aggregation["verdict"] = verdict
            aggregation["coverage_state"] = "aggregated" if verdict else "unverified"
            aggregation["reason"] = (
                "result_snapshot_unavailable"
                if local_snapshot_error
                else "explicit_human_reviewed_rule_aggregated"
                if verdict
                else (
                    "human_rule_review_missing"
                    if compiled["status"] != "reviewable"
                    else "semantic_obligations_unresolved"
                )
            )
            aggregation["input_error"] = local_snapshot_error
            coverage_requirements = {
                "schema_version": compiled["schema_version"],
                "rule_status": compiled["status"],
                "review_status": compiled["review_status"],
                "review_provenance": compiled.get("review_provenance", {}),
                "law_version": compiled["law_version"],
                "branches_exhaustive": compiled.get("branches_exhaustive"),
                "source_refs": compiled["source_refs"],
                "whole_element_applicability": (
                    "not_applicable" if verdict == "not_applicable" else "undetermined"
                ),
                "branches": aggregation["branches"],
                "advisory_branches": aggregation["advisory_branches"],
                "advisory_status": aggregation["advisory_status"],
                "advisory_reason": aggregation["advisory_reason"],
                "aggregation_status": "complete" if verdict else "incomplete",
                "complete": verdict is not None,
                "checks": obligations,
            }
            aggregation["coverage_requirements"] = coverage_requirements
            output_item["verdict"] = verdict
            output_item["coverage_state"] = aggregation["coverage_state"]
            output_item["review_status"] = "semantic_review_complete"
            output_item["review_rule_status"] = compiled["status"]
            for uncertainty in local_uncertainties:
                uncertainties.append({"element_id": element_id, **uncertainty})
            if compiled["status"] != "reviewable":
                uncertainties.append(
                    {
                        "element_id": element_id,
                        "question_id": "rule-review",
                        "kind": "rule_necessity",
                        "statement": "规则的法源版本、分支触发与必要性尚无人工审核记录",
                        "fact_ids": [],
                        "quote_ids": [],
                        "jev_eligible": False,
                    }
                )
            note, evidence_basis = _render_note(
                all_findings=normalized_findings,
                all_pending=normalized_pending,
                findings=related_findings,
                pending=related_pending,
                facts=selected_facts,
                model_result=model_result,
                aggregation=aggregation,
            )
            review_item = CoverageItemReview(
                element_id=element_id,
                status="success",
                note=note,
                applicability_advice={
                    "status": _applicability_status(compiled, aggregation["branches"])
                    if compiled["status"] == "reviewable"
                    else "uncertain",
                    "branches": aggregation["branches"],
                    "advisory_branches": aggregation["advisory_branches"],
                    "human_review_required": True,
                },
                coverage_advice={
                    "recommendation": "retain" if verdict else "uncertain",
                    "reason": aggregation["reason"],
                    "basis": aggregation["fact_links"],
                    "requirements": coverage_requirements,
                },
                evidence_basis=evidence_basis,
            )
            output_item["note"] = note
            reviews.append(review_item)
            aggregations[element_id] = aggregation
            events.append(_review_event(review_item, calls, aggregation))
        except Exception as exc:
            error = (
                str(exc) if isinstance(exc, ValueError) else f"review_failed:{type(exc).__name__}"
            )
            errors.append(f"{element_id}:{error}")
            related_findings = aggregation.get("related_findings", related_findings)
            related_pending = aggregation.get("related_pending", related_pending)
            selected_facts = aggregation.get("facts", selected_facts)
            if isinstance(selected_facts, list):
                selected_facts = {
                    item["fact_id"]: item
                    for item in selected_facts
                    if isinstance(item, dict) and "fact_id" in item
                }
            failed_aggregation = {
                "element_id": element_id,
                "rule_ref": f"R-{crime_id}-{element_id}",
                "rule_status": aggregation.get("rule_status", "invalid"),
                "rule_review_status": aggregation.get("rule_review_status", "unverified"),
                "law_version": aggregation.get("law_version", ""),
                "source_refs": aggregation.get("source_refs", []),
                "evidence_map_status": aggregation.get("evidence_map_status", "unavailable"),
                "evidence_catalog": aggregation.get("evidence_catalog", []),
                "facts": list(selected_facts.values()) if isinstance(selected_facts, dict) else [],
                "fact_links": [],
                "branches": [],
                "obligations": [],
                "related_findings": related_findings,
                "related_pending": related_pending,
                "unverified_effects": aggregation.get("unverified_effects", []),
                "verdict": None,
                "coverage_state": "unverified",
                "human_review_required": True,
                "reason": error,
                "input_error": error,
            }
            aggregations[element_id] = failed_aggregation
            if error == "result_snapshot_unavailable":
                note, evidence_basis = (
                    _SAFE_NOTE + "最终问题快照无法验证，覆盖聚合已阻断。",
                    [],
                )
            else:
                note, evidence_basis = _render_note(
                    all_findings=normalized_findings,
                    all_pending=normalized_pending,
                    findings=related_findings,
                    pending=related_pending,
                    facts=selected_facts if isinstance(selected_facts, dict) else {},
                    model_result=None,
                    aggregation=failed_aggregation,
                )
            review_item = CoverageItemReview(
                element_id=element_id,
                status="failed",
                note=note + "语义核对未完成：" + error + "；覆盖状态未核验",
                evidence_basis=evidence_basis,
                error=error,
            )
            output_item["note"] = review_item.note
            output_item["review_status"] = "incomplete"
            reviews.append(review_item)
            events.append(_review_event(review_item, calls, failed_aggregation))

    for element_id, aggregation in aggregations.items():
        if aggregation.get("coverage_state") != "aggregated" or aggregation.get("verdict") is None:
            continue
        # The algorithm has completed, but a legal decision still requires a human.
        matching = next(item for item in result_coverage if item["element_id"] == element_id)
        matching["human_approval"] = {"status": "pending", "required": True}

    if errors:
        state = "incomplete"
    elif all(item.get("coverage_state") == "aggregated" for item in result_coverage):
        state = "complete"
    else:
        state = "unverified"
    performed = all(item.status == "success" for item in reviews)
    return CoverageReviewResult(
        coverage=result_coverage,
        reviews=reviews,
        performed=performed,
        calls=total_calls,
        provider=provider,
        model=model,
        error=";".join(errors),
        events=events,
        contexts=contexts,
        routing_events=[],
        state=state,
        aggregation=aggregations,
        semantic_uncertainties=uncertainties,
        human_approval_required=True,
    )


def _failed_result(coverage: list[dict[str, Any]], error: str) -> CoverageReviewResult:
    reviews = []
    events = []
    aggregation = {}
    for item in coverage:
        element_id = str(item.get("element_id", ""))
        previous = item.get("verdict")
        if previous is not None:
            item["previous_value"] = previous
        item["verdict"] = None
        item["coverage_state"] = "unverified"
        item["review_status"] = "incomplete"
        item["human_approval"] = {"status": "pending", "required": True}
        item["note"] = _SAFE_NOTE
        review_item = CoverageItemReview(
            element_id=element_id,
            status="failed",
            note=_SAFE_NOTE,
            error=error,
        )
        reviews.append(review_item)
        aggregation[element_id] = {
            "element_id": element_id,
            "rule_status": "invalid",
            "evidence_map_status": "unavailable",
            "verdict": None,
            "coverage_state": "unverified",
            "human_review_required": True,
            "reason": error,
        }
        events.append(_review_event(review_item, 0, aggregation[element_id]))
    return CoverageReviewResult(
        coverage=coverage,
        reviews=reviews,
        performed=False,
        error=error,
        events=events,
        state="incomplete",
        aggregation=aggregation,
        semantic_uncertainties=[],
        human_approval_required=True,
    )
