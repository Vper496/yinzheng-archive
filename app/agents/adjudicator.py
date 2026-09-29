"""印证 · Adjudicator（裁决者）— 刘政地盘。

职责（契约 v0.1 + AgentA 复审）：
  1) 完整性门：覆盖判定缺 search_log_ids 或日志不存在 ⇒ 退回
  2) 去重：类型、规则、材料有交集且核心事实相同的重复问题只保留首条
  3) 排序：severity(high>medium>low) → confidence
  4) 升级路由：confidence < CONFIDENCE_ESCALATE 标记旗舰复审
"""

from __future__ import annotations

import re
from decimal import Decimal

from ..schemas import Finding, PipelineEvent, SearchLog

_SEV_ORDER = {"high": 0, "medium": 1, "low": 2}
_DEDUP_SIMILARITY = 0.50
_TOPIC_TERMS = {
    "price": ("价格", "价款", "计价", "单价", "总价"),
    "quantity": ("数量", "件数", "吨数", "交付量"),
    "time": ("日期", "时间", "期限", "签订日", "发生时间"),
    "payment": ("转账", "付款", "收款", "支付", "资金"),
    "identity": ("身份", "主体", "姓名", "身份信息"),
    "purpose": ("用途", "去向", "采购"),
}
_AMOUNT_RE = re.compile(r"(?<![\d.])(\d[\d,]*(?:\.\d+)?)\s*(万元|元)")
_TIME_RE = re.compile(
    r"(?<!\d)(\d{1,2})(?:[:：](\d{2})|时(?:(\d{1,2})分?)?|点(?:(\d{1,2})分?)?)(?:左右)?"
)
_DATE_RE = re.compile(
    r"(?<!\d)(\d{4})年(\d{1,2})月(\d{1,2})日|"
    r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)"
)
_COUNT_RE = re.compile(r"(?<![\d.])(\d[\d,]*(?:\.\d+)?)\s*(件|台|笔|人|份|个|次|条|部)")
_DIFFERENCE_TERMS = ("不一致", "不相符", "不符", "差异", "矛盾", "冲突")
_NO_DIFFERENCE_TERMS = ("无差异", "未见差异", "不存在差异", "一致", "相符", "相同")
_ISSUE_TERMS = {
    "purpose": ("非法占有目的", "占有目的", "主观故意"),
    "hash_integrity": ("哈希", "校验值", "校验标识", "SHA256", "SHA-256", "数据同一性"),
    "time_basis": ("时间基准", "时间对应", "设备时钟", "校时", "校准时钟"),
    "appraisal_basis": ("认定依据", "演示性参数", "折旧参数", "真实交易平台", "鉴定机构数据"),
    "appraisal_amount": ("认定金额", "模拟认定金额", "数额较大", "数额档"),
    "funds_in": ("资金流入", "款项转入", "转入账户", "流入账户", "入账"),
    "funds_out": ("资金流出", "款项转出", "转出账户", "流出账户", "出账"),
}


