"""印证 · Auditor（审计者）— 壁垒组件之二：幻觉护栏 + 证据分类审查知识层。

对 Builder 产出的每条 Finding 执行（契约 v0.1 + AgentA 复审 Q4 修正 + 语义仲裁裁决 B）：
  gap 类   ：rule_ref 必须存在于规则表 + search_log_ids 必须真实存在于检索账本
             （hits 可空——零命中是 gap 的最强证据形式，D19）+ statement 口径开头校验
  其余类型 ：claim 态 Citation 必须全部定位成功（调用方经 Locator 替换为 verified）
拦截是机制化的：任何一项不过 ⇒ 整条 Finding 不得输出（不信任模型自我声明）。

D27（2026-09-25）：加载《八类法定证据审查细则》作为复核参照知识层——
Auditor 按结论关联的证据类型（doc_type → 刑诉法50条八类），将对应审查要点
附加到拦截/放行事件的 payload 中，供前端展示"审了什么"。

接入方式（AgentA 复审 #1 修正，2026-09-27）：本细则层曾"只有定义、没有调用"
（_review_context 无人调用 = 死代码）。现改为**构造即编译**——Auditor 在
__init__ 收到卷宗 materials 后立刻解析出 review_context，随后
  · 每条结论的事件 payload 携带 review_points_for(该结论所引材料) 的审查要点；
  · stage_completed 汇总卷宗实际证据类型与依据长度。
即：细则层与结论同生同灭地走完审核环节，而非停在模块里。注意本层是
**复核参照**（回答"按什么标准审的"），不参与放行判定——放行仍由引用定位与
日志对账等确定性条件决定，避免用知识注入改变门禁口径。
"""

from __future__ import annotations

from pathlib import Path

from ..schemas import Finding, PipelineEvent, SearchLog

_REVIEW_RULES_PATH = (
    Path(__file__).resolve().parents[2] / "data/standards/evidence_review_rules.yaml"
)

_DOC_TYPE_TO_EVIDENCE = {
    "讯问笔录": "犯罪嫌疑人被告人供述和辩解",
    "询问笔录": "被害人陈述",
    "司法审计报告": "鉴定意见",
    "价格认定书": "鉴定意见",
    "合同": "书证",
    "发票": "书证",
    "银行流水": "书证",
    "提取笔录": "视听资料电子数据",
}


