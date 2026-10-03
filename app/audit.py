"""印证 · 审计日志 — 壁垒组件之四。

每次案审生成可导出、可验真的审计记录：模型清单、提示词版本、
结论集 SHA-256、拦截/升级计数。"每一次 AI 审查都有据可查。"
"""
from __future__ import annotations

import hashlib
import json

from .schemas import AuditRecord, Finding, SearchLog


def conclusions_digest(conclusions: list[Finding]) -> str:
    """结论集摘要：排序后整体 SHA-256——任何一条改动都会改变哈希。"""
    payload = json.dumps(
        [c.model_dump() for c in sorted(conclusions, key=lambda x: (x.type, x.statement))],
        ensure_ascii=False, sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def make_record(
    case_id: str,
    models: dict[str, str],
    prompt_versions: dict[str, str],
    conclusions: list[Finding],
    intercepted: int,
    escalation_count: int = 0,
    search_logs: list[SearchLog] | None = None,
    *,
    run_id: str = "",
    crime_id: str = "",
    coverage: list[dict] | None = None,
    pending_review: list[dict] | None = None,
    corroboration: list[dict] | None = None,
    closure: dict | None = None,
    completion_status: str = "incomplete",
    stage_statuses: dict[str, str] | None = None,
    fact_registry: dict | None = None,
    retrieval_hints: list[dict] | None = None,
    model_observations: list[dict] | None = None,
    result_snapshot: dict | None = None,
) -> AuditRecord:
    return AuditRecord(
        case_id=case_id,
        run_id=run_id,
        crime_id=crime_id,
        models=models,
        prompt_versions=prompt_versions,
        conclusions_sha256=conclusions_digest(conclusions),
        finding_count=len(conclusions),
        intercepted=intercepted,
        escalation_count=escalation_count,
        search_logs=search_logs or [],
        coverage=coverage or [],
        pending_review=pending_review or [],
        corroboration=corroboration or [],
        closure=closure or {},
        completion_status=completion_status,
        stage_statuses=stage_statuses or {},
        fact_registry=fact_registry,
        retrieval_hints=retrieval_hints or [],
        model_observations=model_observations or [],
        result_snapshot=result_snapshot or {},
        human_approval_required=True,
        approval_status="pending",
    )
