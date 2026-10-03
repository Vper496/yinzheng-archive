"""确定性审核护栏：校验规则归属、引用定位与真实检索日志。"""

from __future__ import annotations

from pathlib import Path

from ..schemas import Finding, PipelineEvent, SearchLog
from .reconciler import CHECK_CATALOG

_REVIEW_RULES_PATH = (
    Path(__file__).resolve().parents[2] / "data/standards/evidence_review_rules.yaml"
)


def _load_review_rules() -> dict:
    """Load optional reference material without treating it as an applied review."""
    try:
        import yaml

        return yaml.safe_load(_REVIEW_RULES_PATH.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


class Auditor:
    def __init__(
        self,
        rules: dict,
        crime_id: str,
        search_logs: list[SearchLog],
        materials: list[dict] | None = None,
    ):
        self.rules = rules
        self.crime_id = crime_id
        self.logs_by_id = {log.log_id: log for log in search_logs}
        self.review_rules = _load_review_rules().get("evidence_types") or {}
        self.materials = materials or []
        self.mat_by_id = {m.get("material_id"): m for m in self.materials}
        # Retain the attribute for older callers, but doc_type cannot compile a
        # legal evidence category or an applied category-specific semantic review.
        self.review_context = ""

    def evidence_types(self, materials: list[dict]) -> list[str]:
        """Compatibility method: no legal category is inferred from parser labels."""
        return []

    @staticmethod
    def source_document_types(materials: list[dict]) -> list[str]:
        """Return raw parser labels under their own name, separate from legal types."""
        seen: list[str] = []
        for material in materials:
            doc_type = material.get("doc_type")
            if isinstance(doc_type, str) and doc_type and doc_type not in seen:
                seen.append(doc_type)
        return seen

    def review_points_for(self, cited_material_ids: list[str]) -> dict:
        """Compatibility payload makes clear that reference points were not applied."""
        del cited_material_ids
        return {
            "evidence_types": [],
            "review_points": [],
            "review_reference_status": (
                "available_not_applied" if self.review_rules else "unavailable"
            ),
        }

    def review(self, findings: list[Finding]) -> tuple[list[Finding], int, list[PipelineEvent]]:
        events: list[PipelineEvent] = []
        passed: list[Finding] = []
        intercepted = 0
        seq = 1

        for finding in findings:
            reasons: list[str] = []

            check = CHECK_CATALOG.get(finding.rule_ref)
            if not self._valid_rule_ref(finding.rule_ref) or (
                check and finding.type not in check["allowed_types"]
            ):
                reasons.append(f"规则引用无效：{finding.rule_ref}")

            if finding.type == "gap":
                if not self._valid_log_ids(finding.search_log_ids):
                    reasons.append("检索日志引用缺失或不存在（防伪造校验）")
                if finding.statement and not finding.statement.startswith("在已检索范围内未发现"):
                    reasons.append("gap 类 statement 未按规定口径开头")
                finding.citations = []
            else:
                if not finding.citations:
                    reasons.append("无任何引用")
                for citation in finding.citations:
                    if not citation.is_verified:
                        reasons.append(f"引用未通过定位：{citation.quoted_text[:20]}…")

            reference_status = (
                "available_not_applied" if self.review_rules else "unavailable"
            )
            if reasons:
                intercepted += 1
                events.append(
                    PipelineEvent(
                        seq=seq,
                        stage="auditor",
                        event_type="finding_intercepted",
                        payload={
                            "type": finding.type,
                            "rule_ref": finding.rule_ref,
                            "check_reference": check,
                            "statement_head": finding.statement[:24],
                            "reasons": reasons,
                            "evidence_types": [],
                            "review_points": [],
                            "review_reference_status": reference_status,
                        },
                        message=(
                            f"拦截 [{finding.type}] {finding.statement[:24]}… ← "
                            f"{'；'.join(reasons)}"
                        ),
                    )
                )
            else:
                passed.append(finding)
                events.append(
                    PipelineEvent(
                        seq=seq,
                        stage="auditor",
                        event_type="finding_released",
                        payload={
                            "type": finding.type,
                            "rule_ref": finding.rule_ref,
                            "check_reference": check,
                            "statement_head": finding.statement[:24],
                            "evidence_types": [],
                            "review_points": [],
                            "review_reference_status": reference_status,
                        },
                        message=f"放行 [{finding.type}] {finding.statement[:24]}…",
                    )
                )
            seq += 1

        reference_status = "available_not_applied" if self.review_rules else "unavailable"
        events.append(
            PipelineEvent(
                seq=seq,
                stage="auditor",
                event_type="stage_completed",
                payload={
                    "released": len(passed),
                    "intercepted": intercepted,
                    "review_basis": {
                        "evidence_types": [],
                        "source_doc_types": self.source_document_types(self.materials),
                        "review_reference_status": reference_status,
                        "available_reference_types": sorted(self.review_rules),
                        "context_chars": 0,
                    },
                },
                message=f"复核完成：放行 {len(passed)} 条，拦截 {intercepted} 条",
            )
        )
        return passed, intercepted, events

    def _valid_rule_ref(self, rule_ref: str) -> bool:
        """Validate that a rule reference names an element of this case's rule table."""
        if not isinstance(rule_ref, str):
            return False
        if rule_ref in CHECK_CATALOG:
            return True
        prefix = f"R-{self.crime_id}-"
        if not rule_ref.startswith(prefix):
            return False
        element_id = rule_ref[len(prefix) :]
        if not element_id:
            return False
        crime_rules = self.rules.get(self.crime_id, {})
        elements = {element.get("element_id") for element in crime_rules.get("elements", [])}
        return element_id in elements

    def _valid_log_ids(self, log_ids: list[str]) -> bool:
        """Gap grounding requires real infrastructure-issued search-log IDs."""
        if not log_ids:
            return False
        return all(log_id in self.logs_by_id for log_id in log_ids)