def _load_review_rules() -> dict:
    """加载八类法定证据审查细则（D27 分类审查层）。文件缺失返回空 dict。"""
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
        # D27 分类审查参照层：构造即解析卷宗实际证据类型的审查要点——
        # 一次编译，随后每条结论的放行/拦截事件都带上"本条按哪些要点审的"。
        self.review_context = self._review_context(self.materials)

    def evidence_types(self, materials: list[dict]) -> list[str]:
        """卷宗实际涉及的法定证据八类（保持卷宗内首次出现顺序）。"""
        seen: list[str] = []
        for m in materials:
            ev = _DOC_TYPE_TO_EVIDENCE.get(m.get("doc_type", ""))
            if ev is None:
                continue
            if ev not in seen:
                seen.append(ev)
        return seen

    def _review_context(self, materials: list[dict]) -> str:
        """按卷宗 doc_type 返回对应八类审查要点（ Auditor 复核参照知识层）。"""
        lines = []
        for ev in self.evidence_types(materials):
            spec = self.review_rules.get(ev)
            if spec:
                lines.append(f"【{ev}】{'；'.join(spec.get('review_points', []))}")
        return "\n".join(lines)

    def review_points_for(self, cited_material_ids: list[str]) -> dict:
        """结论所引材料的证据类型 → 审查要点（供事件 payload 展示"审了什么"）。

        只取该结论真正引到的材料类型——审查依据与结论一一对应，
        不用整卷要点淹没单条结论。
        """
        types: list[str] = []
        for mid in cited_material_ids:
            m = self.mat_by_id.get(mid)
            if m is None:
                continue
            ev = _DOC_TYPE_TO_EVIDENCE.get(m.get("doc_type", ""))
            if ev is None:
                continue
            if ev not in types:
                types.append(ev)
        points: list[str] = []
        for ev in types:
            spec = self.review_rules.get(ev)
            if spec:
                points.extend(spec.get("review_points", [])[:3])
        return {"evidence_types": types, "review_points": points[:6]}

    def review(self, findings: list[Finding]) -> tuple[list[Finding], int, list[PipelineEvent]]:
        events: list[PipelineEvent] = []
        passed: list[Finding] = []
        intercepted = 0
        seq = 0

        for f in findings:
            seq += 1
            reasons: list[str] = []

            # 每类 Finding 都必须指向本案规则表中的要件，不能只检查 gap。
            if not self._valid_rule_ref(f.rule_ref):
                reasons.append(f"规则引用无效：{f.rule_ref}")

            if f.type == "gap":
                # gap 类：无原文可引，grounding = 规则引用 + 真实检索日志 + 口径开头
                if not self._valid_log_ids(f.search_log_ids):
                    reasons.append("检索日志引用缺失或不存在（防伪造校验）")
                if f.statement and not f.statement.startswith("在已检索范围内未发现"):
                    reasons.append("gap 类 statement 未按规定口径开头")
                f.citations = []
            else:
                # conflict/procedure：claim 态引用须全部定位成功（已由 Locator 替换为 verified）
                if not f.citations:
                    reasons.append("无任何引用")
                for cit in f.citations:
                    if not cit.is_verified:
                        reasons.append(f"引用未通过定位：{cit.quoted_text[:20]}…")

            # D27：本条结论按哪些法定证据类型的审查要点复核（与结论同生同灭，随事件外发）
            basis = self.review_points_for([c.material_id for c in f.citations])

            if reasons:
                intercepted += 1
                events.append(
                    PipelineEvent(
                        seq=seq,
                        stage="auditor",
                        event_type="finding_intercepted",
                        payload={
                            "type": f.type,
                            "statement_head": f.statement[:24],
                            "reasons": reasons,
                            **basis,
                        },
                        message=f"拦截 [{f.type}] {f.statement[:24]}… ← {';'.join(reasons)}",
                    )
                )
            else:
                passed.append(f)
                events.append(
                    PipelineEvent(
                        seq=seq,
                        stage="auditor",
                        event_type="finding_released",
                        payload={"type": f.type, "statement_head": f.statement[:24], **basis},
                        message=f"放行 [{f.type}] {f.statement[:24]}…",
                    )
                )
            seq += 1

        events.append(
            PipelineEvent(
                seq=seq,
                stage="auditor",
                event_type="stage_completed",
                payload={
                    "released": len(passed),
                    "intercepted": intercepted,
                    "review_basis": {
                        "evidence_types": self.evidence_types(self.materials),
                        "context_chars": len(self.review_context),
                    },
                },
                message=f"复核完成：放行 {len(passed)} 条，拦截 {intercepted} 条"
                f"（分类审查依据 {len(self.review_context)} 字符已随行复核）",
            )
        )
        return passed, intercepted, events

    def _valid_rule_ref(self, rule_ref: str) -> bool:
        """rule_ref 形如 R-crime224-elm3：校验 crime 与 elm 均在规则表内。"""
        if not isinstance(rule_ref, str):
            return False
        prefix = f"R-{self.crime_id}-"
        if not rule_ref.startswith(prefix):
            return False
        elm = rule_ref[len(prefix) :]
        if not elm:
            return False
        crime_rules = self.rules.get(self.crime_id, {})
        elms = {e.get("element_id") for e in crime_rules.get("elements", [])}
        return elm in elms

    def _valid_log_ids(self, log_ids: list[str]) -> bool:
        """gap 类 grounding：引用的日志必须真实存在于检索账本（语义仲裁裁决 B，2026-09-23）。

        hits 可为空——零命中恰是"在已检索范围内未发现"的最强证据形式；反伪造保证
        由"日志由基础设施落账"承载（Q4），与命中数无关。原"命中非空"条款废止。
        """
        if not log_ids:
            return False
        return all(lid in self.logs_by_id for lid in log_ids)
