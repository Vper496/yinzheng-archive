"""Immutable final-result context shared by note review and coverage decisions."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from .rules.coverage import compile_coverage_rule


def resolve_issue_links(links: list[dict], aliases: list[dict]) -> list[dict]:
    """Follow explicit final-adjudication aliases without resurrecting vetoed candidates."""
    resolved = json.loads(json.dumps(links))
    for link in resolved:
        if not link["confirmed"]:
            continue
        for alias in aliases:
            if (link["canonical_issue"], link["canonical_rule_ref"]) == (
                alias["statement"],
                alias["rule_ref"],
            ):
                link["canonical_issue"] = alias["canonical_statement"]
                link["canonical_rule_ref"] = alias["canonical_rule_ref"]
                break
    return resolved


@dataclass(frozen=True)
class FinalResultSnapshot:
    encoded: str

    @classmethod
    def build(
        cls, findings: list[Any], pending: list[dict], issue_links: list[dict] | None = None
    ) -> FinalResultSnapshot:
        final = [f.model_dump(mode="json") if hasattr(f, "model_dump") else f for f in findings]
        # Serialization also isolates mutable caller objects and nested citations.
        data = json.loads(
            json.dumps(
                {"all_final_findings": final, "all_pending": pending},
                ensure_ascii=False,
                allow_nan=False,
            )
        )
        for kind, id_key in (("all_final_findings", "finding_id"), ("all_pending", "candidate_id")):
            ids = [item.get(id_key) for item in data[kind]]
            if any(not isinstance(key, str) or not key for key in ids) or len(set(ids)) != len(ids):
                raise ValueError(f"invalid_final_result_ids:{kind}")
            for item in data[kind]:
                original = item.get("original_finding")
                origin = (
                    item
                    if kind == "all_final_findings"
                    else (original if isinstance(original, dict) else {})
                )
                if isinstance(origin.get("rule_ref"), str) and origin["rule_ref"].startswith("R-"):
                    # A discovery bucket is not a reviewed issue-to-element relation.
                    item["rule_ref_role"] = "candidate_origin"
                    item["rule_association_status"] = "unverified"
                if isinstance(item.get("affected_rule_refs"), list):
                    item["affected_rule_refs_status"] = "proposed_unverified"
                if isinstance(item.get("related_effects"), list):
                    for effect in item["related_effects"]:
                        if isinstance(effect, dict):
                            effect["rule_association_status"] = "unverified"
        for link in issue_links or []:
            candidates = data["all_final_findings"] if link["confirmed"] else data["all_pending"]
            for item in candidates:
                matches = (
                    item.get("statement") == link["canonical_issue"]
                    and item.get("rule_ref") == link["canonical_rule_ref"]
                    if link["confirmed"]
                    else item.get("candidate_id") == link["winner_id"]
                )
                if matches:
                    # Full historical candidates stay in the dedup audit, not the current packet.
                    item.setdefault("related_effects", []).extend(
                        {
                            **{
                                key: value
                                for key, value in member.items()
                                if key != "original_finding"
                            },
                            "rule_association_status": "unverified",
                        }
                        for member in link["members"]
                    )
                    item.setdefault("affected_rule_refs", []).extend(
                        member["rule_ref"] for member in link["members"]
                    )
                    item["affected_rule_refs_status"] = "proposed_unverified"
        return cls(
            json.dumps(
                data,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
        )

    def context(self) -> dict[str, Any]:
        data = json.loads(self.encoded)
        digest = hashlib.sha256(self.encoded.encode()).hexdigest()
        data["result_catalog"] = {
            "scope": "complete_final_results",
            "sha256": digest,
            "finding_ids": [f["finding_id"] for f in data["all_final_findings"]],
            "pending_ids": [p["candidate_id"] for p in data["all_pending"]],
        }
        return data


def result_inventory_note(findings: list[dict], pending: list[dict]) -> str:
    """Counts and membership are program facts, never model-authored prose."""
    return (
        f"全案最终问题共{len(findings)}条："
        + ("、".join(f["finding_id"] for f in findings) or "无")
        + f"；待核共{len(pending)}条："
        + ("、".join(p["candidate_id"] for p in pending) or "无")
        + "。本要件相关问题及其影响另列；相关材料包不代表全卷。"
    )


def checked_coverage_choice(choice: str, payload: dict) -> tuple[str, str]:
    """Check a choice against source-cited, human-reviewed rule obligations.

    A model's `complete` flag cannot establish that a rule was reviewed or that
    an obligation is necessary. Process completion and legal approval are separate.
    """
    valid_choices = {"covered", "partial", "missing", "not_applicable", "disputed"}
    if choice not in valid_choices:
        return "unverified", "invalid coverage choice"
    requirements = payload.get("coverage_requirements")
    if not isinstance(requirements, dict):
        return "unverified", "coverage requirements were not compiled and reviewed"
    provenance = requirements.get("review_provenance")
    checks = requirements.get("checks")
    element_rule = payload.get("element_rule", {})
    if not isinstance(element_rule, dict):
        element_rule = {}
    # The metadata cannot authenticate itself with a quote it contains.
    source_texts = _rule_source_strings(element_rule)
    compiled = compile_coverage_rule("", element_rule)
    if (
        requirements.get("schema_version") != "coverage_rule.v1"
        or requirements.get("rule_status") != "reviewable"
        or requirements.get("review_status") != "human_approved"
        or compiled.get("status") != "reviewable"
        or not isinstance(requirements.get("law_version"), str)
        or not requirements.get("law_version", "").strip()
        or requirements.get("law_version") != compiled.get("law_version")
        or not isinstance(requirements.get("source_refs"), list)
        or not requirements["source_refs"]
        or any(
            not isinstance(item, str) or not item.strip() for item in requirements["source_refs"]
        )
        or requirements.get("source_refs") != compiled.get("source_refs")
        or not isinstance(provenance, dict)
        or provenance.get("status") != "human_approved"
        or not isinstance(provenance.get("reviewer"), str)
        or not provenance.get("reviewer", "").strip()
        or not isinstance(provenance.get("reviewed_at"), str)
        or not provenance.get("reviewed_at", "").strip()
        or provenance != compiled.get("review_provenance")
        or requirements.get("branches_exhaustive") != compiled.get("branches_exhaustive")
        or requirements.get("aggregation_status") != "complete"
        or requirements.get("complete") is not True
        or not isinstance(checks, list)
    ):
        return "unverified", "coverage rule review or code aggregation is incomplete"
    if choice == "not_applicable":
        branches = requirements.get("branches")
        expected_branches = {branch["id"]: branch for branch in compiled.get("branches", [])}
        branch_ids = (
            [
                branch.get("id")
                for branch in branches
                if isinstance(branch, dict) and isinstance(branch.get("id"), str)
            ]
            if isinstance(branches, list)
            else []
        )
        branch_ids_valid = (
            isinstance(branches, list)
            and len(branch_ids) == len(branches)
            and len(branch_ids) == len(set(branch_ids))
        )
        registry = payload.get("fact_registry")
        raw_facts = registry.get("facts") if isinstance(registry, dict) else None
        facts_by_id = {}
        if (
            isinstance(raw_facts, list)
            and isinstance(registry, dict)
            and registry.get("schema_version") == "builder.fact_registry.v1"
        ):
            for fact in raw_facts:
                if not isinstance(fact, dict):
                    facts_by_id = {}
                    break
                fact_id = fact.get("fact_id")
                if not isinstance(fact_id, str) or not fact_id or fact_id in facts_by_id:
                    facts_by_id = {}
                    break
                facts_by_id[fact_id] = fact
        if (
            requirements.get("branches_exhaustive") is not True
            or requirements.get("whole_element_applicability") != "not_applicable"
            or checks
            or compiled.get("status") != "reviewable"
            or compiled.get("branches_exhaustive") is not True
            or compiled.get("common_requirements")
            or not isinstance(branches, list)
            or not branches
            or not branch_ids_valid
            or set(branch_ids) != set(expected_branches)
            or not facts_by_id
            or any(
                not isinstance(branch, dict)
                or not isinstance(branch.get("id"), str)
                or branch.get("trigger") != expected_branches[branch["id"]]["trigger"]
                or branch.get("trigger_status") != "not_triggered"
                or not isinstance(branch.get("fact_ids"), list)
                or not branch["fact_ids"]
                or any(
                    not isinstance(fact_id, str) or not fact_id for fact_id in branch["fact_ids"]
                )
                or len(branch["fact_ids"]) != len(set(branch["fact_ids"]))
                or any(fact_id not in facts_by_id for fact_id in branch["fact_ids"])
                or any(
                    not isinstance(facts_by_id[fact_id].get("citations"), list)
                    for fact_id in branch["fact_ids"]
                )
                or not isinstance(branch.get("quote_ids"), list)
                or not branch["quote_ids"]
                or any(
                    not isinstance(quote_id, str) or not quote_id
                    for quote_id in branch["quote_ids"]
                )
                or len(branch["quote_ids"]) != len(set(branch["quote_ids"]))
                or not all(
                    isinstance(quote_id, str)
                    and quote_id
                    and any(
                        isinstance(citation, dict)
                        and citation.get("quote_id") == quote_id
                        and citation.get("source_match_status") == "verbatim"
                        and isinstance(citation.get("quoted_text"), str)
                        and citation["quoted_text"]
                        for fact_id in branch["fact_ids"]
                        for citation in facts_by_id[fact_id].get("citations", [])
                    )
                    for quote_id in branch["quote_ids"]
                )
                or not all(
                    any(
                        isinstance(citation, dict)
                        and citation.get("quote_id") in branch["quote_ids"]
                        and citation.get("source_match_status") == "verbatim"
                        and isinstance(citation.get("quoted_text"), str)
                        and citation["quoted_text"]
                        for citation in fact.get("citations", [])
                    )
                    for fact in (facts_by_id[fact_id] for fact_id in branch["fact_ids"])
                )
                for branch in branches
            )
        ):
            return (
                "unverified",
                "whole-element inapplicability lacks a complete source-backed branch inventory",
            )
        return choice, ""
    if not checks:
        return "unverified", "no compiled necessary obligations were reviewed"
    actual = []
    seen_ids: set[str] = set()
    for check in checks:
        if (
            not isinstance(check, dict)
            or not isinstance(check.get("id"), str)
            or not check["id"]
            or check["id"] in seen_ids
            or check.get("kind") not in {"fact", "mandatory_form", "alternative_group"}
            or check.get("status") not in {"supported", "missing", "unknown", "conflicting"}
        ):
            return "unverified", "invalid compiled coverage requirement"
        seen_ids.add(check["id"])
        if check.get("kind") != "alternative_group":
            quote = check.get("source_quote")
            if (
                not isinstance(quote, str)
                or not quote
                or not any(quote in source for source in source_texts)
                or not isinstance(check.get("statement"), str)
                or not check["statement"].strip()
            ):
                return "unverified", "coverage necessity has no exact rule source"
        else:
            quotes = check.get("source_quotes")
            if (
                check.get("mode") not in {"any", "all"}
                or not isinstance(quotes, list)
                or not quotes
                or any(
                    not isinstance(quote, str)
                    or not quote
                    or not any(quote in source for source in source_texts)
                    for quote in quotes
                )
                or not isinstance(check.get("statement"), str)
                or not check["statement"].strip()
            ):
                return "unverified", "alternative obligation has no exact rule source"
        if check["status"] in {"supported", "missing", "conflicting"} and (
            not check.get("fact_ids") or not check.get("quote_ids")
        ):
            return "unverified", "coverage status has no source-backed fact IDs"
        actual.append(check)
    blockers = [
        check for check in actual if check["status"] in {"missing", "unknown", "conflicting"}
    ]
    if choice == "disputed":
        return (
            "unverified",
            "whole-element applicability or legal dispute needs its own reviewed basis",
        )
    if choice == "covered" and blockers:
        return "unverified", "covered conflicts with unresolved necessary checks"
    if choice == "partial" and not blockers:
        return "unverified", "partial has no compiled necessary fact or mandatory form obstacle"
    if choice == "missing" and any(check["status"] != "missing" for check in actual):
        return "unverified", "missing conflicts with supported or unresolved necessary checks"
    return choice, ""


def _all_strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for item in value.values() for text in _all_strings(item)]
    if isinstance(value, list):
        return [text for item in value for text in _all_strings(item)]
    return []


def _rule_source_strings(element_rule: dict[str, Any]) -> list[str]:
    return _all_strings(
        {key: value for key, value in element_rule.items() if key != "coverage_review"}
    )
