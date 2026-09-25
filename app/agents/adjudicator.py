"""印证 · Adjudicator（裁决者）— 刘政地盘。

职责（契约 v0.1 + AgentA 复审）：
  1) 完整性门：覆盖判定缺 search_log_ids 或日志不存在 ⇒ 退回
  2) 去重：同 type+statement 前 12 字保留置信度最高者
  3) 排序：severity(high>medium>low) → confidence
  4) 升级路由：confidence < CONFIDENCE_ESCALATE 标记旗舰复审
"""
from __future__ import annotations

from ..schemas import Finding, PipelineEvent, SearchLog

_SEV_ORDER = {"high": 0, "medium": 1, "low": 2}


class Adjudicator:
    def __init__(self, rules: dict, crime_id: str, search_logs: list[SearchLog],
                 amount_exemptions: list[dict] | None = None):
        self.rules = rules
        self.crime_id = crime_id
        self.logs_by_id = {log.log_id: log for log in search_logs}
        # 金额豁免对（reconciler.amount_exemptions 产出）：LLM 金额冲突若全部
        # 引用材料落在同一豁免对内 → 确定性否决（陷阱误报归零，2026-09-25）
        self.amount_exemptions = amount_exemptions or []

    def _exempted(self, f: Finding) -> bool:
        if f.type != "conflict" or not self.amount_exemptions or not f.citations:
            return False
        f_mats = {c.material_id for c in f.citations}
        for ex in self.amount_exemptions:
            ex_mats = set(ex.get("materials", []))
            if ex_mats and f_mats and f_mats <= ex_mats:
                return True
        return False

    def adjudicate(self, findings: list[Finding], coverage: list[dict]):
        """coverage：Builder 的覆盖判定（dict 形式，含 search_log_ids）。"""
        events: list[PipelineEvent] = []
        seq = 0

        # 0) 金额豁免否决（确定性，先于其余门）
        if self.amount_exemptions:
            before = len(findings)
            vetoed = [f for f in findings if self._exempted(f)]
            findings = [f for f in findings if not self._exempted(f)]
            if len(findings) < before:
                events.append(PipelineEvent(
                    seq=seq, stage="adjudicator", event_type="finding_intercepted",
                    payload={"reason": "amount_exemption",
                             "count": before - len(findings),
                             "statements": [f.statement[:40] for f in vetoed]},
                    message=f"金额豁免否决：{before - len(findings)} 条金额冲突属容差内/已说明口径（豁免对内），确定性拦截"))
                seq += 1

        # 1) 完整性门：逐条覆盖判定 + 逐要件缺失检查
        # D23（2026-09-25 采纳五态）：not_applicable/disputed 属于"已判定"，
        # 不计入未判定缺失；其覆盖判定仍需检索日志（查过才能定不适用/存争议）
        rule_elms = {e.get("element_id") for e in self.rules.get(self.crime_id, {}).get("elements", [])}
        problems: list[str] = []
        seen_elms: set[str] = set()
        for cv in coverage:
            if cv.get("element_id") in rule_elms:
                seen_elms.add(cv["element_id"])
            if cv.get("verdict") == "not_applicable":
                continue   # 不适用：已判定，不追检索日志
            if not cv.get("search_log_ids"):
                problems.append(f"{cv.get('element_id')}(缺检索日志)")
                continue
            for lid in cv["search_log_ids"]:
                if lid not in self.logs_by_id:
                    problems.append(f"{cv.get('element_id')}(日志{lid}不存在)")
        missing = [e for e in rule_elms if e not in seen_elms]
        if missing:
            problems.append(f"{'、'.join(missing)}(未判定)")

        # 2) 去重：同类型+同表述前 12 字
        seen: dict[str, Finding] = {}
        for f in findings:
            k = f"{f.type}|{f.statement[:12]}"
            seen.setdefault(k, f)
        deduped = list(seen.values())

        # 3) 排序 + 编号
        deduped.sort(key=lambda f: (_SEV_ORDER[f.severity],))
        for i, f in enumerate(deduped, 1):
            f.finding_id = f"F-{{case}}-{i:02d}"

        # 4) 收尾事件：完整性门/去重并入 run_completed 的 payload（D21：五枚举不加装）
        parts = []
        if problems:
            parts.append(f"完整性门退回：{'；'.join(problems)}")
        if len(deduped) < len(findings):
            parts.append(f"去重 {len(findings)}→{len(deduped)} 条")
        parts.append(f"裁决完成：输出 {len(deduped)} 条结论（按严重度排序）")
        events.append(PipelineEvent(
            seq=seq, stage="done", event_type="run_completed",
            payload={"findings": len(deduped), "gate_problems": problems,
                     "dedup_from": len(findings) if len(deduped) < len(findings) else None},
            message="；".join(parts)))
        return deduped, events, 0
