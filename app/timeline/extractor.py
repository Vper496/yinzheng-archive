"""Deterministic, source-bounded date observations for the timeline view.

The extractor preserves the precision written in the material. It validates
calendar dates, records the local source for an inferred year, and does not use
an entire paragraph's first year as context for later dates.
"""

from __future__ import annotations

import calendar
import re
from datetime import date
from decimal import Decimal, InvalidOperation, localcontext
from typing import Any

# More precise forms claim their character spans before month/year and year-only forms.
DATE_PATTERNS = [
    (
        re.compile(r"(?P<y>20\d{2})年(?P<m>\d{1,2})月(?P<d>\d{1,2})日"),
        "day",
        True,
    ),
    (
        re.compile(r"(?P<y>20\d{2})[-/.](?P<m>\d{1,2})[-/.](?P<d>\d{1,2})日?"),
        "day",
        True,
    ),
    (re.compile(r"(?P<y>20\d{2})年(?P<m>\d{1,2})月"), "month", True),
    (re.compile(r"(?P<m>\d{1,2})月(?P<d>\d{1,2})日"), "day", False),
    (re.compile(r"(?P<m>\d{1,2})月"), "month", False),
    (re.compile(r"(?P<y>20\d{2})年"), "year", True),
]
_SENTENCE_END_RE = re.compile(r"[。！？；;\n]")
_RELATIVE_YEAR_RE = re.compile(r"(?:次年|翌年|隔年|去年|前年|上一年|前一年|当年|本年)\s*$")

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
AMOUNT_RE = re.compile(
    r"(?<![\d,.-])((?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?)\s*(万元|元)(?![\d,])"
)
_RAW_AMOUNT_RE = re.compile(r"(?<!\d)(\d[\d,]*(?:\.\d+)?)\s*(?:万元|元)")
_UNIT_FACTOR = {"万元": Decimal(10000), "元": Decimal(1)}
_MAX_AMOUNT_CHARS = 128
_MAX_AMOUNT_MATCHES = 64


def _scan_dates(text: str) -> list[tuple[re.Match[str], str, bool]]:
    """Scan by precision priority and discard overlapping lower-precision hits."""
    found: list[tuple[re.Match[str], str, bool]] = []
    claimed: list[tuple[int, int]] = []
    for pattern, precision, has_year in DATE_PATTERNS:
        for match in pattern.finditer(text):
            start, end = match.span()
            if any(start < claimed_end and end > claimed_start for claimed_start, claimed_end in claimed):
                continue
            claimed.append((start, end))
            found.append((match, precision, has_year))
    found.sort(key=lambda item: item[0].start())
    return found


def _sentence_bounds(text: str, position: int) -> tuple[int, int]:
    start = 0
    end = len(text)
    for match in _SENTENCE_END_RE.finditer(text):
        if match.end() <= position:
            start = match.end()
        elif match.start() >= position:
            end = match.start()
            break
    return start, end


def _parse_date(
    match: re.Match[str], has_year: bool, last_year: str | None
) -> tuple[str | None, bool]:
    """Return a precision-preserving date value and whether the year was inferred.

    Retains the old helper signature for local callers while no longer filling a
    missing day with ``1``.
    """
    groups = match.groupdict()
    year = groups.get("y") if has_year else last_year
    month_text = groups.get("m")
    day_text = groups.get("d")
    inferred = not has_year and year is not None
    if month_text is not None:
        month = int(month_text)
        if month < 1 or month > 12:
            return None, False
        if day_text is not None and int(day_text) > calendar.monthrange(2000, month)[1]:
            return None, False
    if year is None:
        return None, False
    year_number = int(year)
    if month_text is None:
        return f"{year_number:04d}", inferred
    if day_text is None:
        return f"{year_number:04d}-{month:02d}", inferred
    day = int(day_text)
    try:
        date(year_number, month, day)
    except ValueError:
        return None, False
    return f"{year_number:04d}-{month:02d}-{day:02d}", inferred


