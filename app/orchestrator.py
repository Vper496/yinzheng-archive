"""Single-run orchestration for source-grounded evidence review."""

from __future__ import annotations

import contextvars
import hashlib
import json
import math
import queue
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .cancellation import ReviewCancelled, check_cancelled
from .agents import builder, coverage_review, functional_builder, reconciler, scoped_review
from .agents.adjudicator import Adjudicator
from .agents.auditor import Auditor
from .agents.llm import model_call_observer
from .audit import make_record
from .corroboration import chain_closure_score, find_corroboration_pairs
from .evidence.locator import Locator
from .jev.client import JevClient
from .jev.context_router import ContextRouter
from .knowledge import BM25Index
from .review_context import FinalResultSnapshot, resolve_issue_links
from .schemas import AuditRecord, Finding, PipelineEvent, SearchLog

MAX_RUN_TEXT_CHARS = 1_000_000


def AUDITOR_BASIS(auditor: Auditor, materials: list[dict]) -> dict:
    return {
        "review_basis": {
            "evidence_types": auditor.evidence_types(materials),
            "context_chars": len(auditor.review_context),
        }
    }


@dataclass
class RunOutcome:
    """Products and processing state from one run."""

    findings: list
    coverage: list
    record: AuditRecord
    search_logs: list[SearchLog]
    corroboration: list = field(default_factory=list)
    closure: dict = field(default_factory=dict)
    pending_review: list = field(default_factory=list)
    crime_id: str = ""
    result_snapshot: dict[str, Any] = field(default_factory=dict)
    fact_registry: dict[str, Any] | None = None
    completion_status: str = "incomplete"
    stage_statuses: dict[str, str] = field(default_factory=dict)
    retrieval_hints: list[dict] = field(default_factory=list)
    model_observations: list[dict] = field(default_factory=list)
    witness_library: dict[str, dict] = field(default_factory=dict)
    run_id: str = ""
    case_id: str = ""
    review_metadata: dict[str, Any] = field(default_factory=dict)


def load_materials(path: str | Path) -> list[dict]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_rules(path: str | Path) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def _finding_reference_metadata(finding: Finding, crime: dict, crime_id: str) -> dict:
    item: dict[str, Any] = {
        "finding_id": finding.finding_id,
        "rule_ref": finding.rule_ref,
        "human_review_required": True,
        "approval_status": "pending",
    }
    check = reconciler.CHECK_CATALOG.get(finding.rule_ref)
    if check is not None:
        item.update(_safe_json(check))
        item["check_id"] = finding.rule_ref.removeprefix("C-")
        item["rule_ref_role"] = "deterministic_check"
        return item
    item["rule_ref_role"] = "candidate_origin"
    item["rule_association_status"] = "unverified"
    item["legal_review"] = "issue_element_relation_unverified"
    for element in crime.get("elements", []):
        if f"R-{crime_id}-{element['element_id']}" == finding.rule_ref:
            reference = element.get("law_basis", crime.get("law_ref", ""))
            if isinstance(reference, str) and reference.strip():
                item["proposed_legal_reference"] = reference
            break
    return item


def _safe_json(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


def _validate_run_input(
    materials: list[dict], rules: dict, crime_id: str, case_id: str
) -> list[dict]:
    if not isinstance(materials, list) or not materials:
        raise ValueError("materials_must_be_nonempty_list")
    if not isinstance(case_id, str) or not case_id.strip():
        raise ValueError("run_case_id_invalid")
    material_ids: set[str] = set()
    total_text_chars = 0
    for index, item in enumerate(materials):
        if not isinstance(item, dict):
            raise ValueError(f"material_{index}_must_be_object")
        material_case_id = item.get("case_id")
        if material_case_id is not None and str(material_case_id).strip():
            if not isinstance(material_case_id, str) or material_case_id != case_id:
                raise ValueError(f"material_{index}_case_id_mismatch")
        material_id = item.get("material_id")
        text = item.get("text")
        source_file = item.get("source_file")
        if not isinstance(material_id, str) or not material_id.strip():
            raise ValueError(f"material_{index}_has_invalid_id")
        if material_id in material_ids:
            raise ValueError("duplicate_material_id")
        material_ids.add(material_id)
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"material_{index}_has_invalid_text")
        total_text_chars += len(text)
        if total_text_chars > MAX_RUN_TEXT_CHARS:
            raise ValueError("material_text_limit_exceeded")
        seq = item.get("seq")
        if isinstance(seq, bool) or not isinstance(seq, int) or seq < 1:
            raise ValueError(f"material_{index}_has_invalid_seq")
        if not isinstance(source_file, str) or not source_file.strip():
            raise ValueError(f"material_{index}_has_invalid_source")
        source_path = Path(source_file)
        if source_path.is_absolute() or ".." in source_path.parts:
            raise ValueError(f"material_{index}_has_invalid_source")
    if not isinstance(rules, dict) or crime_id not in rules:
        raise ValueError("unknown_crime_id")
    crime = rules[crime_id]
    elements = crime.get("elements") if isinstance(crime, dict) else None
    if not isinstance(elements, list):
        raise ValueError("crime_rules_missing_elements")
    if not elements:
        raise ValueError("crime_rules_empty_elements")
    element_ids: set[str] = set()
    for item in elements:
        if not isinstance(item, dict):
            raise ValueError("rule_element_must_be_object")
        element_id = item.get("element_id")
        if not isinstance(element_id, str) or not element_id.strip():
            raise ValueError("rule_element_has_invalid_id")
        if element_id in element_ids:
            raise ValueError("duplicate_rule_element_id")
        element_ids.add(element_id)
    return elements


def _finding_from_candidate(item: Any) -> Finding | None:
    if isinstance(item, Finding):
        return item
    raw = item.get("finding") if isinstance(item, dict) else None
    if not isinstance(raw, dict) and isinstance(item, dict):
        raw = item.get("original_finding")
    if not isinstance(raw, dict):
        return None
    try:
        return Finding.model_validate(raw)
    except Exception:
        return None


def _coverage_unverified(drafts: list[dict], reason: str) -> list[dict]:
    result = []
    for draft in drafts:
        item = (
            _safe_json(draft) if isinstance(draft, dict) else {"draft_payload": _safe_json(draft)}
        )
        previous = item.get("verdict")
        if previous is not None:
            item["previous_value"] = previous
        item["verdict"] = None
        item["coverage_state"] = "unverified"
        item["review_status"] = "incomplete"
        item["human_approval"] = {"status": "pending", "required": True}
        item["note"] = "覆盖语义聚合未完成；保留事实与草稿，需人工核验。" + reason
        result.append(item)
    return result


