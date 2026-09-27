"""印证 · 时间线抽取器 — 前端时间线视图的数据源（chronology 范式）。

v1 纯确定性：正则抽日期 → 所在句切分 → 按关键词分类事件类型 → 排序去重。
显著性标记（🔴关键/🟡次要/⚪背景）v1 按事件类型映射；后续由 Auditor 的冲突
结论反向升级（某时间点涉冲突 → 🔴）。零 LLM、零成本、可测试。
"""

from __future__ import annotations

import re

# 日期模式：2024年5月12日 / 2024-05-12 / 2024.5.12 / 5月12日（需上下文年份）
# 按优先级排列；逐模式扫描+位置去重（alternation 会组名冲突，故分开编译）
DATE_PATTERNS = [
    (re.compile(r"(?P<y>20\d{2})年(?P<m>\d{1,2})月(?P<d>\d{1,2})日"), True),
    (re.compile(r"(?P<y>20\d{2})[-/.](?P<m>\d{1,2})[-/.](?P<d>\d{1,2})日?"), True),
    (re.compile(r"(?P<y>20\d{2})年(?P<m>\d{1,2})月"), True),
    (re.compile(r"(?P<m>\d{1,2})月(?P<d>\d{1,2})日"), False),  # 无年份：继承上下文年份
]


def _scan_dates(text: str) -> list[tuple[re.Match, bool]]:
    """按优先级扫日期，位置去重（高优先级模式先占坑）。"""
    found: list[tuple[re.Match, bool]] = []
    claimed: list[tuple[int, int]] = []
    for pat, has_year in DATE_PATTERNS:
        for m in pat.finditer(text):
            s, e = m.span()
            if any(s < ce and e > cs for cs, ce in claimed):
                continue
            claimed.append((s, e))
            found.append((m, has_year))
    found.sort(key=lambda x: x[0].start())
    return found


# 事件类型关键词（按优先级命中）
KIND_KEYWORDS = [
    ("报案", "报案"),
    ("立案", "立案"),
    ("到案", "到案"),
    ("抓获", "到案"),
    ("拘留", "强制措施"),
    ("逮捕", "强制措施"),
    ("取保", "强制措施"),
    ("签订", "合同签订"),
    ("签约", "合同签订"),
    ("转账", "资金流动"),
    ("入账", "资金流动"),
    ("到账", "资金流动"),
    ("转出", "资金流动"),
    ("汇款", "资金流动"),
    ("提取", "取证"),
    ("扣押", "取证"),
    ("冻结", "取证"),
    ("鉴定", "鉴定审计"),
    ("审计", "鉴定审计"),
]
AMOUNT_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(万元|元)")
_UNIT_FACTOR = {"万元": 10000.0, "元": 1.0}


def _to_yuan(num: str, unit: str) -> float:
    """金额统一换算为元——与 corroboration 同一口径（AgentA 复审 #2 同源缺陷）。

    此前 `万?元` 把"46万元"读成 46，时间线视图上百万级与个位级金额同形。
    """
    return float(num.replace(",", "")) * _UNIT_FACTOR.get(unit, 1.0)


def _parse_date(m: re.Match, has_year: bool, last_year: str | None) -> tuple[str | None, bool]:
    """返回 (ISO日期或None, 年份是否为推断)。"""
    g = m.groupdict()
    y, mo, d = g.get("y"), g.get("m"), g.get("d")
    inferred = False
    if not has_year or y is None:
        if last_year is None:
            return None, False
        y, inferred = last_year, True
    try:
        mo = int(mo)
        d = int(d) if d else 1
        return f"{int(y):04d}-{mo:02d}-{d:02d}", inferred
    except (TypeError, ValueError):
        return None, False


def _classify(sentence: str) -> str:
    for kw, kind in KIND_KEYWORDS:
        if kw in sentence:
            return kind
    return "其他"


def _significance(kind: str) -> str:
    return "🟡" if kind in ("资金流动", "合同签订", "报案", "到案") else "⚪"


def extract(materials: list[dict]) -> list[dict]:
    """从段落级材料抽取时间线事件。返回按日期排序的去重事件列表。"""
    events: list[dict] = []
    seen: set[tuple] = set()
    for m in materials:
        text = m.get("text", "")
        date_hits = _scan_dates(text)
        last_year = None
        for mt, _ in date_hits:  # 预扫：建立段内年份上下文
            iso, _ = _parse_date(mt, True, None)
            if iso:
                last_year = iso[:4]
                break
        for mt, has_year in date_hits:
            iso, inferred = _parse_date(mt, has_year, last_year)
            if not iso:
                continue
            # 取日期所在句（向前后找句号边界）
            start = (
                max(
                    text.rfind("。", 0, mt.start()),
                    text.rfind("；", 0, mt.start()),
                    text.rfind("\n", 0, mt.start()),
                )
                + 1
            )
            end_candidates = [
                i
                for i in (
                    text.find("。", mt.end()),
                    text.find("；", mt.end()),
                    text.find("\n", mt.end()),
                )
                if i != -1
            ]
            end = min(end_candidates) if end_candidates else min(len(text), mt.end() + 120)
            sentence = text[start:end].strip()
            if not sentence or len(sentence) < 4:
                continue
            amounts = AMOUNT_RE.findall(sentence)
            ev = {
                "date": iso,
                "date_inferred": inferred,
                "kind": _classify(sentence),
                "significance": _significance(_classify(sentence)),
                "material_id": m["material_id"],
                "quoted_text": sentence[:160],
                "amounts": [_to_yuan(n, u) for n, u in amounts][:4],
            }
            key = (ev["date"], ev["kind"], ev["material_id"], ev["quoted_text"][:40])
            if key not in seen:
                seen.add(key)
                events.append(ev)

    events.sort(key=lambda e: e["date"])
    return events
