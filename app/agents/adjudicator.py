"""印证 · Adjudicator（裁决者）— 刘政地盘。

职责：
  1) 诊断 Builder 覆盖草稿的结构完整性；最终覆盖由主链末端聚合
  2) 去重明确相同的问题并记录别名
  3) 按严重度排序；不触发额外模型判断或严重度升级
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
_OBJECT_ANCHOR_RE = re.compile(
    r"(?:[甲乙丙丁戊己庚辛壬癸](?:公司账户|账户|账号|公司|设备|平板|手机|电脑|车辆|银行卡)|"
    r"[\u4e00-\u9fff]{1,2}某(?:公司账户|账户|账号|公司|设备|平板|手机|电脑|车辆|银行卡)?|"
    r"尾号\s*[A-Za-z0-9*Xx]{2,}|"
    r"(?:设备编号|序列号|合同编号|流水号)\s*[A-Za-z0-9*-]{2,}|"
    r"[A-Za-z]{1,4}-\d{1,6}|"
    r"[\u4e00-\u9fff]{1,4}(?:平板|手机|电脑|硬盘|银行卡|车辆))",
    re.IGNORECASE,
)
_GENERIC_OBJECT_ANCHORS = {"涉案账户", "本案账户", "相关账户", "同一账户", "该账户", "账户"}
_DIRECTION_TERMS = {
    "in": ("资金流入", "流入", "转入", "入账", "汇入", "收款"),
    "out": ("资金流出", "流出", "转出", "出账", "汇出", "付款"),
}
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
        # 保留旧参数以兼容调用方；只有含完整金额核心、对象、期间、口径和算术锚点
        # 的新式豁免记录才可生效，旧的“材料对”记录不再具有否决权。
        self.amount_exemptions = amount_exemptions or []
        self.duplicate_aliases: list[dict[str, str]] = []

    def _exempted(self, f: Finding) -> bool:
        if f.type != "conflict" or not self.amount_exemptions or not f.citations:
            return False
        f_mats = {c.material_id for c in f.citations}
        for ex in self.amount_exemptions:
            ex_mats = set(ex.get("materials", []))
            required = [ex.get(key) for key in ("object", "period", "basis", "core")]
            amounts = ex.get("amounts_yuan")
            difference = ex.get("difference_yuan")
            if not ex_mats or not f_mats or not f_mats <= ex_mats:
                continue
            if not all(isinstance(value, str) and value for value in required):
                continue
            if not isinstance(amounts, list) or len(amounts) < 2 or difference is None:
                continue

            normalized = self._normalized_statement(f.statement)
            if any(self._normalized_statement(value) not in normalized for value in required):
                continue
            if not any(term in f.statement for term in ("差额", "差异")):
                continue

            anchors = self._statement_numeric_anchors(f.statement)["amount"]
            try:
                expected_amounts = {
                    f"{format(Decimal(str(value)).normalize(), 'f')}元" for value in amounts
                }
                expected_difference = f"{format(Decimal(str(difference)).normalize(), 'f')}元"
            except Exception:
                continue
            if expected_amounts <= anchors and expected_difference in anchors:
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
    def _finding_object_anchors(finding: Finding) -> set[str]:
        text = "\n".join(
            [finding.statement, *(citation.quoted_text for citation in finding.citations)]
        )
        anchors = {
            re.sub(r"\s+", "", match.group(0)).casefold()
            for match in _OBJECT_ANCHOR_RE.finditer(text)
        }
        return anchors - _GENERIC_OBJECT_ANCHORS

    @staticmethod
    def _statement_directions(statement: str) -> set[str]:
        return {
            direction
            for direction, terms in _DIRECTION_TERMS.items()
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
        left_anchors = cls._statement_numeric_anchors(left.statement)
        right_anchors = cls._statement_numeric_anchors(right.statement)
        for anchor_type, left_values in left_anchors.items():
            right_values = right_anchors[anchor_type]
            if left_values and right_values and left_values != right_values:
                return False

        # 引用部分相同仍不足以证明是同一问题；不同事实方向或独立争点必须保留。
        left_issues = cls._statement_issue_tags(left.statement)
        right_issues = cls._statement_issue_tags(right.statement)
        if left_issues and right_issues and left_issues != right_issues:
            return False

        left_polarity = cls._difference_polarity(left.statement)
        right_polarity = cls._difference_polarity(right.statement)
        if left_polarity and right_polarity and left_polarity != right_polarity:
            return False

        left_topics = cls._statement_topics(left.statement)
        right_topics = cls._statement_topics(right.statement)
        if left_topics and right_topics and left_topics.isdisjoint(right_topics):
            return False

        left_objects = cls._finding_object_anchors(left)
        right_objects = cls._finding_object_anchors(right)
        if left_objects and right_objects and left_objects != right_objects:
            return False

        left_directions = cls._statement_directions(left.statement)
        right_directions = cls._statement_directions(right.statement)
        if left_directions and right_directions and left_directions != right_directions:
            return False

        # Identical normalized prose is still only a duplicate when its cited
        # object, direction, numeric anchors and issue tags agree.
        if left_text == right_text:
            return True
        # gap 没有材料引用；只合并其标点/常见措辞归一后完全相同的重复项。
        if not left_materials:
            return False
        # Paraphrase equivalence belongs to the single semantic dedup pass.
        return False

    def adjudicate(self, findings: list[Finding], coverage: list[dict]):
        """coverage：Builder 的覆盖判定（dict 形式，含 search_log_ids）。"""
        events: list[PipelineEvent] = []
        seq = 1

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
                        message=f"金额豁免否决：{before - len(findings)} 条同对象、期间及口径的金额差异有原文说明",
                    )
                )
                seq += 1

        # 1) 可读完整性诊断：draft/unverified 不能冒充最终覆盖结论。
        # 最终状态由主链末端裁定；这里将缺项和无效见证明确交给调用方。
        rule_elms = {
            e.get("element_id") for e in self.rules.get(self.crime_id, {}).get("elements", [])
        }
        completeness_errors: list[str] = []
        reported_elms: set[str] = set()
        final_elms: set[str] = set()
        unverified_elms: set[str] = set()
        valid_verdicts = {"covered", "partial", "missing", "not_applicable", "disputed"}
        draft_states = {"draft", "unverified", "pending", "incomplete"}
        for cv in coverage:
            element_id = cv.get("element_id")
            if element_id not in rule_elms:
                completeness_errors.append(f"{element_id or '未知'}(要件不在本案规则表内)")
            else:
                reported_elms.add(element_id)

            log_ids = cv.get("search_log_ids") or []
            valid_logs = bool(log_ids)
            if not log_ids:
                completeness_errors.append(f"{element_id or '未知'}(缺检索日志)")
            for lid in log_ids:
                if lid not in self.logs_by_id:
                    valid_logs = False
                    completeness_errors.append(f"{element_id or '未知'}(日志{lid}不存在)")

            verdict = cv.get("verdict")
            state = str(cv.get("review_status") or cv.get("coverage_state") or cv.get("status") or cv.get("state") or "").casefold()
            explicitly_unverified = bool(cv.get("unverified")) or state in draft_states
            if verdict in valid_verdicts and not explicitly_unverified and valid_logs:
                if element_id in rule_elms:
                    final_elms.add(element_id)
            else:
                if element_id in rule_elms:
                    unverified_elms.add(element_id)
                state_label = state or ("draft" if verdict is None else str(verdict))
                completeness_errors.append(
                    f"{element_id or '未知'}(覆盖状态未定:{state_label})"
                )

        missing = sorted(rule_elms - reported_elms)
        for element_id in missing:
            completeness_errors.append(f"{element_id}(未提供覆盖记录)")
        completeness_errors = list(dict.fromkeys(completeness_errors))
        completeness_status = "incomplete" if completeness_errors else "complete"
        completeness = {
            "status": completeness_status,
            "expected_element_ids": sorted(rule_elms),
            "reported_element_ids": sorted(reported_elms),
            "final_verdict_element_ids": sorted(final_elms),
            "unverified_element_ids": sorted(unverified_elms),
            "errors": completeness_errors,
        }

        # 2) 只合并明确相同项；改写表述统一交给之前的语义去重。
        deduped: list[Finding] = []
        self.duplicate_aliases = []
        for f in findings:
            winner = next(
                (existing for existing in deduped if self._same_problem(existing, f)), None
            )
            if winner is None:
                deduped.append(f)
            else:
                self.duplicate_aliases.append(
                    {
                        "statement": f.statement,
                        "rule_ref": f.rule_ref,
                        "canonical_statement": winner.statement,
                        "canonical_rule_ref": winner.rule_ref,
                    }
                )

        # 3) 排序 + 编号
        deduped.sort(key=lambda f: (_SEV_ORDER[f.severity],))
        # finding_id 留给主链统一生成，Adjudicator 只负责问题聚合。

        # The orchestrator owns the final run_completed event after coverage review.
        parts = []
        if completeness_errors:
            parts.append(f"完整性待核：{'；'.join(completeness_errors)}")
        if len(deduped) < len(findings):
            parts.append(f"去重 {len(findings)}→{len(deduped)} 条")
        parts.append(f"裁决完成：输出 {len(deduped)} 条结论（按严重度排序）")
        events.append(
            PipelineEvent(
                seq=seq,
                stage="adjudicator",
                event_type="stage_completed",
                payload={
                    "findings": len(deduped),
                    "status": completeness_status,
                    "completeness_status": completeness_status,
                    "completeness_errors": completeness_errors,
                    "completeness": completeness,
                    "gate_problems": completeness_errors,
                    "dedup_from": len(findings) if len(deduped) < len(findings) else None,
                    "duplicate_aliases": self.duplicate_aliases,
                },
                message="；".join(parts),
            )
        )
        return deduped, events, 0