def _valid_builder_coverage_draft(draft: dict) -> bool:
    requirements = draft.get("requirements")
    applicability = draft.get("applicability_draft")
    if not isinstance(requirements, dict) or not isinstance(applicability, dict):
        return False
    if (
        draft.get("review_status") != "draft"
        or "verdict" in draft
        or "coverage_state" in draft
        or not isinstance(requirements.get("desc"), str)
        or not isinstance(requirements.get("law_basis"), str)
        or not isinstance(requirements.get("required_evidence"), list)
        or not isinstance(requirements.get("checks"), list)
        or not isinstance(draft.get("fact_ids"), list)
        or not isinstance(draft.get("candidate_ids"), list)
        or not isinstance(draft.get("linked_material_ids"), list)
        or not isinstance(draft.get("search_log_ids"), list)
        or not draft.get("search_log_ids")
        or not isinstance(draft.get("note"), str)
        or not draft["note"].strip()
    ):
        return False
    if any(
        not isinstance(value, str) or not value
        for key in ("fact_ids", "candidate_ids", "linked_material_ids", "search_log_ids")
        for value in draft[key]
    ):
        return False
    return (
        applicability.get("scope") == "whole_element"
        and applicability.get("status") in {"applicable", "not_applicable", "uncertain"}
        and isinstance(applicability.get("branches_complete"), bool)
        and isinstance(applicability.get("branches"), list)
        and isinstance(applicability.get("basis_fact_ids"), list)
        and isinstance(applicability.get("reason"), str)
        and bool(applicability["reason"].strip())
        and all(isinstance(value, str) and value for value in applicability["basis_fact_ids"])
        and all(
            isinstance(branch, dict)
            and isinstance(branch.get("name"), str)
            and bool(branch["name"].strip())
            and branch.get("status") in {"applicable", "not_applicable", "uncertain"}
            and isinstance(branch.get("basis_fact_ids", []), list)
            and all(isinstance(value, str) and value for value in branch.get("basis_fact_ids", []))
            for branch in applicability["branches"]
        )
    )


def _builder_coverage_draft_errors(drafts: Any, elements: list[dict]) -> dict[str, Any]:
    expected_ids = [item["element_id"] for item in elements]
    expected_set = set(expected_ids)
    if not isinstance(drafts, list):
        return {
            "missing_element_ids": expected_ids,
            "duplicate_element_ids": [],
            "unknown_element_ids": [],
            "invalid_draft_count": 1,
        }
    valid_counts: dict[str, int] = {}
    raw_counts: dict[str, int] = {}
    unknown_ids: set[str] = set()
    invalid_draft_count = 0
    for draft in drafts:
        if not isinstance(draft, dict):
            invalid_draft_count += 1
            continue
        element_id = draft.get("element_id")
        if not isinstance(element_id, str) or not element_id.strip():
            invalid_draft_count += 1
            continue
        raw_counts[element_id] = raw_counts.get(element_id, 0) + 1
        if element_id not in expected_set:
            unknown_ids.add(element_id)
            continue
        if not _valid_builder_coverage_draft(draft):
            invalid_draft_count += 1
            continue
        valid_counts[element_id] = valid_counts.get(element_id, 0) + 1
    return {
        "missing_element_ids": [item for item in expected_ids if item not in valid_counts],
        "duplicate_element_ids": sorted(
            element_id for element_id, count in raw_counts.items() if count > 1
        ),
        "unknown_element_ids": sorted(unknown_ids),
        "invalid_draft_count": invalid_draft_count,
    }


def _has_builder_coverage_draft_errors(errors: dict[str, Any] | None) -> bool:
    return bool(
        errors
        and any(
            errors.get(key)
            for key in (
                "missing_element_ids",
                "duplicate_element_ids",
                "unknown_element_ids",
                "invalid_draft_count",
            )
        )
    )


def _builder_coverage_draft_diagnostics(
    errors: dict[str, Any], raw_drafts: Any, *, source: str
) -> dict[str, Any]:
    safe_raw_drafts = _safe_json(raw_drafts)
    return {
        **_safe_json(errors),
        "raw_coverage_drafts": safe_raw_drafts,
        "raw_coverage_drafts_by_source": {source: safe_raw_drafts},
    }


def _merge_builder_coverage_draft_diagnostics(
    current: Any,
    errors: dict[str, Any],
    raw_drafts: Any,
    *,
    source: str,
) -> dict[str, Any]:
    result = _builder_coverage_draft_diagnostics(
        errors,
        raw_drafts,
        source=source,
    )
    current_sources = (
        current.get("raw_coverage_drafts_by_source") if isinstance(current, dict) else None
    )
    if isinstance(current_sources, dict):
        result["raw_coverage_drafts_by_source"] = {
            **_safe_json(current_sources),
            source: _safe_json(raw_drafts),
        }
    return result


def _builder_coverage_drafts_with_placeholders(
    drafts: Any,
    elements: list[dict],
    search_logs: dict[str, str],
) -> list[dict]:
    expected_ids = {item["element_id"] for item in elements}
    valid_by_id: dict[str, dict] = {}
    if isinstance(drafts, list):
        for draft in drafts:
            if (
                isinstance(draft, dict)
                and isinstance(draft.get("element_id"), str)
                and draft["element_id"] in expected_ids
                and _valid_builder_coverage_draft(draft)
            ):
                valid_by_id.setdefault(draft["element_id"], _safe_json(draft))

    result = []
    for element in elements:
        element_id = element["element_id"]
        if element_id in valid_by_id:
            result.append(valid_by_id[element_id])
            continue
        requirements = {
            "desc": str(element.get("desc") or ""),
            "law_basis": str(element.get("law_basis") or ""),
            "required_evidence": _safe_json(element.get("required_evidence", [])),
            "checks": _safe_json(element.get("checks", [])),
        }
        log_id = search_logs.get(element_id)
        result.append(
            {
                "element_id": element_id,
                "review_status": "incomplete",
                "coverage_state": "unverified",
                "verdict": None,
                "requirements": requirements,
                "fact_ids": [],
                "candidate_ids": [],
                "applicability_draft": {
                    "scope": "whole_element",
                    "status": "uncertain",
                    "branches_complete": False,
                    "branches": [],
                    "basis_fact_ids": [],
                    "reason": "Builder 未提供有效要件草稿；未推断事实或证据缺口。",
                    "authority": "unverified/incomplete",
                },
                "linked_material_ids": [],
                "search_log_ids": [log_id] if log_id else [],
                "note": "Builder 未提供可核验草稿；本占位不表示材料中存在或缺少证据。",
            }
        )
    return result


