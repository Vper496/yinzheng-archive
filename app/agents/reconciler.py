"""确定性核对候选。

只有能从同一对象、期间和口径的明确原文中验证的事实才生成候选；单词未命中、
材料分类或整段最大数字都不能证明一项事实全卷缺失或形成金额差异。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

from ..schemas import Finding, dimension_of

AMOUNT_RE = re.compile(r"(?<![\d.])(\d[\d,]*(?:\.\d+)?)\s*(万元|元)")
_TOTAL_RE = re.compile(r"(合计|总计|共计|总额)\s*[:：]?\s*$")
_DATE = r"\d{4}年\d{1,2}月(?:\d{1,2}日)?|\d{4}[-/.]\d{1,2}[-/.]\d{1,2}"
_DATE_RANGE_RE = re.compile(rf"({_DATE})\s*(?:至|到|[-—~～])\s*({_DATE})")
_OBJECT_RE = re.compile(
    r"([\u4e00-\u9fffA-Za-z0-9*Xx-]{1,12}(?:尾号\d{2,}|账户|账号|公司|被害人|收款人|付款人|合同|项目|设备))"
)
_GENERIC_OBJECTS = {"涉案账户", "本案账户", "相关账户", "同一账户", "该账户", "被害人", "收款人", "付款人"}
_BASIS_TERMS = {
    "转账": ("转账", "转入", "转出"),
    "入账": ("入账", "到账"),
    "收款": ("收款", "收取"),
    "支付": ("支付", "付款", "缴纳"),
    "合同价": ("合同价", "合同金额", "合同约定"),
    "认定金额": ("认定金额", "认定数额"),
}
_HASH_VALUE_RE = re.compile(
    r"(?:完整性校验值|校验值|MD5|SHA(?:-?1|-?256)?|哈希(?:值)?)[^。；\n]{0,16}?"
    r"(?:为|[:：=])\s*([A-Za-z0-9][A-Za-z0-9_-]{5,})",
    re.IGNORECASE,
)
_SEAL_MEDIA_RE = re.compile(
    r"(?:原始.{0,8}(?:存储介质|介质|载体|硬盘|磁盘|设备).{0,16}封存|"
    r"封存.{0,16}原始.{0,8}(?:存储介质|介质|载体|硬盘|磁盘|设备))"
)
_FREEZE_DURATION_RE = re.compile(
    r"(?:冻结期限|冻结期|期限)\s*(?:为|[:：])?\s*"
    r"(?:\d+|[零一二三四五六七八九十百]+)\s*(?:日|天|个月|月|年)"
    r"|冻结(?:期限|期)?\s*(?:为|[:：])?\s*"
    r"(?:\d+|[零一二三四五六七八九十百]+)\s*(?:日|天|个月|月|年)"
)
_FREEZE_AMOUNT_RE = re.compile(
    r"(?:冻结(?:财产)?(?:金额|数额)|冻结上限)\s*(?:为|[:：])?\s*"
    r"\d[\d,]*(?:\.\d+)?\s*(?:万元|元)"
)
_FREEZE_DATE_PERIOD_TERMS = (
    "冻结期限",
    "冻结期",
    "冻结期间",
    "冻结起止日期",
    "冻结日期范围",
    "冻结时段",
)
_NAME_FIELD_RE = re.compile(r"提取人(?:员)?\s*[：:]\s*([^。；;\n]{1,80})")
_SINGLE_OR_LISTED_NAMES_RE = re.compile(
    r"[\u4e00-\u9fff]{2,3}(?:\s*(?:[、,，和与及])\s*[\u4e00-\u9fff]{2,3})*"
)
_RECONCILIATION_WORDS = ("差额", "差异")
_CAUSAL_WORDS = ("系", "由于", "因为", "原因", "所致")

# These identifiers describe reproducible checks, not reviewed crime elements.
# Existing legal labels are references awaiting legal review, never proof of a defect.
CHECK_CATALOG = {
    "C-RECON-AMOUNT": {"allowed_types": ["conflict"], "legal_basis": "金额勾稽", "legal_review": "unreviewed_reference"},
    "C-RECON-INTEGRITY": {"allowed_types": ["procedure"], "legal_basis": "两高一部电子数据规定第5条", "legal_review": "unreviewed_reference"},
    "C-RECON-EXTRACTOR": {"allowed_types": ["procedure"], "legal_basis": "两高一部电子数据规定第7条", "legal_review": "unreviewed_reference"},
    "C-RECON-FREEZE": {"allowed_types": ["procedure"], "legal_basis": "公安部令第159号第239条", "legal_review": "unreviewed_reference"},
}


@dataclass(frozen=True)
class _AmountFact:
    amount_yuan: Decimal
    quote: str
    material: dict
    object_anchor: str
    period_anchor: str
    basis: str
    total_core: str
    scope_context: str

    @property
    def scope_key(self) -> tuple[str, str, str, str, str]:
        return (
            self.object_anchor,
            self.period_anchor,
            self.basis,
            self.total_core,
            self.scope_context,
        )


def _groups_by_source_file(materials: list[dict]) -> list[list[dict]]:
    groups: dict[str, list[dict]] = {}
    for material in materials:
        path = str(material.get("source_file") or "").replace("\\", "/").casefold()
        key = path or f"__material__:{material.get('material_id', id(material))}"
        groups.setdefault(key, []).append(material)
    return list(groups.values())


def _full_file_text(materials: list[dict]) -> str:
    return "\n".join(str(material.get("text") or "") for material in materials)


def _mk(
    finding_id: str,
    ftype: str,
    statement: str,
    severity: str,
    material_id: str,
    quoted: str,
    rule_ref: str,
    remediation: str,
    related_citations: list[tuple[str, str]] | None = None,
) -> dict:
    citations = [{"material_id": material_id, "quoted_text": quoted}]
    citations.extend(
        {"material_id": related_id, "quoted_text": related_quote}
        for related_id, related_quote in related_citations or []
    )
    return {
        "check_id": finding_id,
        "type": ftype,
        "dimension": dimension_of(ftype),
        "statement": statement,
        "severity": severity,
        "rule_ref": f"C-{finding_id}",
        "legal_basis": rule_ref,
        "legal_review": "unreviewed_reference",
        "citations": citations,
        "search_log_ids": [],
        "remediation": remediation,
        "source": "reconciler",
    }


def _amount_yuan(raw_number: str, unit: str) -> Decimal:
    amount = Decimal(raw_number.replace(",", ""))
    return amount * Decimal("10000") if unit == "万元" else amount


def _format_yuan(amount: Decimal) -> str:
    return format(amount.normalize(), ",f")


def _scope_anchors(clause: str, total_start: int) -> tuple[str, str, str] | None:
    prefix = clause[:total_start]
    objects = [match.group(1) for match in _OBJECT_RE.finditer(prefix)]
    objects = [obj for obj in dict.fromkeys(objects) if obj not in _GENERIC_OBJECTS]
    if len(objects) != 1:
        return None

    periods = list(_DATE_RANGE_RE.finditer(clause))
    if len(periods) != 1:
        return None
    period = periods[0].group(0)

    bases = [
        name
        for name, terms in _BASIS_TERMS.items()
        if any(term in clause for term in terms)
    ]
    if len(bases) != 1:
        return None
    return objects[0], period, bases[0]


def _scope_context(clause: str) -> str:
    without_amounts = AMOUNT_RE.sub("金额锚点", clause)
    for label in (
        "司法审计报告",
        "审计报告",
        "审计意见",
        "经审计",
        "统计表",
        "统计口径",
        "统计材料",
        "审计口径",
        "侦查阶段",
    ):
        without_amounts = without_amounts.replace(label, "")
    return re.sub(r"[\W_]+", "", without_amounts.casefold())


def _amount_facts(material: dict) -> list[_AmountFact]:
    facts: list[_AmountFact] = []
    text = str(material.get("text") or "")
    for clause in re.split(r"[。；;\n\r]+", text):
        amount_matches = list(AMOUNT_RE.finditer(clause))
        if len(amount_matches) != 1:
            continue
        amount_match = amount_matches[0]
        total_match = _TOTAL_RE.search(clause[: amount_match.start()])
        if total_match is None:
            continue
        anchors = _scope_anchors(clause, total_match.start())
        if anchors is None:
            continue
        object_anchor, period_anchor, basis = anchors
        facts.append(
            _AmountFact(
                amount_yuan=_amount_yuan(*amount_match.groups()),
                quote=clause,
                material=material,
                object_anchor=object_anchor,
                period_anchor=period_anchor,
                basis=basis,
                total_core=total_match.group(1),
                scope_context=_scope_context(clause),
            )
        )
    return facts


def _facts_by_scope(materials: list[dict]) -> dict[tuple[str, str, str, str, str], _AmountFact]:
    grouped: dict[tuple[str, str, str, str, str], list[_AmountFact]] = {}
    for material in materials:
        for fact in _amount_facts(material):
            grouped.setdefault(fact.scope_key, []).append(fact)

    unique: dict[tuple[str, str, str, str, str], _AmountFact] = {}
    for scope_key, facts in grouped.items():
        amounts = {fact.amount_yuan for fact in facts}
        if len(amounts) == 1:
            unique[scope_key] = facts[0]
    return unique


def _basis_for_clause(clause: str) -> str | None:
    bases = [
        name
        for name, terms in _BASIS_TERMS.items()
        if any(term in clause for term in terms)
    ]
    return bases[0] if len(bases) == 1 else None


def _has_scoped_explanation(
    materials: list[dict], fact: _AmountFact, difference: Decimal
) -> bool:
    for material in materials:
        for clause in re.split(r"[。；;\n\r]+", str(material.get("text") or "")):
            if not any(word in clause for word in _RECONCILIATION_WORDS):
                continue
            if not any(word in clause for word in _CAUSAL_WORDS):
                continue
            if fact.object_anchor not in clause or fact.period_anchor not in clause:
                continue
            if _basis_for_clause(clause) != fact.basis:
                continue
            stated_amounts = {
                _amount_yuan(number, unit) for number, unit in AMOUNT_RE.findall(clause)
            }
            if difference in stated_amounts:
                return True
    return False


def _amount_comparisons(materials: list[dict]) -> list[dict]:
    groups = _groups_by_source_file(materials)
    statistics = [
        group
        for group in groups
        if any("统计" in str(material.get("title") or "") for material in group)
    ]
    audits = [
        group
        for group in groups
        if any(
            material.get("doc_type") == "司法审计报告"
            or "审计" in str(material.get("title") or "")
            for material in group
        )
    ]
    comparisons: list[dict] = []
    for stat_group in statistics:
        stat_facts = _facts_by_scope(stat_group)
        for audit_group in audits:
            if stat_group is audit_group:
                continue
            audit_facts = _facts_by_scope(audit_group)
            for scope_key in stat_facts.keys() & audit_facts.keys():
                stat_fact = stat_facts[scope_key]
                audit_fact = audit_facts[scope_key]
                difference = abs(stat_fact.amount_yuan - audit_fact.amount_yuan)
                if not difference:
                    continue
                comparison_materials = stat_group + audit_group
                comparisons.append(
                    {
                        "stat": stat_fact,
                        "audit": audit_fact,
                        "difference": difference,
                        "explained": _has_scoped_explanation(
                            comparison_materials, stat_fact, difference
                        ),
                    }
                )
    return comparisons


def check_amount_reconciliation(materials: list[dict]) -> list[dict]:
    """Compare only explicit totals with an identical object, period and basis."""
    candidates: list[dict] = []
    for comparison in _amount_comparisons(materials):
        if comparison["explained"]:
            continue
        stat: _AmountFact = comparison["stat"]
        audit: _AmountFact = comparison["audit"]
        difference: Decimal = comparison["difference"]
        statement = (
            f"{stat.object_anchor}在{stat.period_anchor}的{stat.basis}{stat.total_core}"
            f"分别记载为{_format_yuan(stat.amount_yuan)}元和"
            f"{_format_yuan(audit.amount_yuan)}元，算术差额为"
            f"{_format_yuan(difference)}元，需核对同一口径的汇总依据。"
        )
        candidates.append(
            _mk(
                "RECON-AMOUNT",
                "conflict",
                statement,
                "high",
                audit.material["material_id"],
                audit.quote,
                "金额勾稽",
                "核对同一对象、期间和计价口径的汇总依据",
                related_citations=[(stat.material["material_id"], stat.quote)],
            )
        )
    return candidates


def amount_exemptions(materials: list[dict]) -> list[dict]:
    """Return only directly explained, fully scoped amount exceptions.

    Material-pair membership alone is never an exemption. A caller must also
    match the amount core, object, period, basis and exact arithmetic anchors.
    """
    exemptions: list[dict] = []
    for comparison in _amount_comparisons(materials):
        if not comparison["explained"]:
            continue
        stat: _AmountFact = comparison["stat"]
        audit: _AmountFact = comparison["audit"]
        exemptions.append(
            {
                "materials": sorted(
                    {stat.material["material_id"], audit.material["material_id"]}
                ),
                "object": stat.object_anchor,
                "period": stat.period_anchor,
                "basis": stat.basis,
                "core": stat.total_core,
                "amounts_yuan": sorted(
                    {str(stat.amount_yuan), str(audit.amount_yuan)}, key=Decimal
                ),
                "difference_yuan": str(comparison["difference"]),
                "reason": "同对象、同期间、同口径的差额已在对应范围内明确说明",
            }
        )
    return exemptions


def _has_integrity_value(text: str) -> bool:
    return any(match.group(1).strip("-_").casefold() not in {"unknown", "placeholder"}
               for match in _HASH_VALUE_RE.finditer(text))


def _has_sealing_alternative(text: str) -> bool:
    return bool(_SEAL_MEDIA_RE.search(text))


def check_evidence_integrity(materials: list[dict]) -> list[dict]:
    """Check every parsed paragraph in a source file and accept explicit sealing."""
    candidates: list[dict] = []
    for group in _groups_by_source_file(materials):
        extraction_records = [m for m in group if m.get("doc_type") == "提取笔录"]
        if not extraction_records:
            continue
        full_text = _full_file_text(group)
        if not any(word in full_text for word in ("电子数据", "微信", "聊天记录", "硬盘", "电脑数据")):
            continue
        if _has_integrity_value(full_text) or _has_sealing_alternative(full_text):
            continue

        anchor = next(
            (m for m in extraction_records if any(
                word in str(m.get("text") or "")
                for word in ("电子数据", "微信", "聊天记录", "硬盘", "电脑数据")
            )),
            extraction_records[0],
        )
        candidates.append(
            _mk(
                "RECON-INTEGRITY",
                "procedure",
                "同一来源文件的电子数据提取记载中未检索到完整性校验值或原始存储介质封存记录",
                "medium",
                anchor["material_id"],
                str(anchor.get("text") or "")[:120],
                "两高一部电子数据规定第5条",
                "核对该来源文件的完整性校验值记录或原始存储介质封存记录",
            )
        )
    return candidates


def _explicit_extractor_names(field: str) -> list[str] | None:
    cleaned = re.sub(r"[（(](?:民警|侦查员|警察|工作人员|执法人员)[）)]", "", field).strip()
    if any(marker in cleaned for marker in ("等", "其他", "多人", "二名", "两名", "三名")):
        return None
    if _SINGLE_OR_LISTED_NAMES_RE.fullmatch(cleaned) is None:
        return None
    names = re.split(r"\s*(?:[、,，和与及])\s*", cleaned)
    return names if all(re.fullmatch(r"[\u4e00-\u9fff]{2,3}", name) for name in names) else None


def check_extractor_count(materials: list[dict]) -> list[dict]:
    """Flag only an explicit single named extractor on an electronic-data record."""
    candidates: list[dict] = []
    for group in _groups_by_source_file(materials):
        extraction_records = [m for m in group if m.get("doc_type") == "提取笔录"]
        if not extraction_records:
            continue
        full_text = _full_file_text(group)
        if not any(word in full_text for word in ("电子数据", "微信", "聊天记录", "硬盘", "电脑数据")):
            continue

        listed_names: set[str] = set()
        fields: list[tuple[dict, str, list[str]]] = []
        ambiguous = False
        for material in group:
            text = str(material.get("text") or "")
            for match in _NAME_FIELD_RE.finditer(text):
                names = _explicit_extractor_names(match.group(1))
                if names is None:
                    ambiguous = True
                    break
                listed_names.update(names)
                fields.append((material, match.group(0), names))
            if ambiguous:
                break
        if ambiguous or len(listed_names) != 1 or not fields:
            continue

        material, quote, names = fields[0]
        name = names[0]
        candidates.append(
            _mk(
                "RECON-EXTRACTOR",
                "procedure",
                f"同一来源文件的电子数据提取人字段明确列出一名提取人（{name}）",
                "medium",
                material["material_id"],
                quote,
                "两高一部电子数据规定第7条",
                "核对该电子数据提取程序及提取人员记录",
            )
        )
    return candidates


def _has_explicit_freeze_period(text: str) -> bool:
    for match in _FREEZE_DURATION_RE.finditer(text):
        if "冻结" in match.group(0):
            return True
    for clause in re.split(r"[。；;\n\r]+", text):
        for match in _DATE_RANGE_RE.finditer(clause):
            prefix = clause[: match.start()]
            if any(term in prefix for term in _FREEZE_DATE_PERIOD_TERMS):
                return True
    return False


def _has_explicit_freeze_amount(text: str) -> bool:
    return bool(_FREEZE_AMOUNT_RE.search(text))


def check_freeze_notice(materials: list[dict]) -> list[dict]:
    """Check freeze period and amount independently across every parsed paragraph."""
    candidates: list[dict] = []
    for group in _groups_by_source_file(materials):
        is_notice = any(
            "冻结" in str(material.get("title") or "")
            and any(term in str(material.get("title") or "") for term in ("通知书", "手续"))
            for material in group
        ) or "协助冻结财产通知书" in _full_file_text(group)
        if not is_notice:
            continue

        full_text = _full_file_text(group)
        missing: list[str] = []
        if not _has_explicit_freeze_period(full_text):
            missing.append("明确冻结期限")
        if not _has_explicit_freeze_amount(full_text):
            missing.append("明确冻结数额")
        if not missing:
            continue

        anchor = next(
            (
                material
                for material in group
                if "通知书" in str(material.get("title") or "")
                or "协助冻结财产通知书" in str(material.get("text") or "")
            ),
            group[0],
        )
        candidates.append(
            _mk(
                "RECON-FREEZE",
                "procedure",
                f"在同一来源文件已解析内容中未检索到{ '、'.join(missing) }",
                "medium",
                anchor["material_id"],
                str(anchor.get("text") or "")[:120],
                "公安部令第159号第239条",
                f"核对并补充{ '、'.join(missing) }",
            )
        )
    return candidates


def check_required_evidence_detect(
    materials: list[dict], rules: dict, crime_id: str
) -> list[dict]:
    """Negative detect terms are search cues, never proof that evidence is absent.

    The existing return channel accepts Finding-shaped candidates only; it has no
    safe representation for a pending search hint. Therefore this check deliberately
    emits no gap until the caller supplies a dedicated pending-item channel.
    """
    del materials, rules, crime_id
    return []


def retrieval_hints(
    materials: list[dict], rules: dict, crime_id: str
) -> list[dict]:
    """Return lexical retrieval cues with source IDs, never findings about absence."""
    hints: list[dict] = []
    for element in rules.get(crime_id, {}).get("elements", []):
        for requirement in element.get("required_evidence", []):
            term_hits = []
            raw_terms = requirement.get("detect") or []
            if isinstance(raw_terms, str):
                detect_terms = [raw_terms]
            elif isinstance(raw_terms, (list, tuple)):
                detect_terms = raw_terms
            else:
                continue
            for term in detect_terms:
                if not isinstance(term, str) or not term:
                    continue
                material_ids = [
                    str(material_id)
                    for material in materials
                    if (material_id := material.get("material_id")) is not None
                    and term in str(material.get("text") or "")
                ]
                material_ids = list(dict.fromkeys(material_ids))
                term_hits.append(
                    {
                        "term": term,
                        "material_ids": material_ids,
                        "status": (
                            "located"
                            if material_ids
                            else "not_found_in_parsed_materials"
                        ),
                    }
                )
            if not term_hits:
                continue
            hints.append(
                {
                    "element_id": element.get("element_id"),
                    "evidence_type": requirement.get("type"),
                    "terms": term_hits,
                }
            )
    return hints


ALL_CHECKS = [
    check_amount_reconciliation,
    check_evidence_integrity,
    check_extractor_count,
    check_freeze_notice,
]


def run(
    materials: list[dict],
    existing: list[Finding] | None = None,
    rules: dict | None = None,
    crime_id: str | None = None,
) -> list[dict]:
    """Run deterministic checks and return candidates for the shared verification gate.

    The existing argument remains accepted for caller compatibility. Material overlap
    alone cannot establish that two findings concern the same issue, so all candidates
    are returned for the downstream semantic deduplication pass.
    """
    candidates: list[dict] = []
    for check in ALL_CHECKS:
        candidates.extend(check(materials))
    if rules and crime_id:
        candidates.extend(check_required_evidence_detect(materials, rules, crime_id))
    return candidates