def _explicit_year_anchor(
    text: str, match: re.Match[str], hits: list[tuple[re.Match[str], str, bool]]
) -> tuple[str | None, str | None]:
    """Find an unambiguous explicit year in this or the immediately prior sentence."""
    sentence_start, sentence_end = _sentence_bounds(text, match.start())
    if _RELATIVE_YEAR_RE.search(text[sentence_start : match.start()]):
        return None, None
    local = [
        (candidate, precision)
        for candidate, precision, has_year in hits
        if has_year
        and precision in {"day", "month", "year"}
        and sentence_start <= candidate.start() < sentence_end
    ]
    years = {candidate.groupdict().get("y") for candidate, _ in local}
    preceding = [candidate for candidate, _ in local if candidate.start() <= match.start()]
    if len(years) == 1 and preceding:
        year = next(iter(years))
        anchor = preceding[-1]
        return year, anchor.group(0)
    if local:
        return None, None

    prior_boundaries = list(_SENTENCE_END_RE.finditer(text, 0, sentence_start))
    prior_start = prior_boundaries[-2].end() if len(prior_boundaries) > 1 else 0
    prior_end = prior_boundaries[-1].start() if prior_boundaries else sentence_start
    previous = [
        (candidate, precision)
        for candidate, precision, has_year in hits
        if has_year
        and precision in {"day", "month", "year"}
        and prior_start <= candidate.start() < prior_end
    ]
    previous_years = {candidate.groupdict().get("y") for candidate, _ in previous}
    if len(previous_years) == 1:
        candidate = previous[-1][0]
        return candidate.groupdict().get("y"), candidate.group(0)
    return None, None


def _classify(sentence: str) -> str:
    for keyword, kind in KIND_KEYWORDS:
        if keyword in sentence:
            return kind
    return "其他"


def _significance(kind: str) -> str:
    return "🟡" if kind in ("资金流动", "合同签订", "报案", "到案") else "⚪"


def _to_yuan(number: str, unit: str) -> str | None:
    """Return an exact yuan string and reject malformed or oversized amounts."""
    if len(number) > _MAX_AMOUNT_CHARS:
        return None
    try:
        value = Decimal(number.replace(",", ""))
        with localcontext() as context:
            context.prec = max(50, len(number) + 8)
            value *= _UNIT_FACTOR[unit]
        rendered = format(value, "f")
        return rendered.rstrip("0").rstrip(".") if "." in rendered else rendered
    except (InvalidOperation, KeyError):
        return None


def _amount_values(text: str) -> tuple[list[str], str, int]:
    raw_count = sum(1 for _ in _RAW_AMOUNT_RE.finditer(text))
    if raw_count == 0:
        return [], "no_amount_text", 0
    if raw_count > _MAX_AMOUNT_MATCHES:
        return [], "too_many_amounts_unparsed", raw_count
    parsed_matches = list(AMOUNT_RE.finditer(text))
    values = [
        value
        for number, unit in AMOUNT_RE.findall(text)
        if (value := _to_yuan(number, unit)) is not None
    ]
    if len(parsed_matches) != raw_count or len(values) != len(parsed_matches):
        return [], "unparsed_amount", raw_count
    return values, "exact_decimal_strings", 0


