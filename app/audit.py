"""印证 · 审计日志 — 壁垒组件之四。

每次案审生成可导出、可验真的审计记录：模型清单、提示词版本、
结论集 SHA-256、拦截/升级计数。"每一次 AI 审查都有据可查。"
"""
from __future__ import annotations

import hashlib
import json

from .schemas import AuditRecord, Finding


def conclusions_digest(conclusions: list[Conclusion]) -> str:
    """结论集摘要：排序后整体 SHA-256——任何一条改动都会改变哈希。"""
    payload = json.dumps(
        [c.model_dump() for c in sorted(conclusions, key=lambda x: (x.type, x.statement))],
        ensure_ascii=False, sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def make_record(case_id: str, models: dict[str, str], prompt_versions: dict[str, str],
                conclusions: list[Conclusion], intercepted: int, escalation_count: int = 0,
                search_logs: list | None = None) -> AuditRecord:
    return AuditRecord(
        case_id=case_id,
        models=models,
        prompt_versions=prompt_versions,
        conclusions_sha256=conclusions_digest(conclusions),
        finding_count=len(conclusions),
        intercepted=intercepted,
        escalation_count=escalation_count,
        search_logs=search_logs or [],
    )