def _snapshot_digest(payload: dict[str, Any]) -> str:
    encoded = json.dumps(
        payload,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _checkpoint_envelope(
    payload: dict[str, Any],
    *,
    run_id: str,
    case_id: str,
    crime_id: str,
    stage_statuses: dict[str, str] | None = None,
) -> dict[str, Any]:
    status = payload.get("builder_status")
    if not isinstance(status, dict):
        status = {"state": payload.get("status", "incomplete"), "phase": payload.get("phase", "")}
    state = status.get("state")
    if state not in {"in_progress", "complete", "incomplete"}:
        state = "incomplete"
    builder_payload = _safe_json(payload)
    current_stage_statuses = dict(stage_statuses or {})
    current_stage_statuses["builder"] = state
    envelope = {
        "schema_version": "pipeline.checkpoint.v1",
        "run_id": run_id,
        "case_id": case_id,
        "crime_id": crime_id,
        "status": state,
        "stage_statuses": current_stage_statuses,
        "payload": {"builder": builder_payload},
        "builder_status": {**status, "state": state},
        "phase": str(payload.get("phase") or status.get("phase") or ""),
        "facts": payload.get("facts", []),
        "fact_registry": payload.get("fact_registry"),
        "candidate_drafts": payload.get("candidate_drafts", []),
        "coverage_drafts": payload.get("coverage_drafts", []),
        "metadata": payload.get("metadata", {}),
    }
    if "builder_coverage_drafts_raw" in payload:
        envelope["builder_coverage_drafts_raw"] = _safe_json(payload["builder_coverage_drafts_raw"])
    return envelope


def _safe_observation(source: str, value: dict[str, Any]) -> dict[str, Any]:
    allowed = {
        "role",
        "provider",
        "model",
        "attempt",
        "attempts",
        "success",
        "http_attempted",
        "http_status",
        "status_code",
        "status",
        "elapsed_s",
        "elapsed_seconds",
        "usage",
        "error_kind",
        "exception_type",
        "cause_types",
        "error_reason",
        "failure_phase",
        "finish_reason",
        "terminal_seen",
        "done_seen",
        "content_seen",
        "reasoning_seen",
    }
    result: dict[str, Any] = {"source": source}
    for key, item in value.items():
        if key not in allowed:
            continue
        if key == "usage" and isinstance(item, dict):
            safe_usage = {
                name: count
                for name, count in item.items()
                if name
                in {
                    "prompt_tokens",
                    "completion_tokens",
                    "total_tokens",
                    "input_tokens",
                    "output_tokens",
                    "prompt_tokens_details",
                    "completion_tokens_details",
                    "input_tokens_details",
                    "output_tokens_details",
                }
            }
            result[key] = _safe_json(safe_usage)
        elif key == "cause_types" and isinstance(item, list):
            result[key] = [name for name in item if isinstance(name, str)][:6]
        elif item is None or isinstance(item, (str, int, float, bool)):
            result[key] = item
    return result


def _unique_pending(items: list[dict]) -> list[dict]:
    result = []
    seen: set[str] = set()
    for index, item in enumerate(items):
        value = _safe_json(item)
        candidate_id = value.get("candidate_id")
        if not isinstance(candidate_id, str) or not candidate_id:
            candidate_id = f"pending-{index + 1}"
        base_id = candidate_id
        if candidate_id in seen:
            suffix = index + 1
            candidate_id = f"{base_id}-{suffix}"
            while candidate_id in seen:
                suffix += 1
                candidate_id = f"{base_id}-{suffix}"
        value["candidate_id"] = candidate_id
        seen.add(candidate_id)
        result.append(value)
    return result


def _validated_stage_deadlines(value: dict[str, float] | None) -> dict[str, float]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("stage_deadlines_must_be_object")
    normalized: dict[str, float] = {}
    for name, seconds in value.items():
        if (
            not isinstance(name, str)
            or not name
            or isinstance(seconds, bool)
            or not isinstance(seconds, (int, float))
        ):
            raise ValueError("invalid_stage_deadline")
        try:
            seconds_value = float(seconds)
        except (OverflowError, ValueError):
            raise ValueError("invalid_stage_deadline") from None
        if not math.isfinite(seconds_value) or seconds_value <= 0:
            raise ValueError("invalid_stage_deadline")
        normalized[name] = seconds_value
    return normalized


def review_iter(
    materials: list[dict],
    rules: dict,
    crime_id: str,
    case_id: str,
    fixture: dict | None = None,
    mock: bool = False,
    run_id: str | None = None,
    scoped_review_enabled: bool = True,
    functional_builder_enabled: bool = True,
    *,
    checkpoint_callback: Callable[[dict], None] | None = None,
    stage_deadlines: dict[str, float] | None = None,
) -> Iterator[PipelineEvent | RunOutcome]:
    """Yield globally sequenced events, followed by one final RunOutcome.

    Compatibility flags remain accepted; every real run uses Functional Builder and
    Scoped Review. Only an explicitly requested Mock uses the fixture Builder.
    """
    observations: list[dict[str, Any]] = []
    observation_lock = threading.Lock()

    def observe_llm(item: dict[str, Any]) -> None:
        with observation_lock:
            observations.append(_safe_observation("llm", item))

    with model_call_observer(observe_llm):
        yield from _review_pipeline(
            materials=materials,
            rules=rules,
            crime_id=crime_id,
            case_id=case_id,
            fixture=fixture,
            mock=mock,
            run_id=run_id,
            checkpoint_callback=checkpoint_callback,
            stage_deadlines=_validated_stage_deadlines(stage_deadlines),
            model_observations=observations,
            observation_lock=observation_lock,
        )


def _review_pipeline(
    *,
    materials: list[dict],
    rules: dict,
    crime_id: str,
    case_id: str,
    fixture: dict | None,
    mock: bool,
    run_id: str | None,
    checkpoint_callback: Callable[[dict], None] | None,
    stage_deadlines: dict[str, float],
    model_observations: list[dict[str, Any]],
    observation_lock: threading.Lock,
) -> Iterator[PipelineEvent | RunOutcome]:
    elements = _validate_run_input(materials, rules, crime_id, case_id)
    run_id = run_id or f"{case_id}-{uuid.uuid4().hex[:12]}"
    seq = 1
    events_seen: list[PipelineEvent] = []
    stage_statuses: dict[str, str] = {}
    pending_review: list[dict] = []
    fact_registry: dict[str, Any] | None = None
    witness_library: dict[str, dict] = {}
    builder_meta: dict[str, Any] = {}
    builder_events: list[dict] = []
    builder_incomplete: dict[str, Any] | None = None
    scoped_result = None
    coverage_result = None
    checkpoint_sink_errors: list[str] = []
    draft_diagnostics: dict[str, Any] = {}
    builder_draft_validation: dict[str, Any] | None = None

    def emit(
        stage: str,
        event_type: str,
        message: str,
        payload: dict[str, Any] | None = None,
        ts=None,
    ) -> PipelineEvent:
        check_cancelled()
        nonlocal seq
        event = PipelineEvent(
            seq=seq,
            stage=stage,
            event_type=event_type,
            payload=payload or {},
            message=message,
            **({"ts": ts} if ts is not None else {}),
        )
        seq += 1
        events_seen.append(event)
        return event

    valid_stages = {
        "builder",
        "reconciler",
        "auditor",
        "adjudicator",
        "corroboration",
        "jev",
        "done",
    }

    def emit_sub_event(item: Any, default_stage: str = "builder") -> PipelineEvent:
        if isinstance(item, PipelineEvent):
            return emit(item.stage, item.event_type, item.message, item.payload, item.ts)
        raw = item if isinstance(item, dict) else {}
        event_type = raw.get("event_type")
        allowed = {
            "stage_started",
            "finding_intercepted",
            "finding_released",
            "stage_completed",
            "builder_progress",
            "review_progress",
            "jev_review",
            "jev_degraded",
        }
        if event_type not in allowed:
            event_type = "builder_progress"
        stage = raw.get("stage") if raw.get("stage") in valid_stages else default_stage
        payload = raw.get("payload") if isinstance(raw.get("payload"), dict) else {}
        return emit(stage, event_type, str(raw.get("message") or "阶段进度"), payload)

    def append_jev_observation(item: dict) -> None:
        with observation_lock:
            model_observations.append(_safe_observation("jev", item))

    jev_attempts: list[dict] = []
    jev_lock = threading.Lock()

    def jev_observer(item: dict) -> None:
        safe_item = _safe_observation("jev", item)
        with jev_lock:
            jev_attempts.append(safe_item)
        append_jev_observation(item)

    jev_client = JevClient(observer=jev_observer) if not mock else None
    context_router = (
        ContextRouter(client=jev_client, observer=jev_observer) if jev_client is not None else None
    )

    locator = Locator(materials, run_id)
    index = BM25Index([(item["material_id"], item["text"]) for item in materials])
    crime = rules[crime_id]
    raw_crime_name = crime.get("crime_name", crime_id)
    crime_name = (
        raw_crime_name if isinstance(raw_crime_name, str) and raw_crime_name.strip() else crime_id
    )
    raw_law_ref = crime.get("law_ref")
    rule_context = {
        "crime_id": crime_id,
        "crime_name": crime_name,
        "law_ref": raw_law_ref if isinstance(raw_law_ref, str) else "",
        "source": "run_input_rules",
        "legal_review": "unverified",
    }
    element_logs: dict[str, str] = {}
    for element in elements:
        element_id = element["element_id"]
        query = f"{element_id} {element.get('desc', '')} {crime_name}"
        hits = index.search(query, k=5)
        element_logs[element_id] = locator.log_search(
            query, [{"material_id": material_id, "score": score} for material_id, score in hits]
        )
        if not hits:
            yield emit(
                "builder",
                "builder_progress",
                f"要件 {element_id} 的 BM25 检索没有命中材料。",
                {"task": "retrieval_zero_hit", "element_id": element_id},
            )
    log_ids = list(element_logs.values())

    def remap(ids: list[str]) -> list[str]:
        return [element_logs.get(str(value).replace("L:", ""), value) for value in ids]

    auditor = Auditor(rules, crime_id, locator.search_logs, materials=materials)
    yield emit(
        "builder",
        "stage_started",
        "按材料原文提取事实与候选问题。",
        {"mode": "explicit_mock" if mock else "functional", "elements": len(elements)},
    )
    findings: list[Finding] = []
    coverage_drafts: list[dict] = []
    intercepted = 0

    if mock:
        findings, coverage_drafts, raw_events, builder_meta = builder.build(
            materials,
            rules,
            crime_id,
            run_id,
            log_ids,
            fixture=fixture,
            mock=True,
        )
        for raw_event in raw_events:
            yield emit_sub_event(raw_event)
        for item in coverage_drafts:
            item["search_log_ids"] = remap(item.get("search_log_ids", []))
        for finding in findings:
            finding.search_log_ids = remap(finding.search_log_ids)
        stage_statuses["builder"] = "mock"
        fact_registry = None
    else:
        if context_router is None:
            raise RuntimeError("real_review_router_unavailable")
        messages: queue.Queue[tuple[str, Any]] = queue.Queue()
        worker_done = threading.Event()
        latest_checkpoint: dict[str, Any] | None = None
        checkpoint_count = 0
        stage_statuses["checkpoint_persistence"] = (
            "in_progress" if checkpoint_callback is not None else "not_requested"
        )

        def builder_event_callback(item: dict) -> None:
            messages.put(("event", item))

        def builder_checkpoint_callback(item: dict) -> None:
            messages.put(("checkpoint", item))

        def builder_worker() -> None:
            try:
                result = functional_builder.build(
                    materials,
                    rules,
                    crime_id,
                    run_id,
                    log_ids,
                    router=context_router,
                    event_callback=builder_event_callback,
                    checkpoint_callback=builder_checkpoint_callback,
                )
                messages.put(("result", result))
            except ReviewCancelled as exc:
                messages.put(("cancelled", exc))
            except functional_builder.BuilderIncompleteError as exc:
                messages.put(("incomplete", exc))
            except Exception as exc:
                messages.put(("error", exc))
            finally:
                worker_done.set()

        copied_context = contextvars.copy_context()
        thread = threading.Thread(
            target=lambda: copied_context.run(builder_worker),
            name=f"builder-{run_id}",
            daemon=True,
        )
        thread.start()
        result: tuple | None = None
        builder_error: Exception | None = None
        try:
            while not worker_done.is_set() or not messages.empty():
                check_cancelled()
                try:
                    kind, value = messages.get(timeout=0.05)
                except queue.Empty:
                    continue
                if kind == "cancelled":
                    raise value
                if kind == "event":
                    builder_events.append(value)
                    if (
                        isinstance(value, dict)
                        and value.get("stage") == "builder"
                        and value.get("event_type") == "stage_completed"
                    ):
                        continue
                    yield emit_sub_event(value)
                elif kind == "checkpoint":
                    checkpoint_count += 1
                    checkpoint_value = _safe_json(value)
                    if not isinstance(checkpoint_value, dict):
                        checkpoint_value = {
                            "status": "incomplete",
                            "builder_status": {
                                "state": "incomplete",
                                "phase": "checkpoint",
                                "reason_code": "invalid_checkpoint_shape",
                            },
                            "coverage_drafts": [],
                            "candidate_drafts": [],
                            "facts": [],
                        }
                    checkpoint_builder_status = checkpoint_value.get("builder_status")
                    checkpoint_draft_errors: dict[str, Any] | None = None
                    checkpoint_raw_drafts = _safe_json(checkpoint_value.get("coverage_drafts", []))
                    if isinstance(checkpoint_builder_status, dict) and checkpoint_builder_status.get(
                        "state"
                    ) in {"complete", "incomplete"}:
                        checkpoint_draft_errors = _builder_coverage_draft_errors(
                            checkpoint_value.get("coverage_drafts"), elements
                        )
                        if _has_builder_coverage_draft_errors(checkpoint_draft_errors):
                            checkpoint_value["builder_coverage_drafts_raw"] = checkpoint_raw_drafts
                            checkpoint_value["coverage_drafts"] = (
                                _builder_coverage_drafts_with_placeholders(
                                    checkpoint_value.get("coverage_drafts"),
                                    elements,
                                    element_logs,
                                )
                            )
                            checkpoint_builder_status.update(
                                state="incomplete",
                                phase="coverage_drafts",
                                reason_code="builder_element_drafts_incomplete",
                            )
                            checkpoint_value["status"] = "incomplete"
                            checkpoint_value["reason_code"] = "builder_element_drafts_incomplete"
                            metadata = checkpoint_value.get("metadata")
                            if isinstance(metadata, dict):
                                metadata_status = metadata.get("builder_status")
                                if isinstance(metadata_status, dict):
                                    metadata_status.update(
                                        state="incomplete",
                                        phase="coverage_drafts",
                                        reason_code="builder_element_drafts_incomplete",
                                    )
                            draft_diagnostics["builder_coverage"] = (
                                _merge_builder_coverage_draft_diagnostics(
                                    draft_diagnostics.get("builder_coverage"),
                                    checkpoint_draft_errors,
                                    checkpoint_raw_drafts,
                                    source="checkpoint",
                                )
                            )
                            builder_draft_validation = checkpoint_draft_errors
                            stage_statuses["builder"] = "incomplete"
                    checkpoint_stages = dict(stage_statuses)
                    checkpoint_stages["builder"] = (
                        "incomplete"
                        if _has_builder_coverage_draft_errors(checkpoint_draft_errors)
                        else (
                            checkpoint_builder_status.get("state", "in_progress")
                            if isinstance(checkpoint_builder_status, dict)
                            else "in_progress"
                        )
                    )
                    if checkpoint_callback is None:
                        checkpoint_stages["checkpoint_persistence"] = "not_requested"
                    else:
                        checkpoint_stages["checkpoint_persistence"] = (
                            "incomplete" if checkpoint_sink_errors else "in_progress"
                        )
                    try:
                        envelope = _checkpoint_envelope(
                            checkpoint_value,
                            run_id=run_id,
                            case_id=case_id,
                            crime_id=crime_id,
                            stage_statuses=checkpoint_stages,
                        )
                    except Exception as exc:
                        checkpoint_sink_errors.append(type(exc).__name__)
                        stage_statuses["checkpoint_persistence"] = "incomplete"
                        continue
                    latest_checkpoint = envelope
                    if checkpoint_callback is None:
                        continue
                    try:
                        saved = checkpoint_callback(envelope)
                        if saved is False:
                            raise RuntimeError("checkpoint_callback_returned_false")
                    except Exception as exc:
                        checkpoint_sink_errors.append(type(exc).__name__)
                        stage_statuses["checkpoint_persistence"] = "incomplete"
                    else:
                        if not checkpoint_sink_errors:
                            stage_statuses["checkpoint_persistence"] = "complete"
                elif kind == "result":
                    result = value
                elif kind == "incomplete":
                    builder_error = value
                    builder_incomplete = value.checkpoint
                elif kind == "error":
                    builder_error = value
        finally:
            thread.join()
        check_cancelled()

        if checkpoint_callback is not None and checkpoint_count == 0:
            stage_statuses["checkpoint_persistence"] = "not_emitted"
        elif checkpoint_sink_errors:
            stage_statuses["checkpoint_persistence"] = "incomplete"
        elif checkpoint_callback is not None:
            stage_statuses["checkpoint_persistence"] = "complete"

        if result is not None:
            findings, coverage_drafts, returned_events, builder_meta = result
            builder_events.extend(returned_events)
            fact_registry = builder_meta.get("fact_registry")
            raw_result_coverage_drafts = _safe_json(coverage_drafts)
            builder_draft_validation = _builder_coverage_draft_errors(coverage_drafts, elements)
            coverage_drafts = _builder_coverage_drafts_with_placeholders(
                coverage_drafts,
                elements,
                element_logs,
            )
            if _has_builder_coverage_draft_errors(builder_draft_validation):
                draft_diagnostics["builder_coverage"] = _merge_builder_coverage_draft_diagnostics(
                    draft_diagnostics.get("builder_coverage"),
                    builder_draft_validation,
                    raw_result_coverage_drafts,
                    source="result",
                )
                stage_statuses["builder"] = "incomplete"
                pending_review.append(
                    {
                        "candidate_id": f"builder-element-drafts-{run_id}",
                        "verdict": "unverified",
                        "reason": (
                            "Builder 要件草稿集合不完整或格式无效；仅保留有效草稿并为缺项添加未核验占位，"
                            "不生成事实或证据缺口。"
                        ),
                        "reason_code": "builder_element_drafts_incomplete",
                        **builder_draft_validation,
                    }
                )
                builder_meta = dict(builder_meta)
                builder_status = builder_meta.get("builder_status")
                builder_status = dict(builder_status) if isinstance(builder_status, dict) else {}
                builder_status.update(
                    state="incomplete",
                    phase="coverage_drafts",
                    reason_code="builder_element_drafts_incomplete",
                )
                builder_meta["builder_status"] = builder_status
            elif draft_diagnostics.get("builder_coverage"):
                pending_review.append(
                    {
                        "candidate_id": f"builder-element-drafts-{run_id}",
                        "verdict": "unverified",
                        "reason": (
                            "Builder 最终结果与终态 checkpoint 的要件草稿不一致；保留本轮返回草稿，"
                            "但按 checkpoint 诊断阻断覆盖审核。"
                        ),
                        "reason_code": "builder_element_drafts_incomplete",
                    }
                )
        else:
            if isinstance(builder_error, functional_builder.BuilderIncompleteError):
                builder_incomplete = builder_error.checkpoint
                phase = builder_error.phase
                reason_code = builder_error.reason_code
            else:
                phase = "unknown"
                reason_code = type(builder_error).__name__ if builder_error else "missing_result"
            checkpoint = builder_incomplete or latest_checkpoint or {}
            builder_meta = checkpoint.get("metadata", {}) if isinstance(checkpoint, dict) else {}
            if not isinstance(builder_meta, dict):
                builder_meta = {}
            fact_registry = (
                checkpoint.get("fact_registry") if isinstance(checkpoint, dict) else None
            )
            raw_coverage_drafts = (
                checkpoint.get("coverage_drafts", []) if isinstance(checkpoint, dict) else []
            )
            if isinstance(checkpoint, dict):
                checkpoint_payload = checkpoint.get("payload")
                builder_payload = (
                    checkpoint_payload.get("builder", {})
                    if isinstance(checkpoint_payload, dict)
                    else {}
                )
                if not isinstance(builder_payload, dict):
                    builder_payload = {}
                raw_coverage_drafts = checkpoint.get(
                    "builder_coverage_drafts_raw",
                    builder_payload.get(
                        "builder_coverage_drafts_raw",
                        raw_coverage_drafts,
                    ),
                )
            builder_draft_validation = _builder_coverage_draft_errors(raw_coverage_drafts, elements)
            coverage_drafts = _builder_coverage_drafts_with_placeholders(
                raw_coverage_drafts,
                elements,
                element_logs,
            )
            if _has_builder_coverage_draft_errors(builder_draft_validation):
                draft_diagnostics["builder_coverage"] = _merge_builder_coverage_draft_diagnostics(
                    draft_diagnostics.get("builder_coverage"),
                    builder_draft_validation,
                    raw_coverage_drafts,
                    source="incomplete_checkpoint",
                )
                pending_review.append(
                    {
                        "candidate_id": f"builder-element-drafts-{run_id}",
                        "verdict": "unverified",
                        "reason": (
                            "Builder 检查点的要件草稿不完整或格式无效；仅保留有效草稿并为缺项添加未核验占位，"
                            "不生成事实或证据缺口。"
                        ),
                        "reason_code": "builder_element_drafts_incomplete",
                        **builder_draft_validation,
                    }
                )
            candidate_drafts = (
                checkpoint.get("candidate_drafts", []) if isinstance(checkpoint, dict) else []
            )
            if not isinstance(candidate_drafts, list):
                candidate_drafts = []
            facts = checkpoint.get("facts", []) if isinstance(checkpoint, dict) else []
            if not isinstance(facts, list):
                facts = []
            checkpoint_builder_status = (
                checkpoint.get("builder_status", {}) if isinstance(checkpoint, dict) else {}
            )
            if not isinstance(checkpoint_builder_status, dict):
                checkpoint_builder_status = {}
            for candidate in candidate_drafts:
                finding = _finding_from_candidate(candidate)
                if finding is not None:
                    findings.append(finding)
            pending_review.append(
                {
                    "candidate_id": f"builder-incomplete-{run_id}",
                    "verdict": "unverified",
                    "reason": "Builder 阶段未完成；保留已提取事实、候选和覆盖草稿供人工核验。",
                    "phase": phase,
                    "reason_code": reason_code,
                    "fact_ids": [
                        item.get("fact_id")
                        for item in facts
                        if isinstance(item, dict) and item.get("fact_id")
                    ],
                    "candidate_ids": [
                        item.get("candidate_id")
                        for item in candidate_drafts
                        if isinstance(item, dict) and item.get("candidate_id")
                    ],
                }
            )
            stage_statuses["builder"] = "incomplete"
            yield emit(
                "builder",
                "stage_completed",
                f"Builder 阶段未完成：{phase}（{reason_code}）；已保留 checkpoint。",
                {
                    "mode": "functional",
                    "status": "incomplete",
                    "phase": phase,
                    "reason_code": reason_code,
                    "checkpoint_state": checkpoint_builder_status.get("state", "incomplete"),
                    "fact_count": len(facts),
                    "candidate_count": len(candidate_drafts),
                },
            )
        if stage_statuses.get("builder") != "incomplete":
            callback_errors = builder_meta.get("builder_status", {}).get("callback_errors", 0)
            stage_statuses["builder"] = (
                "incomplete" if checkpoint_sink_errors or callback_errors else "complete"
            )
            if stage_statuses["builder"] == "incomplete":
                pending_review.append(
                    {
                        "candidate_id": f"builder-checkpoint-{run_id}",
                        "verdict": "unverified",
                        "reason": "Builder checkpoint 回调未能可靠保存；本次运行状态为未完成。",
                        "reason_code": "checkpoint_callback_failed",
                    }
                )
        if stage_statuses["builder"] == "complete":
            yield emit(
                "builder",
                "stage_completed",
                f"Builder 完成：生成 {len(findings)} 条候选和 {len(coverage_drafts)} 项覆盖草稿。",
                {
                    "mode": "functional",
                    "status": "complete",
                    "candidates": len(findings),
                    "coverage_drafts": len(coverage_drafts),
                    "builder_status": builder_meta.get("builder_status", {}),
                },
            )
        elif result is not None:
            error_code = (
                "builder_element_drafts_incomplete"
                if _has_builder_coverage_draft_errors(builder_draft_validation)
                or draft_diagnostics.get("builder_coverage")
                else "checkpoint_callback_failed"
            )
            yield emit(
                "builder",
                "stage_completed",
                f"Builder 结果保留但状态未完成（{error_code}）。",
                {
                    "mode": "functional",
                    "status": "incomplete",
                    "reason_code": error_code,
                    "candidates": len(findings),
                    "coverage_drafts": len(coverage_drafts),
                    "draft_diagnostics": builder_draft_validation or {},
                },
            )
        for item in coverage_drafts:
            item["search_log_ids"] = remap(item.get("search_log_ids", []))
        for finding in findings:
            finding.search_log_ids = remap(finding.search_log_ids)

    # Structural review checks references and provenance. It does not prove claims.
    yield emit(
        "auditor",
        "stage_started",
        "结构审核：核对引文定位、规则引用与真实检索日志。",
        AUDITOR_BASIS(auditor, materials),
    )
    passed: list[Finding] = []
    for finding in findings:
        if finding.type != "gap":
            located = []
            for citation in finding.citations:
                verified = locator.locate(
                    citation.quoted_text, prefer_material=citation.material_id
                )
                located.append(verified if verified is not None else citation)
            finding.citations = located
        released, count, sub_events = auditor.review([finding])
        passed.extend(released)
        intercepted += count
        for item in sub_events:
            if item.event_type != "stage_completed":
                yield emit_sub_event(item, "auditor")
    yield emit(
        "auditor",
        "stage_completed",
        f"结构审核结束：放行 {len(passed)} 条，拦截 {intercepted} 条。",
        {"released": len(passed), "intercepted": intercepted, "scope": "provenance_only"},
    )
    stage_statuses["structural_auditor"] = "complete"

    if not mock:
        yield emit(
            "reconciler",
            "stage_started",
            "确定性核对器生成来源明确的候选检查项。",
            {"check_count": len(reconciler.ALL_CHECKS)},
        )
        recon_candidates = reconciler.run(
            materials, existing=passed, rules=rules, crime_id=crime_id
        )
        recon_passed = 0
        for raw in recon_candidates:
            finding = builder.to_finding(raw)
            if not finding.search_log_ids and finding.type == "gap":
                prefix = f"R-{crime_id}-"
                if finding.rule_ref.startswith(prefix):
                    element_id = finding.rule_ref[len(prefix) :]
                    if element_id in element_logs:
                        finding.search_log_ids = [element_logs[element_id]]
            if finding.type != "gap":
                located = []
                for citation in finding.citations:
                    verified = locator.locate(
                        citation.quoted_text, prefer_material=citation.material_id
                    )
                    located.append(verified if verified is not None else citation)
                finding.citations = located
            released, count, sub_events = auditor.review([finding])
            passed.extend(released)
            recon_passed += len(released)
            intercepted += count
            for item in sub_events:
                if item.event_type != "stage_completed":
                    yield emit_sub_event(item, "auditor")
        yield emit(
            "reconciler",
            "stage_completed",
            f"确定性核对完成：{len(recon_candidates)} 条候选，{recon_passed} 条通过结构审核。",
            {"candidates": len(recon_candidates), "passed": recon_passed},
        )
        stage_statuses["reconciler"] = "complete"
    else:
        stage_statuses["reconciler"] = "skipped_mock"

    if not mock:
        scope_deadline = float(stage_deadlines.get(
            "scoped_review", scoped_review.default_deadline_seconds(len(passed))
        ))
        yield emit(
            "auditor",
            "stage_started",
            "Scoped Review 核对逐字见证、语义状态与重复争点。",
            {"candidates": len(passed), "deadline_seconds": scope_deadline},
        )
        scope_messages: queue.Queue[tuple[str, Any]] = queue.Queue()
        scope_done = threading.Event()

        def scope_worker() -> None:
            try:
                result = scoped_review.review(
                    passed,
                    materials,
                    rules,
                    crime_id,
                    router=context_router,
                    deadline_seconds=scope_deadline,
                    progress_callback=lambda event: scope_messages.put(("event", event)),
                )
                scope_messages.put(("result", result))
            except BaseException as exc:
                scope_messages.put(("error", exc))
            finally:
                scope_done.set()

        scope_context = contextvars.copy_context()
        scope_thread = threading.Thread(
            target=lambda: scope_context.run(scope_worker),
            name=f"scoped-{run_id}",
            daemon=True,
        )
        scope_thread.start()
        try:
            while not scope_done.is_set() or not scope_messages.empty():
                check_cancelled()
                try:
                    kind, value = scope_messages.get(timeout=0.05)
                except queue.Empty:
                    continue
                if kind == "event":
                    yield emit_sub_event(value, "auditor")
                elif kind == "result":
                    scoped_result = value
                elif kind == "error":
                    raise value
        finally:
            scope_thread.join()
        check_cancelled()
        for route_event in scoped_result.routing_events:
            yield emit_sub_event(route_event, "auditor")
        corrected, rejected_count, corrected_events = auditor.review(scoped_result.findings)
        passed = corrected
        intercepted += rejected_count
        for item in corrected_events:
            if item.event_type != "stage_completed":
                yield emit_sub_event(item, "auditor")
        pending_review.extend(_safe_json(scoped_result.pending))
        witness_library = _safe_json(scoped_result.witness_library)
        incomplete = bool(scoped_result.error) or any(
            value == "incomplete" for value in scoped_result.stage_status.values()
        )
        stage_statuses["scoped_review"] = "incomplete" if incomplete else "complete"
        yield emit(
            "auditor",
            "stage_completed",
            (
                f"Scoped Review 已处理候选：{len(scoped_result.findings)} 条保留，"
                f"{len(scoped_result.pending)} 条待核。"
            ),
            {
                "mode": "scoped",
                "status": stage_statuses["scoped_review"],
                "performed": scoped_result.performed,
                "stage_status": scoped_result.stage_status,
                "candidate_status": scoped_result.candidate_status,
                "findings": len(scoped_result.findings),
                "pending": len(scoped_result.pending),
                "rejected": len(scoped_result.rejected),
                "duplicate_groups": scoped_result.duplicate_groups,
                "dedup_decisions": scoped_result.dedup_decisions,
                "issue_links": scoped_result.issue_links,
                "call_records": scoped_result.call_records,
                "calls": scoped_result.calls,
            },
        )
    else:
        # Explicit fixture output is illustrative and remains unverified.
        for index, finding in enumerate(passed):
            pending_review.append(
                {
                    "candidate_id": f"mock-candidate-{index + 1}",
                    "original_finding": finding.model_dump(mode="json"),
                    "verdict": "unverified",
                    "reason": "Mock fixture output has not received Scoped Review.",
                    "source_ids": [item.material_id for item in finding.citations],
                    "source_witness_ids": [],
                }
            )
        passed = []
        stage_statuses["scoped_review"] = "skipped_mock"

    # The Adjudicator compares only explicit duplicates. Its coverage completeness
    # payload is retained as a draft diagnostic until coverage aggregation runs once.
    yield emit("adjudicator", "stage_started", "按明确相同项去重并排序已审核候选。")
    adjudicator = Adjudicator(
        rules,
        crime_id,
        locator.search_logs,
        amount_exemptions=reconciler.amount_exemptions(materials),
    )
    final_findings, adjudicator_events, _ = adjudicator.adjudicate(passed, coverage_drafts)
    for item in adjudicator_events:
        if item.event_type == "stage_completed":
            draft_diagnostics.update(
                {
                    "status": item.payload.get("status"),
                    "completeness": item.payload.get("completeness"),
                    "completeness_errors": item.payload.get("completeness_errors", []),
                }
            )
            payload = dict(item.payload)
            payload["draft_diagnostics"] = draft_diagnostics
            payload["status"] = "deduplicated"
            payload["completeness_status"] = "pending_final_coverage"
            payload["completeness_errors"] = []
            yield emit(
                "adjudicator",
                "stage_completed",
                f"去重与排序完成：输出 {len(final_findings)} 条结论；最终覆盖待代码聚合。",
                payload,
            )
        else:
            yield emit_sub_event(item, "adjudicator")
    for index, finding in enumerate(final_findings, 1):
        finding.finding_id = f"F-{case_id}-{index:02d}"
    pending_review = _unique_pending(pending_review)
    issue_links = resolve_issue_links(
        scoped_result.issue_links if scoped_result else [],
        adjudicator.duplicate_aliases,
    )
    stage_statuses["adjudicator"] = "complete"

    raw_hints = reconciler.retrieval_hints(materials, rules, crime_id)
    retrieval_hints = [
        item.to_dict() if hasattr(item, "to_dict") else _safe_json(item) for item in raw_hints
    ]
    if mock:
        coverage = _coverage_unverified(coverage_drafts, "当前运行使用显式 Mock。")
        coverage_state = "unverified"
        stage_statuses["coverage_review"] = "skipped_mock"
    elif stage_statuses.get("builder") == "incomplete":
        coverage = _coverage_unverified(coverage_drafts, "Builder 尚未处理完整卷宗。")
        coverage_state = "incomplete"
        stage_statuses["coverage_review"] = "incomplete"
    else:
        coverage_deadline = float(stage_deadlines.get(
            "coverage_review", coverage_review.default_deadline_seconds(len(coverage_drafts))
        ))
        yield emit(
            "auditor",
            "stage_started",
            "覆盖审核：核对事实见证，并由代码聚合已审核规则。",
            {"elements": len(coverage_drafts), "deadline_seconds": coverage_deadline},
        )
        coverage_result = coverage_review.review(
            coverage_drafts,
            materials,
            rules,
            crime_id,
            final_findings,
            pending_review,
            issue_links=issue_links,
            fact_registry=fact_registry,
            deadline_seconds=coverage_deadline,
        )
        coverage = coverage_result.coverage
        coverage_state = coverage_result.state
        for item in coverage_result.events:
            yield emit_sub_event(item, "auditor")
        stage_statuses["coverage_review"] = coverage_state
        yield emit(
            "auditor",
            "stage_completed",
            (
                f"覆盖代码聚合结束：状态 {coverage_state}，{len(coverage)} 个要件，"
                f"{len(coverage_result.semantic_uncertainties)} 项语义待核。"
            ),
            {
                "mode": "coverage_aggregation",
                "status": coverage_state,
                "performed": coverage_result.performed,
                "human_approval_required": True,
                "coverage_states": {
                    item.get("element_id", ""): item.get("coverage_state", "unverified")
                    for item in coverage
                },
                "semantic_uncertainties": coverage_result.semantic_uncertainties,
                "calls": coverage_result.calls,
                "error_type": "coverage_incomplete" if coverage_state == "incomplete" else "",
            },
        )

    evidence_by_element = {
        item.get("element_id", ""): item.get("linked_material_ids", []) or []
        for item in coverage
        if item.get("linked_material_ids")
    }
    scoped_metadata = {
        "stage_status": scoped_result.stage_status if scoped_result else {},
        "candidate_status": scoped_result.candidate_status if scoped_result else {},
        "call_records": scoped_result.call_records if scoped_result else [],
        "witness_library": witness_library,
    }
    pairs = find_corroboration_pairs(
        materials,
        evidence_by_element,
        fact_registry=fact_registry,
        review_metadata=scoped_metadata,
    )
    corroboration = [item.to_dict() for item in pairs]
    closure = chain_closure_score(coverage, pairs)
    stage_statuses["corroboration"] = "complete"
    yield emit(
        "corroboration",
        "stage_started",
        f"整理 {len(evidence_by_element)} 个要件关联材料的候选关系。",
        {"elements_with_materials": len(evidence_by_element)},
    )
    yield emit(
        "corroboration",
        "stage_completed",
        f"形成 {len(corroboration)} 组待核材料关联；来源独立性与语义支持未自动认定。",
        {
            "candidate_items": len(corroboration),
            "source_independence": "unverified",
            "closure": closure,
        },
    )

    catalog = FinalResultSnapshot.build(final_findings, pending_review, issue_links).context()
    pending_review = catalog["all_pending"]

    hard_incomplete = any(
        stage_statuses.get(name) == "incomplete"
        for name in ("builder", "scoped_review", "coverage_review", "checkpoint_persistence")
    )
    has_unverified_coverage = any(
        item.get("verdict") is None or item.get("coverage_state") != "aggregated"
        for item in coverage
    )
    if hard_incomplete:
        completion_status = "incomplete"
    elif coverage_state != "complete" or has_unverified_coverage or pending_review:
        completion_status = "unverified"
    else:
        completion_status = "complete"
    stage_statuses["run"] = completion_status

    scoped_snapshot = {
        "performed": scoped_result.performed if scoped_result else False,
        "stage_status": scoped_result.stage_status if scoped_result else {},
        "candidate_status": scoped_result.candidate_status if scoped_result else {},
        "call_records": scoped_result.call_records if scoped_result else [],
        "calls": scoped_result.calls if scoped_result else 0,
        "duplicate_groups": scoped_result.duplicate_groups if scoped_result else [],
        "dedup_decisions": scoped_result.dedup_decisions if scoped_result else [],
        "issue_links": issue_links,
    }
    review_qualifications = {
        item.get("element_id", ""): {
            "rule_status": item.get("review_rule_status", item.get("rule_status", "unreviewed")),
            "coverage_state": item.get("coverage_state", "unverified"),
            "legal_review": "unreviewed_reference"
            if item.get("review_rule_status", item.get("rule_status")) != "reviewable"
            else "human_review_pending",
            "human_approval_required": True,
            "approval_status": "pending",
        }
        for item in coverage
    }
    finding_metadata = {
        finding.finding_id: _finding_reference_metadata(finding, crime, crime_id)
        for finding in final_findings
    }
    snapshot = {
        "schema_version": "pipeline.result_snapshot.v1",
        "run_id": run_id,
        "case_id": case_id,
        "crime_id": crime_id,
        "rule_context": _safe_json(rule_context),
        "completion_status": completion_status,
        "stage_statuses": _safe_json(stage_statuses),
        "human_approval_required": True,
        "approval": {"status": "pending", "required": True},
        "legal_review_status": "human_review_pending",
        "finding_metadata": finding_metadata,
        "check_catalog": _safe_json(reconciler.CHECK_CATALOG),
        "review_qualifications": review_qualifications,
        "scoped_review": _safe_json(scoped_snapshot),
        "coverage": _safe_json(coverage),
        "corroboration": _safe_json(corroboration),
        "closure": _safe_json(closure),
        "pending_review": _safe_json(pending_review),
        "retrieval_hints": _safe_json(retrieval_hints),
        "fact_registry": _safe_json(fact_registry),
        "witness_library": _safe_json(witness_library),
        "model_observations": _safe_json(model_observations),
        "draft_diagnostics": _safe_json(draft_diagnostics),
        **catalog,
    }
    snapshot["snapshot_sha256"] = _snapshot_digest(snapshot)

    models: dict[str, str] = {}
    prompts: dict[str, str] = {}
    if builder_meta.get("provider") and builder_meta.get("model"):
        models["builder"] = f"{builder_meta['provider']}/{builder_meta['model']}"
        if builder_meta.get("prompt_version"):
            prompts["builder"] = str(builder_meta["prompt_version"])
    if scoped_result and scoped_result.provider and scoped_result.model:
        models["scoped_review"] = f"{scoped_result.provider}/{scoped_result.model}"
        prompts["scoped_review"] = str(scoped_result.prompt_version)
    if coverage_result and coverage_result.provider and coverage_result.model:
        models["coverage_review"] = f"{coverage_result.provider}/{coverage_result.model}"
        prompts["coverage_review"] = coverage_review.PROMPT_VERSION
    observed_models: dict[str, str] = {}
    with observation_lock:
        observations_copy = _safe_json(model_observations)
    for item in observations_copy:
        role, provider, model = item.get("role"), item.get("provider"), item.get("model")
        if role and provider and model:
            observed_models.setdefault(str(role), f"{provider}/{model}")
    for role, model in observed_models.items():
        models.setdefault(role, model)

    record = make_record(
        case_id=case_id,
        run_id=run_id,
        crime_id=crime_id,
        models=models,
        prompt_versions=prompts,
        conclusions=final_findings,
        intercepted=intercepted,
        escalation_count=0,
        search_logs=locator.search_logs,
        coverage=coverage,
        pending_review=pending_review,
        corroboration=corroboration,
        closure=closure,
        completion_status=completion_status,
        stage_statuses=stage_statuses,
        fact_registry=fact_registry,
        retrieval_hints=retrieval_hints,
        model_observations=observations_copy,
        result_snapshot=snapshot,
    )
    yield emit(
        "done",
        "run_completed",
        f"案审流程结束：状态 {completion_status}，{len(final_findings)} 条结论，{len(pending_review)} 项待核。",
        {
            "status": completion_status,
            "crime_id": crime_id,
            "finding_count": len(final_findings),
            "pending_count": len(pending_review),
            "snapshot_sha256": snapshot["snapshot_sha256"],
        },
    )
    yield RunOutcome(
        findings=final_findings,
        coverage=coverage,
        record=record,
        search_logs=locator.search_logs,
        corroboration=corroboration,
        closure=closure,
        pending_review=pending_review,
        crime_id=crime_id,
        result_snapshot=snapshot,
        fact_registry=fact_registry,
        completion_status=completion_status,
        stage_statuses=stage_statuses,
        retrieval_hints=retrieval_hints,
        model_observations=observations_copy,
        witness_library=witness_library,
        run_id=run_id,
        case_id=case_id,
        review_metadata=scoped_snapshot,
    )


def review(
    materials: list[dict],
    rules: dict,
    crime_id: str,
    case_id: str,
    fixture: dict | None = None,
    mock: bool = False,
):
    """Collect the shared iterator for CLI and older tuple callers."""
    events: list[PipelineEvent] = []
    outcome: RunOutcome | None = None
    for item in review_iter(
        materials,
        rules,
        crime_id,
        case_id,
        fixture=fixture,
        mock=mock,
        scoped_review_enabled=True,
        functional_builder_enabled=True,
    ):
        if isinstance(item, PipelineEvent):
            events.append(item)
        else:
            outcome = item
    if outcome is None:
        raise RuntimeError("review_iter ended without a RunOutcome")
    return outcome.findings, outcome.coverage, events, outcome.record, outcome.search_logs


def datetime_now_ts() -> float:
    return time.time()