def _date_fragment(
    text: str,
    match: re.Match[str],
    sentence_start: int,
    sentence_end: int,
    sentence_hits: list[re.Match[str]],
) -> tuple[str, bool]:
    """Return a local clause only when separators locate a multi-date event."""
    if len(sentence_hits) <= 1:
        return text[sentence_start:sentence_end].strip(), False

    start = sentence_start
    end = sentence_end
    separators = "，,、"

    def safe_separator_positions(gap: str) -> list[int]:
        return [
            index
            for index, char in enumerate(gap)
            if char in separators
            and not (
                char == ","
                and index > 0
                and index + 1 < len(gap)
                and gap[index - 1].isdigit()
                and gap[index + 1].isdigit()
            )
        ]

    previous = [hit for hit in sentence_hits if hit.end() <= match.start()]
    following = [hit for hit in sentence_hits if hit.start() >= match.end()]
    if previous:
        gap = text[previous[-1].end() : match.start()]
        positions = safe_separator_positions(gap)
        if not positions:
            return match.group(0), True
        start = previous[-1].end() + positions[-1] + 1
    if following:
        gap = text[match.end() : following[0].start()]
        positions = safe_separator_positions(gap)
        if not positions:
            return match.group(0), True
        end = match.end() + positions[0]
    return text[start:end].strip(), False


def extract(materials: list[dict], *, fact_registry: dict | None = None) -> list[dict[str, Any]]:
    """Extract date observations, retaining written precision and source limits.

    ``fact_registry`` is an optional future anchor source. The current registry
    shape records quoted claims but has no normalized relative-date relation, so
    this implementation does not infer ``次日`` or similar phrases from it.
    """
    del fact_registry
    events: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for material in materials:
        text = str(material.get("text", ""))
        hits = _scan_dates(text)
        for match, precision, has_year in hits:
            year_source = None
            year_hint = None
            if not has_year:
                year_hint, year_source = _explicit_year_anchor(text, match, hits)
            groups = match.groupdict()
            month_text = groups.get("m")
            day_text = groups.get("d")
            if month_text is not None:
                month_number = int(month_text)
                if month_number < 1 or month_number > 12:
                    continue
                if (
                    day_text is not None
                    and int(day_text) > calendar.monthrange(2000, month_number)[1]
                ):
                    continue
            iso_date, inferred = _parse_date(match, has_year, year_hint)
            if precision == "day" and match.groupdict().get("d") and (
                has_year or year_hint
            ) and iso_date is None:
                continue
            if precision in {"year", "month"} and has_year and iso_date is None:
                continue

            sentence_start, sentence_end = _sentence_bounds(text, match.start())
            same_sentence_hits = [
                other
                for other, _, _ in hits
                if sentence_start <= other.start() < sentence_end
            ]
            quoted_text, ambiguous = _date_fragment(
                text, match, sentence_start, sentence_end, same_sentence_hits
            )
            if ambiguous:
                kind = "其他"
                quoted_text = match.group(0)
                amounts: list[str] = []
                match_status = "date_only_ambiguous_multiple_dates"
                amount_status = "not_assessed_ambiguous_date_mapping"
                amount_omitted_count = None
            else:
                kind = _classify(quoted_text)
                amounts, amount_status, amount_omitted_count = _amount_values(quoted_text)
                match_status = "source_sentence"

            raw_date = match.group(0)
            event = {
                "schema_version": "timeline.event.v2",
                "date": iso_date,
                "date_precision": precision,
                "date_status": (
                    "year_unknown"
                    if not has_year and not year_hint
                    else "year_inferred"
                    if inferred
                    else "source_date"
                ),
                "date_inferred": inferred,
                "year_inferred_from": year_source if inferred else None,
                "kind": kind,
                "significance": _significance(kind),
                "material_id": material["material_id"],
                "quoted_text": quoted_text,
                "quoted_text_status": "source_substring",
                "date_text": raw_date,
                "event_match_status": match_status,
                "amounts": amounts,
                "amount_status": amount_status,
                "amount_omitted_count": amount_omitted_count,
            }
            key = (
                event["date"],
                event["date_precision"],
                event["kind"],
                event["material_id"],
                event["date_text"],
                event["quoted_text"],
            )
            if key not in seen:
                seen.add(key)
                events.append(event)

    events.sort(
        key=lambda event: (
            event["date"] is None,
            event["date"] or "",
            event["material_id"],
        )
    )
    return events
