"""Compile reviewable coverage metadata without interpreting legacy rule prose."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

SCHEMA_VERSION = "coverage_rule.v1"
_ADVISORY_KINDS = {"optional", "leniency", "aggravation", "interpretive"}


def _plain(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return _plain(value.model_dump(mode="json"))
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _source_strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, Mapping):
        return [text for child in value.values() for text in _source_strings(child)]
    if isinstance(value, list):
        return [text for child in value for text in _source_strings(child)]
    return []


def _legacy_evidence_catalog(element: dict[str, Any]) -> list[dict[str, Any]]:
    """Expose historical hints for fact association; never mark them necessary."""
    result: list[dict[str, Any]] = []
    required = element.get("required_evidence", [])
    if isinstance(required, list):
        for index, item in enumerate(required):
            if isinstance(item, Mapping):
                evidence_type = item.get("type", "")
                description = item.get("desc", "")
            elif isinstance(item, str):
                evidence_type = ""
                description = item
            else:
                continue
            result.append(
                {
                    "reference_id": f"legacy-evidence-{index}",
                    "kind": "evidence_hint",
                    "evidence_type": evidence_type if isinstance(evidence_type, str) else "",
                    "statement": description if isinstance(description, str) else "",
                    "necessity_status": "unreviewed",
                    "source_status": "catalog_text_only",
                }
            )
    checks = element.get("checks", [])
    if isinstance(checks, list):
        for index, item in enumerate(checks):
            if isinstance(item, str) and item.strip():
                result.append(
                    {
                        "reference_id": f"legacy-check-{index}",
                        "kind": "check_hint",
                        "evidence_type": "",
                        "statement": item,
                        "necessity_status": "unreviewed",
                        "source_status": "catalog_text_only",
                    }
                )
    return result


def _invalid(element_id: str, reason: str, catalog: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "element_id": element_id,
        "status": "invalid",
        "review_status": "unverified",
        "human_review_required": True,
        "reason": reason,
        "law_version": "",
        "branches_exhaustive": None,
        "source_refs": [],
        "review_provenance": {"status": "unverified", "reviewer": "", "reviewed_at": ""},
        "common_requirements": [],
        "branches": [],
        "advisory_branches": [],
        "advisory_status": "unavailable",
        "advisory_reason": "",
        "evidence_catalog": catalog,
    }


def _validate_requirement(
    raw: Any,
    *,
    seen_ids: set[str],
    source_strings: list[str],
) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    requirement_id = raw.get("id")
    kind = raw.get("kind")
    statement = raw.get("statement")
    source_quote = raw.get("source_quote")
    if (
        not isinstance(requirement_id, str)
        or not requirement_id.strip()
        or requirement_id in seen_ids
            or not isinstance(kind, str)
            or kind not in {"fact", "mandatory_form"}
        or not isinstance(statement, str)
        or not statement.strip()
        or not isinstance(source_quote, str)
        or not source_quote.strip()
        or not any(source_quote in source for source in source_strings)
    ):
        return None
    seen_ids.add(requirement_id)
    return {
        "id": requirement_id,
        "kind": kind,
        "statement": statement.strip(),
        "source_quote": source_quote,
    }


def _requirements(
    raw: Any,
    *,
    seen_ids: set[str],
    source_strings: list[str],
) -> list[dict[str, Any]] | None:
    if not isinstance(raw, list):
        return None
    result = []
    for item in raw:
        requirement = _validate_requirement(
            item, seen_ids=seen_ids, source_strings=source_strings
        )
        if requirement is None:
            return None
        result.append(requirement)
    return result


def _alternative_groups(
    raw: Any,
    *,
    seen_ids: set[str],
    source_strings: list[str],
) -> list[dict[str, Any]] | None:
    if not isinstance(raw, list):
        return None
    groups = []
    for group in raw:
        if not isinstance(group, Mapping):
            return None
        group_id = group.get("id")
        mode = group.get("mode")
        options = group.get("options")
        if (
            not isinstance(group_id, str)
            or not group_id.strip()
            or group_id in seen_ids
            or not isinstance(mode, str)
            or mode not in {"any", "all"}
            or not isinstance(options, list)
            or not options
        ):
            return None
        seen_ids.add(group_id)
        compiled_options = []
        for option in options:
            if not isinstance(option, Mapping):
                return None
            option_id = option.get("id")
            option_source = option.get("source_quote")
            option_statement = option.get("statement")
            if (
                not isinstance(option_id, str)
                or not option_id.strip()
                or option_id in seen_ids
                or not isinstance(option_source, str)
                or not option_source.strip()
                or not any(option_source in source for source in source_strings)
                or not isinstance(option_statement, str)
                or not option_statement.strip()
            ):
                return None
            seen_ids.add(option_id)
            option_requirements = _requirements(
                option.get("requirements"), seen_ids=seen_ids, source_strings=source_strings
            )
            if option_requirements is None or not option_requirements:
                return None
            compiled_options.append(
                {
                    "id": option_id,
                    "statement": option_statement.strip(),
                    "source_quote": option_source,
                    "requirements": option_requirements,
                }
            )
        groups.append({"id": group_id, "mode": mode, "options": compiled_options})
    return groups


def _branches(
    raw_branches: Any,
    *,
    seen_ids: set[str],
    source_strings: list[str],
    advisory: bool = False,
) -> list[dict[str, Any]] | None:
    if not isinstance(raw_branches, list):
        return None
    branches = []
    for branch in raw_branches:
        if not isinstance(branch, Mapping):
            return None
        branch_id = branch.get("id")
        trigger = branch.get("trigger")
        advisory_kind = branch.get("advisory_kind")
        if (
            not isinstance(branch_id, str)
            or not branch_id.strip()
            or branch_id in seen_ids
            or not isinstance(trigger, Mapping)
            or (
                advisory
                and (
                    not isinstance(advisory_kind, str)
                    or advisory_kind not in _ADVISORY_KINDS
                )
            )
            or (not advisory and advisory_kind is not None)
        ):
            return None
        seen_ids.add(branch_id)
        trigger_id = trigger.get("id", f"trigger:{branch_id}")
        trigger_statement = trigger.get("statement")
        trigger_quote = trigger.get("source_quote")
        if (
            not isinstance(trigger_id, str)
            or not trigger_id.strip()
            or trigger_id in seen_ids
            or not isinstance(trigger_statement, str)
            or not trigger_statement.strip()
            or not isinstance(trigger_quote, str)
            or not trigger_quote.strip()
            or not any(trigger_quote in source for source in source_strings)
        ):
            return None
        seen_ids.add(trigger_id)
        requirements = _requirements(
            branch.get("requirements", []),
            seen_ids=seen_ids,
            source_strings=source_strings,
        )
        alternatives = _alternative_groups(
            branch.get("alternatives", []), seen_ids=seen_ids, source_strings=source_strings
        )
        if requirements is None or alternatives is None:
            return None
        compiled = {
            "id": branch_id,
            "trigger": {
                "id": trigger_id,
                "statement": trigger_statement.strip(),
                "source_quote": trigger_quote,
            },
            "requirements": requirements,
            "alternatives": alternatives,
        }
        if advisory:
            compiled["advisory_kind"] = advisory_kind
        branches.append(compiled)
    return branches


def compile_coverage_rule(crime_id: str, element: dict[str, Any]) -> dict[str, Any]:
    """Compile explicit branch/necessity metadata; leave prose-only rules unreviewed.

    `required_evidence` and `checks` predate a structured necessity contract. They
    remain useful lookup hints, but only explicitly human-reviewed metadata can
    create aggregation obligations.
    """
    element = _plain(element)
    element_id = element.get("element_id", "")
    catalog = _legacy_evidence_catalog(element)
    raw = element.get("coverage_review")
    if raw is None:
        return {
            "schema_version": SCHEMA_VERSION,
            "element_id": element_id,
            "crime_id": crime_id,
            "status": "legacy_unreviewed",
            "review_status": "unverified",
            "human_review_required": True,
            "reason": "structured_coverage_rule_not_reviewed",
            "law_version": "",
            "branches_exhaustive": None,
            "source_refs": [],
            "review_provenance": {"status": "unverified", "reviewer": "", "reviewed_at": ""},
            "common_requirements": [],
            "branches": [],
            "advisory_branches": [],
            "advisory_status": "unavailable",
            "advisory_reason": "",
            "evidence_catalog": catalog,
        }
    if not isinstance(raw, Mapping) or raw.get("schema_version") != SCHEMA_VERSION:
        return _invalid(element_id, "invalid_coverage_rule_schema", catalog)

    rule_sources = _source_strings(
        {
            key: value
            for key, value in element.items()
            if key != "coverage_review"
        }
    )
    review = raw.get("review")
    law_version = raw.get("law_version")
    source_refs = raw.get("source_refs")
    if (
        not isinstance(law_version, str)
        or not law_version.strip()
        or not isinstance(raw.get("branches_exhaustive"), bool)
        or not isinstance(source_refs, list)
        or not source_refs
        or any(not isinstance(item, str) or not item.strip() for item in source_refs)
        or not isinstance(review, Mapping)
    ):
        return _invalid(element_id, "missing_rule_version_or_review_provenance", catalog)

    seen_ids: set[str] = set()
    common = _requirements(
        raw.get("common_requirements"), seen_ids=seen_ids, source_strings=rule_sources
    )
    raw_branches = raw.get("branches")
    if common is None or not isinstance(raw_branches, list):
        return _invalid(element_id, "invalid_common_requirements_or_branches", catalog)
    branches = _branches(
        raw_branches, seen_ids=seen_ids, source_strings=rule_sources
    )
    if branches is None:
        return _invalid(element_id, "invalid_rule_branch", catalog)
    raw_advisories = raw.get("advisory_branches", [])
    advisory_branches = _branches(
        raw_advisories,
        seen_ids=seen_ids,
        source_strings=rule_sources,
        advisory=True,
    )
    advisory_status = "available" if advisory_branches is not None else "invalid_reference"
    advisory_reason = "" if advisory_branches is not None else "invalid_advisory_branch"
    if advisory_branches is None:
        advisory_branches = []

    has_obligations = bool(common) or any(
        branch["requirements"]
        or any(option["requirements"] for group in branch["alternatives"] for option in group["options"])
        for branch in branches
    )
    if not has_obligations or (not raw_branches and not common):
        return _invalid(element_id, "rule_has_no_explicit_coverage_obligations", catalog)

    provenance_complete = (
        review.get("status") == "human_approved"
        and isinstance(review.get("reviewer"), str)
        and bool(review.get("reviewer", "").strip())
        and isinstance(review.get("reviewed_at"), str)
        and bool(review.get("reviewed_at", "").strip())
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "element_id": element_id,
        "crime_id": crime_id,
        "status": "reviewable" if provenance_complete else "legacy_unreviewed",
        "review_status": "human_approved" if provenance_complete else "unverified",
        "human_review_required": not provenance_complete,
        "reason": "" if provenance_complete else "human_rule_review_missing",
        "law_version": law_version.strip(),
        "branches_exhaustive": raw["branches_exhaustive"],
        "source_refs": list(dict.fromkeys(item.strip() for item in source_refs)),
        "review_provenance": {
            "status": "human_approved" if provenance_complete else "unverified",
            "reviewer": review.get("reviewer", ""),
            "reviewed_at": review.get("reviewed_at", ""),
        },
        "common_requirements": common,
        "branches": branches,
        "advisory_branches": advisory_branches,
        "advisory_status": advisory_status,
        "advisory_reason": advisory_reason,
        "evidence_catalog": catalog,
    }


def compile_rule_reference_catalog(crime_id: str, crime_rules: dict[str, Any]) -> dict[str, Any]:
    """Return exact element/procedure references without inferring element impact."""
    crime_rules = _plain(crime_rules)
    elements = crime_rules.get("elements", []) if isinstance(crime_rules, dict) else []
    element_refs = {
        f"R-{crime_id}-{element['element_id']}": {
            "kind": "element",
            "element_id": element["element_id"],
        }
        for element in elements
        if isinstance(element, dict) and isinstance(element.get("element_id"), str)
    }
    procedures = []
    for index, item in enumerate(crime_rules.get("procedure_checks", [])):
        if not isinstance(item, Mapping):
            continue
        source_ref = item.get("legal_basis")
        if not isinstance(source_ref, str) or not source_ref.strip():
            continue
        procedures.append(
            {
                "reference_id": f"procedure-source-{index}",
                "source_ref": source_ref.strip(),
                "check": item.get("check", ""),
                "consequence": item.get("consequence", ""),
                "legal_review_status": "unverified_reference",
                "affected_rule_refs": [],
            }
        )
    return {
        "crime_id": crime_id,
        "element_refs": element_refs,
        "procedure_source_refs": procedures,
        "source_match_is_element_impact": False,
    }