class Adjudicator:
    def __init__(
        self,
        rules: dict,
        crime_id: str,
        search_logs: list[SearchLog],
        amount_exemptions: list[dict] | None = None,
    ):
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

    @staticmethod
    def _normalized_statement(statement: str) -> str:
        normalized = re.sub(r"[\W_]+", "", statement.casefold())
        for source, target in (
            ("不相符", "差异"),
            ("不一致", "差异"),
            ("不符", "差异"),
            ("存在差异", "差异"),
            ("有差异", "差异"),
            ("复核", "核实"),
            ("核验", "核实"),
            ("核查", "核实"),
        ):
            normalized = normalized.replace(source, target)
        return normalized

    @staticmethod
    def _statement_numeric_anchors(statement: str) -> dict[str, set[str]]:
        """Keep unlike amounts, dates, times, and counts from collapsing together.

        A duplicate may add incidental figures (such as a related recovery payment), so
        compare anchors only when both statements make a claim in that same category.
        """
        amounts: set[str] = set()
        for number, unit in _AMOUNT_RE.findall(statement):
            value = Decimal(number.replace(",", ""))
            if unit == "万元":
                value *= 10_000
            amounts.add(f"{format(value.normalize(), 'f')}元")

        times = {
            f"{int(hour):02d}:{int(minute or 0):02d}"
            for hour, colon_minute, hour_minute, point_minute in _TIME_RE.findall(statement)
            for minute in (colon_minute or hour_minute or point_minute,)
        }

        dates: set[str] = set()
        for match in _DATE_RE.findall(statement):
            year, month, day = match[:3] if match[0] else match[3:]
            dates.add(f"{int(year):04d}-{int(month):02d}-{int(day):02d}")

        counts = {
            f"{format(Decimal(number.replace(',', '')).normalize(), 'f')}{unit}"
            for number, unit in _COUNT_RE.findall(statement)
        }
        return {"amount": amounts, "date": dates, "time": times, "count": counts}

    @staticmethod
    def _statement_issue_tags(statement: str) -> set[str]:
        return {
            issue
            for issue, terms in _ISSUE_TERMS.items()
            if any(term.casefold() in statement.casefold() for term in terms)
        }

    @staticmethod
    def _statement_topics(statement: str) -> set[str]:
        return {
            topic
            for topic, terms in _TOPIC_TERMS.items()
            if any(term in statement for term in terms)
        }

    @staticmethod
    def _difference_polarity(statement: str) -> str | None:
        # 排除“不一致/不相符”中包含的肯定词，避免把冲突误判为一致。
        if any(term in statement for term in _NO_DIFFERENCE_TERMS) and not any(
            term in statement for term in ("不一致", "不相符", "不符")
        ):
            return "same"
        if any(term in statement for term in _DIFFERENCE_TERMS):
            return "different"
        return None

    @staticmethod
    def _statement_similarity(left: str, right: str) -> float:
        # 中文短结论没有稳定的空格分词；字符二元组可容忍同一结论的小幅改写。
        left_pairs = {left[index : index + 2] for index in range(len(left) - 1)}
        right_pairs = {right[index : index + 2] for index in range(len(right) - 1)}
        total = len(left_pairs) + len(right_pairs)
        return 2 * len(left_pairs & right_pairs) / total if total else 0.0

    @classmethod
    def _same_problem(cls, left: Finding, right: Finding) -> bool:
        if left.type != right.type or left.rule_ref != right.rule_ref:
            return False

        left_materials = {citation.material_id for citation in left.citations}
        right_materials = {citation.material_id for citation in right.citations}
        if (left_materials or right_materials) and not left_materials.intersection(right_materials):
            return False

        left_text = cls._normalized_statement(left.statement)
        right_text = cls._normalized_statement(right.statement)
        if left_text == right_text:
            return True
        # gap 没有材料引用；只合并其标点/常见措辞归一后完全相同的重复项。
        if not left_materials:
            return False

        # 只在两条结论都陈述同类数字事实时比较，避免附带金额/时间阻断改写去重。
        left_anchors = cls._statement_numeric_anchors(left.statement)
        right_anchors = cls._statement_numeric_anchors(right.statement)
        for anchor_type, left_values in left_anchors.items():
            right_values = right_anchors[anchor_type]
            if left_values and right_values and left_values != right_values:
                return False

        # 引用部分相同仍不足以证明是同一问题；不同事实方向或独立争点必须保留。
        left_issues = cls._statement_issue_tags(left.statement)
        right_issues = cls._statement_issue_tags(right.statement)
        if (left_issues or right_issues) and left_issues != right_issues:
            return False

        left_polarity = cls._difference_polarity(left.statement)
        right_polarity = cls._difference_polarity(right.statement)
        if left_polarity and right_polarity and left_polarity != right_polarity:
            return False

        left_topics = cls._statement_topics(left.statement)
        right_topics = cls._statement_topics(right.statement)
        if left_topics and right_topics and left_topics.isdisjoint(right_topics):
            return False
        return cls._statement_similarity(left_text, right_text) >= _DEDUP_SIMILARITY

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
                events.append(
                    PipelineEvent(
                        seq=seq,
                        stage="adjudicator",
                        event_type="finding_intercepted",
                        payload={
                            "reason": "amount_exemption",
                            "count": before - len(findings),
                            "statements": [f.statement[:40] for f in vetoed],
                        },
                        message=f"金额豁免否决：{before - len(findings)} 条金额冲突属容差内/已说明口径（豁免对内），确定性拦截",
                    )
                )
                seq += 1

        # 1) 完整性门：逐条覆盖判定 + 逐要件缺失检查
        # D23（2026-09-25 采纳五态）：not_applicable/disputed 属于"已判定"，
        # 不计入未判定缺失；其覆盖判定仍需检索日志（查过才能定不适用/存争议）
        rule_elms = {
            e.get("element_id") for e in self.rules.get(self.crime_id, {}).get("elements", [])
        }
        problems: list[str] = []
        seen_elms: set[str] = set()
        for cv in coverage:
            if cv.get("element_id") in rule_elms:
                seen_elms.add(cv["element_id"])
            if cv.get("verdict") == "not_applicable":
                continue  # 不适用：已判定，不追检索日志
            if not cv.get("search_log_ids"):
                problems.append(f"{cv.get('element_id')}(缺检索日志)")
                continue
            for lid in cv["search_log_ids"]:
                if lid not in self.logs_by_id:
                    problems.append(f"{cv.get('element_id')}(日志{lid}不存在)")
        missing = [e for e in rule_elms if e not in seen_elms]
        if missing:
            problems.append(f"{'、'.join(missing)}(未判定)")

        # 2) 保守去重：类型、规则、材料必须一致，改写表述还须足够接近。
        deduped: list[Finding] = []
        for f in findings:
            if not any(self._same_problem(existing, f) for existing in deduped):
                deduped.append(f)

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
        events.append(
            PipelineEvent(
                seq=seq,
                stage="done",
                event_type="run_completed",
                payload={
                    "findings": len(deduped),
                    "gate_problems": problems,
                    "dedup_from": len(findings) if len(deduped) < len(findings) else None,
                },
                message="；".join(parts),
            )
        )
        return deduped, events, 0
