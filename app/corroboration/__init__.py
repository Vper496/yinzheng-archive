"""Candidate links between material passages that share simple factual anchors.

Entity, date, amount, and document-type overlap can help a reviewer find related
passages. These deterministic matches do not establish semantic support,
independent sources, evidentiary weight, or closure of a proof chain.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation, localcontext
from typing import Any

_AMOUNT_RE = re.compile(
    r"(?<![\d,.-])((?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?)\s*(万元|元)(?![\d,])"
)
_RAW_AMOUNT_RE = re.compile(r"(?<!\d)(\d[\d,]*(?:\.\d+)?)\s*(?:万元|元)")
_UNIT_FACTOR = {"万元": Decimal(10000), "元": Decimal(1)}
_MAX_AMOUNT_CHARS = 128
_MAX_AMOUNT_MATCHES = 64
_DATE_RE = re.compile(
    r"(?P<year>20\d{2})[-/年](?P<month>\d{1,2})[-/月](?P<day>\d{1,2})"
)
_ENTITY_RE = re.compile(r"[\u4e00-\u9fa5]{1,3}(?:某|××|\*\*)[\u4e00-\u9fa5]{0,4}")
_FACT_SPLIT_RE = re.compile(r"[。！？；;\n]+")
_CLAUSE_SPLIT_RE = re.compile(r"[，,]+")
_NEGATION_RE = re.compile(
    r"没有|并非|并不是|并未|并无|否认|尚未|从未|不曾|不予|不存在|"
    r"未(?:曾|能|收到|入账|支付|付款|转账|签订|签署|发生|完成|提供|提交|发现|查明|证明)|"
    r"无(?:入账|交易|收款|付款|转账|证据|此|相关)"
)


def _norm_amount(num: str, unit: str) -> str | None:
    """Normalize to an exact decimal string; reject malformed or oversized values."""
    if len(num) > _MAX_AMOUNT_CHARS:
        return None
    try:
        value = Decimal(num.replace(",", ""))
        with localcontext() as context:
            context.prec = max(50, len(num) + 8)
            value *= _UNIT_FACTOR[unit]
        rendered = format(value, "f")
        return rendered.rstrip("0").rstrip(".") if "." in rendered else rendered
    except (InvalidOperation, KeyError):
        return None


def _entities(text: str) -> set[str]:
    """Extract candidate anchors; anchors are retrieval hints, not fact IDs."""
    entities: set[str] = set()
    amount_anchors: set[str] = set()
    amount_count = 0
    for match in _AMOUNT_RE.finditer(text):
        amount_count += 1
        if amount_count > _MAX_AMOUNT_MATCHES:
            amount_anchors.clear()
            break
        normalized = _norm_amount(match.group(1), match.group(2))
        if normalized is not None:
            amount_anchors.add(f"¥{normalized}")
    entities.update(amount_anchors)
    for match in _DATE_RE.finditer(text):
        groups = match.groupdict()
        try:
            parsed = date(int(groups["year"]), int(groups["month"]), int(groups["day"]))
        except ValueError:
            continue
        entities.add(parsed.isoformat())
    entities.update(_ENTITY_RE.findall(text))
    return entities


def _fact_segments(text: str) -> list[tuple[set[str], bool]]:
    """Keep anchors and a cautious polarity hint close to their sentence."""
    facts: list[tuple[set[str], bool]] = []
    for segment in _FACT_SPLIT_RE.split(text):
        clauses = (
            _CLAUSE_SPLIT_RE.split(segment) if len(_DATE_RE.findall(segment)) > 1 else [segment]
        )
        for clause in clauses:
            entities = _entities(clause)
            if entities:
                facts.append((entities, bool(_NEGATION_RE.search(clause))))
    return facts


def _is_fact_anchor(entity: str) -> bool:
    return (
        entity.startswith("¥")
        or bool(re.fullmatch(r"20\d{2}-\d{1,2}-\d{1,2}", entity))
        or bool(_ENTITY_RE.search(entity))
    )


def _registry_fact_links(fact_registry: object) -> dict[str, set[str]]:
    """Index Builder fact IDs by cited material without upgrading their status."""
    if not isinstance(fact_registry, dict):
        return {}
    links: dict[str, set[str]] = {}
    facts = fact_registry.get("facts", [])
    if not isinstance(facts, list):
        return links
    for fact in facts:
        if not isinstance(fact, dict) or not isinstance(fact.get("fact_id"), str):
            continue
        citations = fact.get("citations", [])
        if not isinstance(citations, list):
            continue
        for citation in citations:
            if isinstance(citation, dict) and isinstance(citation.get("material_id"), str):
                links.setdefault(citation["material_id"], set()).add(fact["fact_id"])
    return links


def _reviewed_quote_links(review_metadata: object) -> dict[str, dict[str, str]]:
    """Index exact quote witnesses exposed by Scoped Review, not semantic findings."""
    if isinstance(review_metadata, dict):
        library = review_metadata.get("witness_library", {})
    else:
        library = getattr(review_metadata, "witness_library", {})
    if not isinstance(library, dict):
        return {}
    links: dict[str, dict[str, str]] = {}
    for quote_id, witness in library.items():
        if not isinstance(witness, dict) or witness.get("source_match_status") != "verbatim":
            continue
        material_id = witness.get("material_id")
        quoted_text = witness.get("quoted_text")
        if (
            isinstance(quote_id, str)
            and isinstance(material_id, str)
            and isinstance(quoted_text, str)
        ):
            links.setdefault(material_id, {})[quote_id] = quoted_text
    return links


def _source_relationship(material_a: dict, material_b: dict) -> tuple[str, str]:
    source_a = material_a.get("source_file")
    source_b = material_b.get("source_file")
    if isinstance(source_a, str) and source_a and source_a == source_b:
        return "same_document", "not_independent"
    if isinstance(source_a, str) and source_a and isinstance(source_b, str) and source_b:
        return "different_documents_independence_unverified", "unknown"
    return "document_identity_unknown", "unknown"


def _amount_status(text: str) -> str:
    raw_matches = []
    for match in _RAW_AMOUNT_RE.finditer(text):
        raw_matches.append(match)
        if len(raw_matches) > _MAX_AMOUNT_MATCHES:
            return "too_many_amounts_unparsed"
    if not raw_matches:
        return "no_amount_text"
    parsed = list(_AMOUNT_RE.finditer(text))
    if len(raw_matches) != len(parsed) or any(
        _norm_amount(match.group(1), match.group(2)) is None for match in parsed
    ):
        return "unparsed_amount"
    return "exact_decimal_anchors"


@dataclass
class CorroborationPair:
    """A candidate association between two materials.

    The first seven fields retain the legacy constructor shape. ``cross_type``
    describes only a label difference and ``strength`` is deprecated; neither
    field represents evidentiary value.
    """

    element_id: str
    proposition: str
    material_a: str
    material_b: str
    cross_type: bool
    strength: str | None
    shared_entities: list[str] = field(default_factory=list)
    association_status: str = "candidate"
    support_status: str = "unverified"
    source_relationship: str = "document_identity_unknown"
    source_independence: str = "unknown"
    doc_type_relation: str = "unknown"
    polarity_hint: str = "unknown"
    amount_normalization_status: str = "unknown"
    candidate_basis: list[str] = field(default_factory=list)
    builder_fact_ids: list[str] = field(default_factory=list)
    verbatim_witness_ids_a: list[str] = field(default_factory=list)
    verbatim_witness_ids_b: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "corroboration.candidate.v2",
            "element_id": self.element_id,
            "proposition": self.proposition,
            "material_a": self.material_a,
            "material_b": self.material_b,
            "cross_type": self.cross_type,
            "doc_type_relation": self.doc_type_relation,
            "strength": self.strength,
            "deprecated_fields": ["strength"],
            "shared_entities": list(self.shared_entities),
            "association_status": self.association_status,
            "support_status": self.support_status,
            "source_relationship": self.source_relationship,
            "source_independence": self.source_independence,
            "polarity_hint": self.polarity_hint,
            "amount_normalization_status": self.amount_normalization_status,
            "candidate_basis": list(self.candidate_basis),
            "builder_fact_ids": list(self.builder_fact_ids),
            "verbatim_witness_ids_a": list(self.verbatim_witness_ids_a),
            "verbatim_witness_ids_b": list(self.verbatim_witness_ids_b),
        }


def find_corroboration_pairs(
    materials: list[dict],
    element_evidence_map: dict[str, list[str]],
    min_shared_entities: int = 1,
    *,
    fact_registry: dict | None = None,
    review_metadata: object | None = None,
) -> list[CorroborationPair]:
    """Return candidate links for material pairs sharing at least two anchors.

    ``fact_registry`` and ``review_metadata`` can add IDs for Builder facts and
    exact Scoped Review quote witnesses. Those references aid inspection; they
    do not establish that claims are semantically supported or independent.
    """
    pairs: list[CorroborationPair] = []
    seen: set[tuple[str, str, str]] = set()
    mid2mat = {
        str(material["material_id"]): material
        for material in materials
        if isinstance(material, dict) and isinstance(material.get("material_id"), str)
    }
    fact_links = _registry_fact_links(fact_registry)
    quote_links = _reviewed_quote_links(review_metadata)

    for element_id, material_ids in element_evidence_map.items():
        valid = list(dict.fromkeys(mid for mid in material_ids if mid in mid2mat))
        for index, material_id_a in enumerate(valid):
            for material_id_b in valid[index + 1 :]:
                material_a, material_b = mid2mat[material_id_a], mid2mat[material_id_b]
                aligned: list[set[str]] = []
                polarity_conflict = False
                for entities_a, negative_a in _fact_segments(str(material_a.get("text", ""))):
                    for entities_b, negative_b in _fact_segments(str(material_b.get("text", ""))):
                        shared = entities_a & entities_b
                        anchors = {entity for entity in shared if _is_fact_anchor(entity)}
                        # Two matching anchors are only enough to nominate a pair for review.
                        if len(anchors) < max(2, min_shared_entities):
                            continue
                        if negative_a != negative_b:
                            polarity_conflict = True
                        aligned.append(anchors)
                if not aligned:
                    continue

                anchors = max(aligned, key=lambda values: (len(values), tuple(sorted(values))))
                type_a = str(material_a.get("doc_type", ""))
                type_b = str(material_b.get("doc_type", ""))
                type_relation = (
                    "different"
                    if type_a and type_b and type_a != type_b
                    else "same"
                    if type_a and type_b
                    else "unknown"
                )
                source_relationship, independence = _source_relationship(material_a, material_b)
                left_id, right_id = sorted((material_id_a, material_id_b))
                key = (left_id, right_id, element_id)
                if key in seen:
                    continue
                seen.add(key)

                pair = CorroborationPair(
                    element_id=element_id,
                    proposition="共享实体候选，语义支持关系待核",
                    material_a=left_id,
                    material_b=right_id,
                    cross_type=type_relation == "different",
                    strength=None,
                    shared_entities=sorted(anchors)[:6],
                    source_relationship=source_relationship,
                    source_independence=independence,
                    doc_type_relation=type_relation,
                    polarity_hint="mixed" if polarity_conflict else "consistent",
                    amount_normalization_status=(
                        "unparsed_amount"
                        if {
                            _amount_status(str(material_a.get("text", ""))),
                            _amount_status(str(material_b.get("text", ""))),
                        }
                        & {"unparsed_amount", "too_many_amounts_unparsed"}
                        else "exact_decimal_anchors_or_no_amount_text"
                    ),
                    candidate_basis=[
                        "shared_entities",
                        (
                            "regex_polarity_hint_mixed"
                            if polarity_conflict
                            else "regex_polarity_hint_consistent"
                        ),
                    ],
                    builder_fact_ids=sorted(
                        fact_links.get(left_id, set()) & fact_links.get(right_id, set())
                    ),
                    verbatim_witness_ids_a=sorted(
                        quote_id
                        for quote_id, quoted_text in quote_links.get(left_id, {}).items()
                        if _entities(quoted_text) & anchors
                    ),
                    verbatim_witness_ids_b=sorted(
                        quote_id
                        for quote_id, quoted_text in quote_links.get(right_id, {}).items()
                        if _entities(quoted_text) & anchors
                    ),
                )
                pairs.append(pair)

    pairs.sort(key=lambda pair: (pair.element_id, pair.material_a, pair.material_b))
    return pairs


def chain_closure_score(
    element_coverage: list[dict],
    corroboration_pairs: list[CorroborationPair],
) -> dict[str, Any]:
    """Return descriptive coverage counts; no score or proof-chain conclusion.

    The legacy function name and keys remain for callers. Score and level fields
    are null because the previous weights and thresholds were not calibrated.
    """
    del corroboration_pairs  # Candidate links do not change coverage counts.
    known_states = ("covered", "partial", "missing", "disputed", "not_applicable")
    element_ids: dict[str, list[str]] = {state: [] for state in known_states}
    element_ids["unverified"] = []
    for item in element_coverage:
        element_id = str(item.get("element_id", ""))
        verdict = item.get("verdict")
        review_status = item.get("review_status")
        coverage_state = item.get("coverage_state")
        is_unverified = (
            review_status
            in ("draft", "unverified", "incomplete", "failed", "unreviewed", "pending")
            or coverage_state
            in ("draft", "legacy_unreviewed", "unverified", "incomplete", "failed")
        )
        state = (
            "disputed"
            if verdict == "disputed"
            else "unverified"
            if is_unverified
            else verdict
            if verdict in known_states
            else "unverified"
        )
        element_ids[state].append(element_id)

    counts = {state: len(ids) for state, ids in element_ids.items()}
    review_elements = [
        f"{element_id}({state})"
        for state in ("partial", "missing", "disputed", "unverified")
        for element_id in element_ids[state]
    ]
    return {
        "closure_score": None,
        "closure_level": None,
        "deprecated_fields": ["closure_score", "closure_level", "broken_elements"],
        "total_elements": len(element_coverage),
        "assessed_elements": counts["covered"] + counts["partial"] + counts["missing"],
        "element_counts": counts,
        "elements_by_state": element_ids,
        "review_elements": review_elements,
        "broken_elements": list(review_elements),
        "interpretation": "descriptive_coverage_counts_only_no_proof_weight_or_closure_conclusion",
    }
