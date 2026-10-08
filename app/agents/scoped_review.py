"""Task-scoped second opinion for findings that survived structural review.

Each candidate gets a source check and then a conclusion check. Suggested
narrower issues are kept as pending notes, never promoted to confirmed findings.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from ..config import AUDITOR_MAX_TOKENS
from ..jev.context_router import ContextRouter, routing_event
from ..schemas import Finding, dimension_of
from . import llm

PROMPT_VERSION = "scoped-review-v18-bounded-validation-repair"
MIN_REVIEW_SECONDS = 900.0
MAX_REVIEW_SECONDS = 3600.0
PER_CANDIDATE_REVIEW_SECONDS = 120.0
FINAL_DEDUP_SECONDS = 120.0


def default_deadline_seconds(candidate_count: int) -> float:
    """Each candidate has source, semantic and optional triage calls, then final dedup.

    This is a protective upper bound, not a calibrated runtime estimate. A fixed
    900-second stage budget cannot accommodate larger batches of independent checks.
    """
    if (
        isinstance(candidate_count, bool)
        or not isinstance(candidate_count, int)
        or candidate_count < 0
    ):
        raise ValueError("candidate_count must be a non-negative integer")
    return min(
        MAX_REVIEW_SECONDS,
        max(
            MIN_REVIEW_SECONDS, FINAL_DEDUP_SECONDS + candidate_count * PER_CANDIDATE_REVIEW_SECONDS
        ),
    )


SOURCE_SYSTEM = (
    "你只负责核对卷内事实，不判断罪名、证据排除或最终结论。"
    "只核对当前candidate包含的事实主张；相邻段落用于核实或反驳这些主张，"
    "不得另外发掘不属于当前候选的其他异常或冲突。"
    "每个 material_id 是一段材料；同一个 source_file 的多个编号属于同一文书。"
    "文书目录覆盖本次输入的全部文书，摘录只覆盖所选段落。"
    "同一个 source_file 的相邻段落也可能记载候选声称缺失的手续，须逐段核对。"
    "不能把摘录没显示的内容说成全卷不存在；明确记载'尚无/未附/未查实'时，"
    "须同时保留卷内已经存在的线索。"
    "明确标注仅供模拟、演示或测试的字段，只限制对现实取证活动的外推；"
    "仍须核对材料内部记载，不能只凭合成标签否定其中明确写出的事实或差异。"
    "把候选结论拆成原子事实主张，逐项给 supported/contradicted/not_shown。"
    "同一对象、期间和口径已由材料明确对应，且两侧均有逐字来源见证的数值或记载差异，"
    "除列出原子主张外，也应列出一条直接受来源支持的比较claim，并同时引用两侧材料；"
    "对象、期间、口径或对应关系未明确时，不得合成比较claim。"
    "每个supported或contradicted主张必须给至少一个source_id和一条对应的原文quotes；"
    "quotes必须逐字复制所给selected_excerpts中的连续原文，不能改写、补字、拼接或生成引文。"
    "每条quote使用其原文所属material_id，且该ID必须同时出现在该事实的source_ids中。"
    "引用在原文出现只证明该文字存在，不等于它语义上支持claim；须按主语、否定、范围和对象判断。"
    "not_shown可以没有source_id和quotes；不得把空来源标为supported或contradicted。"
    "仅使用提供的 material_id；不要自报页码。"
    '只输出 JSON：{"facts":[{"claim":"...","status":"supported|contradicted|not_shown",'
    '"source_ids":["..."],"quotes":[{"material_id":"...","quote":"原文连续片段"}]}],'
    '"source_limit":"一句话说明摘录边界"}。'
)
REASON_SYSTEM = (
    "你只负责审查这一条候选结论的事实支撑、类型和措辞。事实有材料支持，不代表type正确。"
    "依据材料核对结果、当前少量原文和规则摘要；来源层的not_shown或contradicted不能被结论层改成supported；"
    "不要推定未展示材料全卷不存在。"
    "原文quote只证明文字可回查，不证明claim为真；不得重写或扩展已验证quote。"
    "若一句话混有正确线索和错误推断，原结论判 unsupported 或 uncertain，"
    "在 preserve_point 中保留有据线索。"
    "preserve_point与narrow_issue只能保留原候选内部的有据子主张，"
    "不能从随附文书换成另一项原候选没有提出的问题。"
    "材料只支持某人陈述未收到通知时，不能据此确认机关实际上未送达、未告知或未保障权利；"
    "含这些扩展的原结论应判uncertain，保留当事人陈述并收窄为核查通知记录。"
    "conflict 要区分不能并存的事实与统计分类口径错误；收到款项不等于知道付款人具体遭遇。"
    "procedure 不能从同文书其他段落未重复签名或哈希推定违规。"
    "gap通常指要件所需的实质材料尚未提供、调取或查实；这本身不是取证程序瑕疵。"
    "procedure须有实际启动或实施的取证行为，并有具体程序步骤及违反该步骤的材料依据；"
    "仅因资金流水等实质证据尚未调取，不能标procedure。"
    "没有实施冻结，就不产生该次冻结的批准、告知或手续缺失；"
    "只有材料显示实际冻结行为及其具体手续问题时，才可核查程序瑕疵。"
    "模拟或合成标签只限制推断现实案件中的取证事实，不能否定材料内部明确记载的编号、"
    "金额或其他差异，也不能把内部差异说成真实案件已发生的违法或调包。"
    "若候选只是说'本块未见'，而同一文书另一段已记载该手续，原结论不成立；"
    "不能把这个已查明的假缺口继续放进 preserve_point 或 narrow_issue。"
    "明确仅供测试字段抽取的模拟校验值属于演示占位，不是待核的真实哈希缺失；"
    "不得在 preserve_point 或 narrow_issue 中把这种占位继续写成取证疑点。"
    "如果同条候选还包含独立的设备时钟、校时记录等线索，应单独保留那些线索。"
    "gap 要区分完全没有材料与已有初步线索但关键环节仍待核实。"
    "候选只是审核对象，不能因其提及规则或把可选条件写成必补缺口就认定路径已触发或已被主张/采用；"
    "实际主张或采用须追溯至材料或有据的既有评价。"
    "规则列出的替代、例外、从宽或出罪路径有各自触发前提；先核对触发事实是否有材料支持、"
    "候选或现有评价是否主张或采用该路径。前提未获支持且路径未被主张或采用时，"
    "不得仅因规则列有后续条件就把它们认定为必补缺口；前提已触发或路径已采用时，"
    "仍须核对并保留其具体条件中真实、相关的材料缺口，不要求同时证明互斥的替代条件。"
    "如果原候选类型错误但事实线索受支持，可提出更正后的类型和statement；"
    "更正gap时statement必须以'在已检索范围内未发现'开头，代码会沿用原rule_ref和"
    "search_log_ids并重新核验grounding。不要编造或替换这些引用。缺少有效grounding时，"
    "不要把更正后的gap判断为可发布，可留给triage作为待核。"
    "type_verdict判断原type是否合适；verdict在type_verdict=incorrect时判断建议更正后的内容，"
    "否则判断原候选。没有可支持的替代问题时可以判unsupported并留空更正字段。"
    "type_verdict=supported或uncertain时，corrected_type必须为JSON null（不是字符串null），"
    "corrected_statement必须为空字符串。type_verdict=incorrect且无可支持替代问题时，"
    "verdict不得supported，corrected_type为null且corrected_statement为空。"
    "只有incorrect且有具体替代问题时才给不同于原type的corrected_type和非空corrected_statement。"
    "不自行断言定罪、证据排除或补正的确定法律后果。"
    "复合候选还须分开列出supported_cores与verification_requests。supported_cores只写来源层明确"
    "supported、构成可独立核对异常的事实核心；普通背景事实不能单独成为核心。"
    "每个核心必须逐字复制source_check.facts中一条status=supported的claim，不要概括、合并或改写；"
    "纯粹的背景事实、尚未证明的请求和not_shown主张不能成为核心。"
    "verification_requests只写尚未证实、必要性未审核或需后续核对的请求；它们是附属核验建议，"
    "不能反向证明缺陷，也不能仅凭not_shown生成独立问题。没有对应内容时用空数组。"
    '只输出 JSON：{"verdict":"supported|unsupported|uncertain","reason":"...",'
    '"preserve_point":"有据部分或空串","narrow_issue":"可核对的收窄表述或空串",'
    '"supported_cores":["有来源支持的独立异常核心"],'
    '"verification_requests":["附属核验请求"],'
    '"type_verdict":"supported|incorrect|uncertain","corrected_type":null,'
    '"corrected_statement":"更正后的完整statement或空串"}。'
)
TRIAGE_SYSTEM = (
    "你只判断上一层收窄建议是否含有值得进入待人工核验列表的具体问题。"
    "仅处理原candidate及上一层preserve_point/narrow_issue中的问题；"
    "禁止另找所附事实表中的其他异常，不能用另一问题替代当前被否定的候选。"
    "当事人明确陈述尚未收到应核对的通知，属于具体待核线索，可保留该陈述并核验通知记录；"
    "不能认定机关实际上未通知或违法。全合成标注只限制外推，不能否定材料内部明示事实。"
    "仅供模拟或测试的来源标签限制对现实案件的外推；材料内部的编号、金额和记载差异仍可核对。"
    "未调取实质材料本身不是程序违法；没有实施冻结不产生冻结手续缺失。"
    "保留条件：所给材料明确支持两项不能并存的记载、同一对象的编号/数值不一致，"
    "或材料明确记载关键事实尚未查清且与当前要件直接相关。"
    "也保留材料明确记载、会影响证据解释的具体异常事实，且相关核验依据明确未附或未查清的线索；"
    "这类线索不必同时构成两项互相矛盾的记载。只描述异常及待核依据，不推定程序违法。"
    "若差异已有完整解释或更正，不再重复提为待核；不能仅凭缺少某份文件推定存在异常。"
    "演示编号的内部记载仍可互相核对，但不能据此推定真实证据被调包或违法。"
    "只有正常流程、已有手续、泛称'本块未见'、摘录不完整、假设性违法、"
    "需要进一步核对才能知道是否有问题的空泛建议，均不保留。"
    "如果原结论内部同时包含错误部分和另一项独立、具体且有原文支持的异常，只保留后者。"
    "独立待核问题必须有来源明确支持的异常事实核心；纯not_shown、摘录未显示或必要性未审核"
    "只能作为附属核验建议，不能单独成为待核核心。若该有据核心已在其他候选确认或待核，"
    "只保留其附属请求和未验证影响，不重复建立同一事实核心。"
    "issue 只写需要核查的事实差异或明确待查环节，不写定罪、排除或补正的确定后果。"
    "候选只是审核对象，不能因其提及规则或把可选条件写成必补缺口就认定路径已触发或已被主张/采用；"
    "实际主张或采用须追溯至材料或有据的既有评价。"
    "对规则列出的替代、例外、从宽或出罪路径，先核对触发前提是否有材料支持、"
    "该路径是否被候选或现有审查主张/采用；前提未支持且路径未主张或采用时，"
    "不能只因规则列出后续条件就把这些条件当作必补缺口。前提已触发或路径已采用时，"
    "仍可保留具体且相关的条件缺口，不要求一并证明互斥的替代条件。"
    "如果原候选type错误且更正缺少有效grounding，只能把更正意见作为待核问题，不能确认。"
    '只输出 JSON：{"keep_pending":true|false,"issue":"具体待核问题或空串",'
    '"source_ids":["所给material_id"],"reason":"简短理由"}。'
)
DEDUP_SYSTEM = (
    "你只负责比较这些已单独核对的候选结论是否针对同一事实核心。"
    "优先比较每项经过来源见证校验的supported_cores；effective_issue仅作补充。"
    "verification_requests、not_shown_claims及triage.issue中的后续核验请求不属于事实核心，"
    "不能让同一核心因附带请求而变成独立问题，也不能凭not_shown推定缺陷。"
    "如果待核候选的来源支持核心已被另一候选覆盖，可将其归到该核心，并保留请求供审阅。"
    "只有事实问题确为同一项、且提供材料共同支撑该实际争点时才分组；"
    "共用材料、类型不同或rule_ref不同本身既不足以合并，也不阻止同核心问题合并。"
    "不能只因一项结论是另一项的背景或法律意义相关就合并；"
    "不同金额、数量、时间、资金收付方向、期间、对象或独立取证/证明环节不得合并；"
    "同一事实差异或同一具体待调取材料/勾稽环节，即使关联不同要件或法律评价，也可合并。"
    "不同收付方向、期间/对象或彼此独立的证明环节仍须分开。"
    "数量问题和价格问题分别处理；不得把不同金额、数量或对象降格为背景值。"
    "输入已经携带逐字核验过的source_witnesses及quote_id；只能依据这些见证判断共同事实核心，"
    "不能编造quote、quote_id或来源。没有同一具体事实核心及可回查见证时，不分组。"
    '只输出 JSON：{"groups":[{"ids":["...","..."],"reason":"..."}]}。'
    "未分组的结论即保持独立。"
)


@dataclass
class ScopedReviewResult:
    findings: list[Finding]
    pending: list[dict] = field(default_factory=list)
    rejected: list[tuple[Finding, str]] = field(default_factory=list)
    duplicate_groups: list[dict] = field(default_factory=list)
    provider: str = ""
    model: str = ""
    performed: bool = False
    error: str = ""
    prompt_version: str = PROMPT_VERSION
    calls: int = 0
    routing_events: list[dict] = field(default_factory=list)
    issue_links: list[dict] = field(default_factory=list)
    dedup_decisions: list[dict] = field(default_factory=list)
    stage_status: dict[str, str] = field(default_factory=dict)
    candidate_status: dict[str, dict] = field(default_factory=dict)
    call_records: list[dict] = field(default_factory=list)
    witness_library: dict[str, dict] = field(default_factory=dict)


def _bigrams(value: str) -> set[str]:
    normalized = re.sub(r"[\W_]+", "", value.casefold())
    return {normalized[index : index + 2] for index in range(len(normalized) - 1)}


def _object_anchors(value: str) -> set[str]:
    codes = re.findall(r"(?<![A-Za-z0-9])[A-Z]{1,5}\d{2,}(?![A-Za-z0-9])", value, flags=re.I)
    return {code.casefold() for code in codes}


def _identity_object_anchors(value: str) -> set[str]:
    """Ignore serial endpoints when identifying a physical item or its record."""
    anchors = _object_anchors(value)
    sequence_endpoints = {
        endpoint.casefold()
        for start, end in re.findall(
            r"(?<![A-Za-z0-9])([A-Z]{1,5}\d{2,})\s*(?:至|到|[-—~～])\s*([A-Z]{1,5}\d{2,})(?![A-Za-z0-9])",
            value,
            flags=re.I,
        )
        for endpoint in (start, end)
    }
    return anchors - sequence_endpoints


def _numeric_anchors(value: str) -> dict[str, set[str]]:
    from .adjudicator import Adjudicator

    anchors = Adjudicator._statement_numeric_anchors(value)
    concentrations = re.findall(r"(?<![\d.])(\d+(?:\.\d+)?)\s*mg/100ml", value, flags=re.I)
    if concentrations:
        anchors["concentration"] = {f"{number}mg/100ml" for number in concentrations}
    digits = {
        "零": 0,
        "〇": 0,
        "一": 1,
        "二": 2,
        "两": 2,
        "三": 3,
        "四": 4,
        "五": 5,
        "六": 6,
        "七": 7,
        "八": 8,
        "九": 9,
    }
    units = {"十": 10, "百": 100, "千": 1000}
    for number, unit in re.findall(
        r"([零〇一二两三四五六七八九十百千]+)\s*(台|件|吨|笔|人|份|个|次|条|部|项)", value
    ):
        total = section = digit = 0
        for char in number:
            if char in digits:
                digit = digits[char]
            else:
                section += (digit or 1) * units[char]
                digit = 0
        anchors.setdefault("count", set()).add(f"{total + section + digit}{unit}")
    return anchors


def _anchors_by_unit(values: set[str]) -> dict[str, set[str]]:
    grouped: dict[str, set[str]] = {}
    for value in values:
        match = re.fullmatch(r"(\d+(?:\.\d+)?)(.*)", value)
        if match:
            number = format(Decimal(match.group(1)).normalize(), "f")
            grouped.setdefault(match.group(2), set()).add(number)
    return grouped


def _two_sided_numeric_core(left: dict[str, set[str]], right: dict[str, set[str]]) -> bool:
    """Require two shared values; tolerate one incidental value in another unit."""
    for kind, left_values in left.items():
        right_values = right.get(kind, set())
        common = left_values & right_values
        if kind in {"date", "time"}:
            if len(common) >= 2 and common == left_values == right_values:
                return True
            continue
        common_by_unit = _anchors_by_unit(common)
        unmatched = (left_values | right_values) - common
        unmatched_by_unit = _anchors_by_unit(unmatched)
        for unit, shared_numbers in common_by_unit.items():
            if len(shared_numbers) < 2:
                continue
            other_unit_extras = [
                values
                for unmatched_unit, values in unmatched_by_unit.items()
                if unmatched_unit != unit
            ]
            if sum(len(values) for values in other_unit_extras) > 1:
                continue
            if not unmatched_by_unit.get(unit, set()) <= shared_numbers:
                continue
            if any(not values <= shared_numbers for values in other_unit_extras):
                continue
            return True
    return False


def _candidate_contains_numeric_pair(
    left_values: set[str], right_values: set[str], candidate_values: set[str], kind: str
) -> bool:
    pair = left_values | right_values
    if not pair <= candidate_values:
        return False
    extras = candidate_values - pair
    if kind in {"date", "time"}:
        return not extras
    pair_by_unit = _anchors_by_unit(pair)
    if len(pair_by_unit) != 1:
        return False
    if not extras:
        return True
    if len(extras) > 1:
        return False
    extra_by_unit = _anchors_by_unit(extras)
    if len(extra_by_unit) != 1:
        return False
    pair_numbers = next(iter(pair_by_unit.values()))
    extra_numbers = next(iter(extra_by_unit.values()))
    return len(extra_numbers) == 1 and extra_numbers <= pair_numbers


def _period_anchors(value: str) -> set[str]:
    """Extract coarse period labels used to block legacy cross-period composites."""
    periods = {
        f"year:{year}"
        for year in re.findall(
            r"(?<![A-Za-z0-9])((?:19|20)\d{2})(?:年(?:度)?|(?=Q[1-4](?![A-Za-z0-9]))|(?=[./-](?:0?[1-9]|1[0-2])(?:[./-]\d{1,2})?(?!\d)))",
            value,
            flags=re.I,
        )
    }
    for label, pattern in (
        (
            "quarter:1",
            r"(?:第一季度|一季度|(?<![A-Za-z0-9])(?:19|20)\d{2}Q1|(?<![A-Za-z0-9])Q1(?![A-Za-z0-9]))",
        ),
        (
            "quarter:2",
            r"(?:第二季度|二季度|(?<![A-Za-z0-9])(?:19|20)\d{2}Q2|(?<![A-Za-z0-9])Q2(?![A-Za-z0-9]))",
        ),
        (
            "quarter:3",
            r"(?:第三季度|三季度|(?<![A-Za-z0-9])(?:19|20)\d{2}Q3|(?<![A-Za-z0-9])Q3(?![A-Za-z0-9]))",
        ),
        (
            "quarter:4",
            r"(?:第四季度|四季度|(?<![A-Za-z0-9])(?:19|20)\d{2}Q4|(?<![A-Za-z0-9])Q4(?![A-Za-z0-9]))",
        ),
        ("half:first", r"上半年"),
        ("half:second", r"下半年"),
        ("period:prior", r"(?:上期|同期|去年|上年度)"),
        ("period:current", r"(?:本期|本年度|今年)"),
    ):
        if re.search(pattern, value, flags=re.I):
            periods.add(label)
    return periods


def _have_exclusive_values(left: set[str], right: set[str]) -> bool:
    return bool(left - right and right - left)


def _same_issue(left_issue: str, right_issue: str, *, background_amounts: bool = False) -> bool:
    """Reject signs of independent issues after the Auditor explicitly grouped them."""

    def normalize(value: str) -> str:
        return re.sub(r"[\W_]+", "", value.casefold())

    left_normalized, right_normalized = normalize(left_issue), normalize(right_issue)
    if left_normalized == right_normalized:
        return bool(left_normalized)

    from .adjudicator import Adjudicator

    left_objects, right_objects = _object_anchors(left_issue), _object_anchors(right_issue)
    if left_objects and right_objects and _have_exclusive_values(left_objects, right_objects):
        return False

    left_numbers, right_numbers = _numeric_anchors(left_issue), _numeric_anchors(right_issue)
    if any(
        values and right_numbers.get(kind) and _have_exclusive_values(values, right_numbers[kind])
        for kind, values in left_numbers.items()
    ):
        return False
    left_financial = bool(left_numbers.get("amount"))
    right_financial = bool(right_numbers.get("amount"))
    left_count = bool(left_numbers.get("count"))
    right_count = bool(right_numbers.get("count"))
    if (left_financial and not left_count and right_count and not right_financial) or (
        right_financial and not right_count and left_count and not left_financial
    ):
        return False

    directions = {
        "incoming": ("收款", "收到", "收取", "收受", "入账", "到账", "回款", "转入", "流入"),
        "outgoing": ("付款", "支付", "支出", "转出", "流出", "返还", "发放"),
    }
    left_directions = {
        name for name, terms in directions.items() if any(term in left_issue for term in terms)
    }
    right_directions = {
        name for name, terms in directions.items() if any(term in right_issue for term in terms)
    }
    if left_directions and right_directions and left_directions.isdisjoint(right_directions):
        return False

    left_topics = Adjudicator._statement_topics(left_issue)
    right_topics = Adjudicator._statement_topics(right_issue)
    if left_topics and right_topics and left_topics.isdisjoint(right_topics):
        return False

    left_tags = Adjudicator._statement_issue_tags(left_issue)
    right_tags = Adjudicator._statement_issue_tags(right_issue)
    if left_tags and right_tags and left_tags.isdisjoint(right_tags):
        return False

    return True


def _core_text(value: str) -> str:
    return re.sub(r"[\W_]+", "", value.casefold())


def _same_pending_problem(left: dict, right: dict) -> bool:
    left_core, right_core = _reviewed_core(left), _reviewed_core(right)
    left_sources, right_sources = set(left_core["source_ids"]), set(right_core["source_ids"])
    if not left_sources or not right_sources or not left_sources.intersection(right_sources):
        return False
    return _same_issue(left_core["issue"], right_core["issue"])


def _source_supported_cores(item: dict) -> list[dict]:
    """Return anomaly cores whose claims have exact, source-checked support."""
    from .adjudicator import Adjudicator

    facts = item.get("source_check", {}).get("facts", [])
    reason = item.get("reason_check", {})
    proposed = reason.get("supported_cores")
    if isinstance(proposed, list):
        # The reason model may select a checked fact, but cannot invent a
        # paraphrased core that the source checker never validated.
        supported_claims = {
            _core_text(fact["claim"])
            for fact in facts
            if fact.get("status") == "supported"
            and isinstance(fact.get("claim"), str)
            and fact["claim"].strip()
        }
        candidates = [
            value.strip()
            for value in proposed
            if isinstance(value, str) and value.strip() and _core_text(value) in supported_claims
        ]
    else:
        # Older records have no explicit core ids. Keep clearly stated
        # discrepancies and independently supported missing-evidence facts only
        # when the candidate, reason, or triage explicitly refers to that fact.
        original = item.get("original_finding")
        related_text = [
            original.statement
            if isinstance(original, Finding)
            else original.get("statement", "")
            if isinstance(original, dict)
            else "",
            reason.get("preserve_point", ""),
            reason.get("narrow_issue", ""),
            (item.get("triage") or {}).get("issue", ""),
        ]
        related_normalized = [_core_text(value) for value in related_text if isinstance(value, str)]

        def is_legacy_core(fact: dict) -> bool:
            claim = fact.get("claim")
            if fact.get("status") != "supported" or not isinstance(claim, str) or not claim.strip():
                return False
            if Adjudicator._difference_polarity(claim) == "different" or any(
                marker in claim for marker in ("不同", "不相同", "数值不同", "存在差别")
            ):
                return True
            partial_gap_terms = (
                "尚未调取",
                "未调取",
                "尚未提交",
                "未能提供",
                "尚未提供",
                "尚未查明",
                "尚未核实",
                "未能核实",
                "仍未完成",
                "尚未完成",
                "尚未发现",
                "未发现",
                "缺少",
                "未附",
                "无日志",
                "无记录",
            )
            normalized_claim = _core_text(claim)
            related_tags = {
                tag
                for text in related_text
                if isinstance(text, str)
                for tag in Adjudicator._statement_issue_tags(text)
            }
            claim_tags = Adjudicator._statement_issue_tags(claim)
            return bool(
                any(term in claim for term in partial_gap_terms)
                and (
                    any(
                        normalized_claim in text or text in normalized_claim
                        for text in related_normalized
                        if text
                    )
                    or bool(claim_tags & related_tags)
                )
            )

        candidates = [fact["claim"] for fact in facts if is_legacy_core(fact)]

    cores: list[dict] = []
    for issue in dict.fromkeys(candidates):
        contradicted = any(
            fact.get("status") == "contradicted"
            and isinstance(fact.get("claim"), str)
            and _core_text(issue) == _core_text(fact["claim"])
            for fact in facts
        )
        if contradicted:
            continue
        matching = [
            fact
            for fact in facts
            if fact.get("status") == "supported"
            and isinstance(fact.get("claim"), str)
            and _core_text(issue) == _core_text(fact["claim"])
        ]
        witnesses = [
            {
                "quote_id": quote_id,
                "material_id": quote["material_id"],
                "quoted_text": quote["quote"],
            }
            for fact in matching
            for quote in fact.get("quotes", [])
            for quote_id in quote.get("quote_ids", [])
        ]
        source_ids = list(dict.fromkeys(witness["material_id"] for witness in witnesses))
        if not source_ids or not witnesses:
            continue
        cores.append({"issue": issue, "source_ids": source_ids, "witnesses": witnesses})

    if "supported_cores" not in reason and not cores:
        # Older source checks may split both sides of one discrepancy into
        # scalar facts. Compose a comparison core only when the same named
        # object and conflicting numeric values are explicit in the candidate.
        original = item.get("original_finding")
        original_text = (
            original.statement
            if isinstance(original, Finding)
            else original.get("statement", "")
            if isinstance(original, dict)
            else ""
        )
        original_objects = _object_anchors(original_text)
        original_numbers = _numeric_anchors(original_text)
        original_periods = _period_anchors(original_text)
        if not original_objects or Adjudicator._difference_polarity(original_text) != "different":
            return cores
        for index, left_fact in enumerate(facts):
            if left_fact.get("status") != "supported" or not isinstance(
                left_fact.get("claim"), str
            ):
                continue
            for right_fact in facts[index + 1 :]:
                if right_fact.get("status") != "supported" or not isinstance(
                    right_fact.get("claim"), str
                ):
                    continue
                left_claim, right_claim = left_fact["claim"], right_fact["claim"]
                left_objects, right_objects = (
                    _object_anchors(left_claim),
                    _object_anchors(right_claim),
                )
                if (
                    not left_objects
                    or not right_objects
                    or left_objects.isdisjoint(right_objects)
                    or not left_objects <= original_objects
                    or not right_objects <= original_objects
                ):
                    continue
                left_periods, right_periods = (
                    _period_anchors(left_claim),
                    _period_anchors(right_claim),
                )
                if left_periods != right_periods or (
                    original_periods and original_periods != left_periods
                ):
                    continue
                left_numbers, right_numbers = (
                    _numeric_anchors(left_claim),
                    _numeric_anchors(right_claim),
                )
                conflict_kinds = {
                    kind
                    for kind, values in left_numbers.items()
                    if len(values) == 1
                    and len(right_numbers.get(kind, set())) == 1
                    and _have_exclusive_values(values, right_numbers[kind])
                    and _candidate_contains_numeric_pair(
                        values,
                        right_numbers[kind],
                        original_numbers.get(kind, set()),
                        kind,
                    )
                }
                if not conflict_kinds:
                    continue
                witnesses = [
                    {
                        "quote_id": quote_id,
                        "material_id": quote["material_id"],
                        "quoted_text": quote["quote"],
                    }
                    for fact in (left_fact, right_fact)
                    for quote in fact.get("quotes", [])
                    for quote_id in quote.get("quote_ids", [])
                ]
                source_ids = list(dict.fromkeys(witness["material_id"] for witness in witnesses))
                if not source_ids or not witnesses:
                    continue
                cores.append(
                    {
                        "issue": f"{left_claim}；{right_claim}",
                        "source_ids": source_ids,
                        "witnesses": witnesses,
                        "composite": True,
                        "identity_object_anchors": sorted(
                            _identity_object_anchors(left_claim)
                            & _identity_object_anchors(right_claim)
                        ),
                    }
                )
                break
            if cores:
                break
    return cores


def _witnesses_share_fact(left: list[dict], right: list[dict]) -> bool:
    for left_witness in left:
        left_quote = left_witness.get("quoted_text", left_witness.get("quote"))
        if not isinstance(left_quote, str) or not left_quote:
            continue
        for right_witness in right:
            if left_witness.get("material_id") != right_witness.get("material_id"):
                continue
            right_quote = right_witness.get("quoted_text", right_witness.get("quote"))
            if not isinstance(right_quote, str) or not right_quote:
                continue
            if left_witness.get("quote_id") == right_witness.get("quote_id"):
                return True
            if left_quote in right_quote or right_quote in left_quote:
                return True
            left_pairs, right_pairs = _bigrams(left_quote), _bigrams(right_quote)
            if (
                left_pairs
                and right_pairs
                and len(left_pairs & right_pairs) / min(len(left_pairs), len(right_pairs)) >= 0.6
            ):
                return True
    return False


def _witnesses_exact_or_contained(left: list[dict], right: list[dict]) -> bool:
    return any(
        left_witness.get("material_id") == right_witness.get("material_id")
        and (
            left_witness.get("quote_id") == right_witness.get("quote_id")
            or (
                isinstance(left_witness.get("quoted_text", left_witness.get("quote")), str)
                and isinstance(right_witness.get("quoted_text", right_witness.get("quote")), str)
                and (
                    left_witness.get("quoted_text", left_witness.get("quote"))
                    in right_witness.get("quoted_text", right_witness.get("quote"))
                    or right_witness.get("quoted_text", right_witness.get("quote"))
                    in left_witness.get("quoted_text", left_witness.get("quote"))
                )
            )
        )
        for left_witness in left
        for right_witness in right
    )


def _custody_stage_anchors(value: str) -> set[str]:
    stages = {
        "seizure": ("扣押", "查扣"),
        "intake": ("入库", "收存"),
        "return": ("返还", "退还", "发还", "归还"),
        "outbound": ("出库", "移出库"),
    }
    return {name for name, terms in stages.items() if any(term in value for term in terms)}


def _same_source_core(
    left_core: dict,
    right_core: dict,
    *,
    require_two_sided_numeric: bool = False,
    explicit_group: bool = False,
) -> bool:
    from .adjudicator import Adjudicator

    left_sources, right_sources = set(left_core["source_ids"]), set(right_core["source_ids"])
    if not left_sources or left_sources != right_sources:
        return False
    left_issue, right_issue = left_core["issue"], right_core["issue"]
    if not _same_issue(left_issue, right_issue):
        return False
    exact_core = _core_text(left_issue) == _core_text(right_issue)
    left_objects, right_objects = _object_anchors(left_issue), _object_anchors(right_issue)
    left_identity_objects = set(
        left_core.get("identity_object_anchors", _identity_object_anchors(left_issue))
    )
    right_identity_objects = set(
        right_core.get("identity_object_anchors", _identity_object_anchors(right_issue))
    )
    if require_two_sided_numeric:
        if len(left_identity_objects) != 1 or left_identity_objects != right_identity_objects:
            return False
    elif explicit_group:
        if left_objects and right_objects and left_objects.isdisjoint(right_objects):
            return False
    elif left_objects or right_objects:
        if not left_objects or left_objects != right_objects:
            return False
    elif not exact_core:
        return False
    left_numbers, right_numbers = _numeric_anchors(left_issue), _numeric_anchors(right_issue)
    same_numeric_kinds = {
        kind
        for kind, values in left_numbers.items()
        if values and right_numbers.get(kind) == values
    }
    if require_two_sided_numeric and not _two_sided_numeric_core(left_numbers, right_numbers):
        return False
    if (
        not require_two_sided_numeric
        and not exact_core
        and not (left_core.get("composite") or right_core.get("composite"))
    ):
        explicit_difference = any(
            Adjudicator._difference_polarity(issue) == "different"
            or any(
                marker in issue
                for marker in ("差异", "不一致", "不相符", "矛盾", "冲突", "不同", "差额")
            )
            for issue in (left_issue, right_issue)
        )
        if not explicit_difference or not same_numeric_kinds:
            return False
    left_stages, right_stages = (
        _custody_stage_anchors(left_issue),
        _custody_stage_anchors(right_issue),
    )
    if left_stages and right_stages and left_stages != right_stages:
        return False

    # Require a matching quote for every source in the complete source set.
    # A single overlapping paragraph cannot identify a shared core.
    return all(
        _witnesses_exact_or_contained(
            [witness for witness in left_core["witnesses"] if witness["material_id"] == mid],
            [witness for witness in right_core["witnesses"] if witness["material_id"] == mid],
        )
        for mid in left_sources
    )


def _same_supported_core(left: dict, right: dict, *, explicit_group: bool = False) -> bool:
    left_cores, right_cores = _source_supported_cores(left), _source_supported_cores(right)
    if not left_cores or not right_cores:
        return False
    return all(
        any(
            _same_source_core(left_core, right_core, explicit_group=explicit_group)
            for right_core in right_cores
        )
        for left_core in left_cores
    ) and all(
        any(
            _same_source_core(left_core, right_core, explicit_group=explicit_group)
            for left_core in left_cores
        )
        for right_core in right_cores
    )


def _verification_requests(item: dict) -> list[str]:
    reason = item.get("reason_check", {})
    proposed = reason.get("verification_requests")
    requests = (
        [value.strip() for value in proposed if isinstance(value, str) and value.strip()]
        if isinstance(proposed, list)
        else []
    )
    narrow = reason.get("narrow_issue", "").strip()
    if narrow and reason.get("verdict") != "supported":
        requests.append(narrow)
    return list(dict.fromkeys(requests))


def _not_shown_claims(item: dict) -> list[str]:
    return list(
        dict.fromkeys(
            fact["claim"].strip()
            for fact in item.get("source_check", {}).get("facts", [])
            if fact.get("status") == "not_shown"
            and isinstance(fact.get("claim"), str)
            and fact["claim"].strip()
        )
    )


def _dedup_issue(item: dict) -> str:
    cores = _source_supported_cores(item)
    if cores:
        return "；".join(core["issue"] for core in cores)
    return _reviewed_core(item)["issue"]


def _issue_link_member(item: dict) -> dict:
    reviewed = _reviewed_core(item)
    return {
        "candidate_id": item["id"],
        "rule_ref": item["finding"].rule_ref,
        "verdict": item["reason_check"]["verdict"],
        "issue": _dedup_issue(item),
        "source_ids": reviewed["source_ids"],
        "source_witness_ids": [witness["quote_id"] for witness in item["witnesses"]],
        "reason": item["reason_check"]["reason"],
        "original_finding": item["original_finding"].model_dump(mode="json"),
        "triage_issue": item["triage"]["issue"] if item["triage"] else "",
        "verification_requests": _verification_requests(item),
        "not_shown_claims": _not_shown_claims(item),
    }


def _shared_core_target(
    item: dict, candidates: list[dict], duplicate_of: dict[str, str]
) -> str | None:
    if item["reason_check"]["verdict"] == "supported" or not (
        item["triage"] and item["triage"]["keep_pending"]
    ):
        return None
    cores = _source_supported_cores(item)
    if not cores:
        return None
    targets: set[str] = set()
    for core in cores:
        matching = {
            duplicate_of.get(candidate["id"], candidate["id"])
            for candidate in candidates
            if candidate["reason_check"]["verdict"] == "supported"
            and any(
                _same_source_core(core, other_core, require_two_sided_numeric=True)
                for other_core in _source_supported_cores(candidate)
            )
        }
        if len(matching) != 1:
            return None
        targets.update(matching)
    return next(iter(targets)) if len(targets) == 1 else None


def _reviewed_core(item: dict) -> dict:
    checked = list(
        dict.fromkeys(
            mid
            for fact in item["source_check"]["facts"]
            if fact["status"] == "supported"
            for mid in fact["source_ids"]
        )
    )
    if item["reason_check"]["verdict"] != "supported":
        triage = item["triage"]
        return {
            "issue": triage["issue"],
            "source_ids": [mid for mid in triage["source_ids"] if mid in checked],
        }
    cited = {citation.material_id for citation in item["finding"].citations}
    return {
        "issue": item["finding"].statement,
        "source_ids": [mid for mid in checked if not cited or mid in cited],
    }


def _same_reviewed_problem(left: dict, right: dict, core_evidence: dict | None = None) -> bool:
    left_core, right_core = _reviewed_core(left), _reviewed_core(right)
    left_ids, right_ids = set(left_core["source_ids"]), set(right_core["source_ids"])
    common = left_ids & right_ids
    same_reviewed_text = bool(
        common and left_ids and right_ids and _same_issue(left_core["issue"], right_core["issue"])
    )
    if not same_reviewed_text:
        return _same_supported_core(
            left, right, explicit_group=core_evidence == "explicit_dedup_group"
        )
    # Direct helper callers predating the witness library remain source-compatible.
    if "witnesses" not in left and "witnesses" not in right:
        return True
    return _same_supported_core(left, right, explicit_group=core_evidence == "explicit_dedup_group")


def _inventory(materials: list[dict]) -> list[dict]:
    documents: dict[str, dict] = {}
    for material in materials:
        source = str(material.get("source_file", ""))
        item = documents.setdefault(
            source,
            {
                "source_file": Path(source).name,
                "doc_type": material.get("doc_type", ""),
                "title": material.get("title", ""),
                "paragraph_count": 0,
            },
        )
        item["paragraph_count"] += 1
    return list(documents.values())


def _sources(finding: Finding, materials: list[dict]) -> list[dict]:
    by_id = {material["material_id"]: material for material in materials}
    cited = [citation.material_id for citation in finding.citations]
    query = _bigrams(finding.statement)

    def rank(material: dict) -> int:
        value = " ".join(str(material.get(key, "")) for key in ("title", "doc_type", "text"))
        return len(query & _bigrams(value))

    ranked = sorted(materials, key=rank, reverse=True)
    best_score = rank(ranked[0]) if ranked else 0
    related = [material for material in ranked if rank(material) >= max(1, best_score // 3)]
    seeds = list(dict.fromkeys(cited + [item["material_id"] for item in related]))
    source_files = {by_id[mid].get("source_file", "") for mid in seeds if mid in by_id}
    selected_ids = list(
        dict.fromkeys(
            seeds
            + [
                material["material_id"]
                for material in materials
                if material.get("source_file", "") in source_files
            ]
        )
    )
    return [
        {
            "material_id": mid,
            "source_file": Path(str(by_id[mid].get("source_file", ""))).name,
            "text": str(by_id[mid].get("text", "")),
        }
        for mid in selected_ids
        if mid in by_id
    ]


def _rule_brief(rules: dict, crime_id: str, finding: Finding) -> dict:
    from .reconciler import CHECK_CATALOG

    catalog_entry = CHECK_CATALOG.get(finding.rule_ref)
    if catalog_entry:
        return {
            "crime_law_ref": rules.get(crime_id, {}).get("law_ref", ""),
            "element": None,
            "check_reference": {
                "rule_ref": finding.rule_ref,
                **catalog_entry,
                "interpretation": "程序化检查标识；legal_review=unreviewed_reference，不是已审核法律规则",
            },
        }
    element_id = finding.rule_ref.rsplit("-", 1)[-1]
    crime = rules.get(crime_id, {})
    element = next(
        (item for item in crime.get("elements", []) if item.get("element_id") == element_id),
        {},
    )
    return {
        "crime_law_ref": crime.get("law_ref", ""),
        "element": element,
    }


def _json_object(content: str) -> dict:
    body = content.strip()
    if body.startswith("```"):
        body = body.split("\n", 1)[-1]
        if body.rstrip().endswith("```"):
            body = body.rstrip()[:-3]
    result = json.loads(body.strip())
    if not isinstance(result, dict):
        raise ValueError("scoped review returned a non-object JSON value")
    return result


_SAFE_VALIDATION_ERRORS = {
    "scoped review returned a non-object JSON value",
    "scoped source check has invalid structure",
    "scoped source check contains invalid fact or source",
    "supported source claim has no source id or exact quote witness",
    "source quote is not a verbatim excerpt from an allowed source",
    "source quote has no exact source position",
    "every supported source id must have its own exact quote witness",
    "scoped reason check has invalid structure",
    "scoped reason check has invalid type assessment",
    "scoped reason check changed a supported type",
    "scoped reason check proposed an uncertain correction",
    "scoped reason check omitted a required type correction",
    "scoped reason check proposed an invalid type correction",
    "scoped reason check has no explanation",
    "scoped reason check has invalid supported_cores",
    "scoped reason check has invalid verification_requests",
}


def _validation_reason(exc: Exception) -> str:
    if isinstance(exc, json.JSONDecodeError):
        return "invalid_json_response"
    return str(exc) if str(exc) in _SAFE_VALIDATION_ERRORS else "response_validation_failed"


def _quote_ids(material_id: str, source_text: str, quote: str) -> list[str]:
    ids = []
    start = 0
    while True:
        offset = source_text.find(quote, start)
        if offset < 0:
            return ids
        digest = hashlib.sha256(f"{material_id}\0{offset}\0{quote}".encode()).hexdigest()[:20]
        ids.append(f"q-{digest}")
        start = offset + 1


def _source_check(content: str, source_texts: dict[str, str]) -> dict:
    result = _json_object(content)
    facts = result.get("facts")
    if not isinstance(facts, list) or not isinstance(result.get("source_limit"), str):
        raise ValueError("scoped source check has invalid structure")
    for fact in facts:
        if not isinstance(fact, dict):
            raise ValueError("scoped source check contains invalid fact or source")
        source_ids = fact.get("source_ids")
        quotes = fact.get("quotes", [])
        if (
            not isinstance(fact.get("claim"), str)
            or not fact["claim"].strip()
            or fact.get("status") not in {"supported", "contradicted", "not_shown"}
            or not isinstance(source_ids, list)
            or any(not isinstance(mid, str) or mid not in source_texts for mid in source_ids)
            or not isinstance(quotes, list)
        ):
            raise ValueError("scoped source check contains invalid fact or source")
        if fact["status"] in {"supported", "contradicted"} and (not source_ids or not quotes):
            raise ValueError("supported source claim has no source id or exact quote witness")
        quoted_source_ids: set[str] = set()
        for witness in quotes:
            if (
                not isinstance(witness, dict)
                or not isinstance(witness.get("material_id"), str)
                or witness["material_id"] not in source_ids
                or witness["material_id"] not in source_texts
                or not isinstance(witness.get("quote"), str)
                or not witness["quote"].strip()
                or witness["quote"] not in source_texts[witness["material_id"]]
            ):
                raise ValueError("source quote is not a verbatim excerpt from an allowed source")
            witness["quote_ids"] = _quote_ids(
                witness["material_id"], source_texts[witness["material_id"]], witness["quote"]
            )
            if not witness["quote_ids"]:
                raise ValueError("source quote has no exact source position")
            quoted_source_ids.add(witness["material_id"])
        if (
            fact["status"] in {"supported", "contradicted"}
            and not set(source_ids) <= quoted_source_ids
        ):
            raise ValueError("every supported source id must have its own exact quote witness")
    return result


def _reason_check(content: str, original_type: str) -> dict:
    result = _json_object(content)
    if result.get("verdict") not in {"supported", "unsupported", "uncertain"} or any(
        not isinstance(result.get(key), str) for key in ("reason", "preserve_point", "narrow_issue")
    ):
        raise ValueError("scoped reason check has invalid structure")
    if (
        result.get("type_verdict") not in {"supported", "incorrect", "uncertain"}
        or result.get("corrected_type") not in {None, "gap", "conflict", "procedure"}
        or not isinstance(result.get("corrected_statement"), str)
    ):
        raise ValueError("scoped reason check has invalid type assessment")
    corrected_type = result["corrected_type"]
    corrected_statement = result["corrected_statement"].strip()
    if result["type_verdict"] == "supported":
        if corrected_type is not None or corrected_statement:
            raise ValueError("scoped reason check changed a supported type")
    elif result["type_verdict"] == "uncertain":
        if corrected_type is not None or corrected_statement:
            raise ValueError("scoped reason check proposed an uncertain correction")
    elif corrected_type is None:
        if corrected_statement or result["verdict"] == "supported":
            raise ValueError("scoped reason check omitted a required type correction")
    elif corrected_type == original_type or not corrected_statement:
        raise ValueError("scoped reason check proposed an invalid type correction")
    if result["verdict"] != "supported" and not result["reason"].strip():
        raise ValueError("scoped reason check has no explanation")
    for key in ("supported_cores", "verification_requests"):
        if key in result and (
            not isinstance(result[key], list)
            or any(not isinstance(value, str) for value in result[key])
        ):
            raise ValueError(f"scoped reason check has invalid {key}")
    return result


def _rule_ref_exists(rules: dict, crime_id: str, rule_ref: str) -> bool:
    from .reconciler import CHECK_CATALOG

    return rule_ref in CHECK_CATALOG or any(
        rule_ref == f"R-{crime_id}-{element.get('element_id', '')}"
        for element in rules.get(crime_id, {}).get("elements", [])
    )


def _corrected_finding(
    finding: Finding,
    judgment: dict,
    rules: dict,
    crime_id: str,
) -> Finding | None:
    corrected_type = judgment["corrected_type"]
    if corrected_type is None or not _rule_ref_exists(rules, crime_id, finding.rule_ref):
        return None
    from .reconciler import CHECK_CATALOG

    catalog_entry = CHECK_CATALOG.get(finding.rule_ref)
    if catalog_entry and (
        corrected_type == "gap" or corrected_type not in catalog_entry.get("allowed_types", [])
    ):
        return None

    values = finding.model_dump(mode="python")
    values.update(
        type=corrected_type,
        dimension=dimension_of(corrected_type),
        statement=judgment["corrected_statement"].strip(),
    )
    if corrected_type == "gap":
        # Real runs use locator-minted L-<run>-<sequence> ids. L:elm placeholders
        # belong to fixtures and cannot ground a live correction.
        if (
            not values["statement"].startswith("在已检索范围内未发现")
            or not values["search_log_ids"]
            or any(
                not isinstance(log_id, str) or not log_id.startswith("L-")
                for log_id in values["search_log_ids"]
            )
        ):
            return None
        values["citations"] = []
    elif not values["citations"] or any(not citation.is_verified for citation in finding.citations):
        return None

    corrected = Finding.model_validate(values)
    return corrected if corrected.grounded else None


def _triage_check(content: str, allowed_ids: set[str]) -> dict:
    result = _json_object(content)
    if (
        not isinstance(result.get("keep_pending"), bool)
        or not isinstance(result.get("issue"), str)
        or not isinstance(result.get("source_ids"), list)
        or not isinstance(result.get("reason"), str)
        or any(mid not in allowed_ids for mid in result["source_ids"])
        or (result["keep_pending"] and not result["issue"].strip())
    ):
        raise ValueError("scoped triage has invalid structure or sources")
    return result


def _dedup_check(content: str, allowed_ids: set[str]) -> list[dict]:
    groups = _json_object(content).get("groups")
    if not isinstance(groups, list):
        raise ValueError("scoped dedup has invalid structure")
    seen: set[str] = set()
    validated = []
    for group in groups:
        if (
            not isinstance(group, dict)
            or not isinstance(group.get("ids"), list)
            or not isinstance(group.get("reason"), str)
            or not group["reason"].strip()
        ):
            raise ValueError("scoped dedup has invalid group")
        ids = group["ids"]
        if (
            len(ids) < 2
            or len(ids) != len(set(ids))
            or any(not isinstance(mid, str) or mid not in allowed_ids or mid in seen for mid in ids)
        ):
            raise ValueError("scoped dedup has invalid ids")
        seen.update(ids)
        # Ignore all model-authored evidence fields: only existing verified quotes are usable.
        validated.append({"ids": list(ids), "reason": group["reason"].strip()})
    return validated


def review(
    findings: list[Finding],
    materials: list[dict],
    rules: dict,
    crime_id: str,
    *,
    chat_fn: Callable | None = None,
    router: ContextRouter | None = None,
    deadline_seconds: float | None = None,
    progress_callback: Callable[[dict], None] | None = None,
) -> ScopedReviewResult:
    """Independently review each candidate; stage failures remain pending and visible."""
    if not findings:
        return ScopedReviewResult(
            findings=[],
            stage_status={"source": "skipped", "semantic": "skipped", "dedup": "skipped"},
        )

    model_chat = chat_fn or llm.chat
    stage_seconds = (
        default_deadline_seconds(len(findings))
        if deadline_seconds is None
        else max(0.0, deadline_seconds)
    )
    deadline_at = time.monotonic() + stage_seconds
    context_router = router or ContextRouter(chat_fn=model_chat)
    inventory = _inventory(materials)
    results: list[dict] = []
    pending: list[dict] = []
    rejected: list[tuple[Finding, str]] = []
    routing_events: list[dict] = []
    call_records: list[dict] = []
    witness_library: dict[str, dict] = {}
    candidate_status: dict[str, dict] = {}
    errors: list[str] = []
    provider = model = ""
    calls = 0
    received_reply = False
    source_stage_failed = False
    semantic_stage_failed = False

    def progress(task: str, candidate_id: str, status: str, message: str) -> None:
        if progress_callback is None:
            return
        candidate_index = (
            int(candidate_id[1:]) + 1
            if candidate_id.startswith("q") and candidate_id[1:].isdigit()
            else len(findings)
        )
        progress_callback(
            {
                "stage": "auditor",
                "event_type": "review_progress",
                "payload": {
                    "task": task,
                    "candidate_id": candidate_id,
                    "candidate_index": candidate_index,
                    "candidates": len(findings),
                    "calls": calls,
                    "status": status,
                },
                "message": message,
            }
        )

    try:
        signature = inspect.signature(model_chat)
        accepts_kwargs = any(
            item.kind == inspect.Parameter.VAR_KEYWORD for item in signature.parameters.values()
        )
        accepts_deadline = "deadline_seconds" in signature.parameters or any(
            item.kind == inspect.Parameter.VAR_KEYWORD for item in signature.parameters.values()
        )
    except (TypeError, ValueError):
        accepts_deadline = model_chat is llm.chat
        accepts_kwargs = model_chat is llm.chat
        signature = None

    def error_detail(exc: Exception) -> str:
        """Persist safe transport metadata; exception messages may contain prompts or keys."""
        response = getattr(exc, "response", None)
        status = getattr(exc, "status_code", None) or getattr(response, "status_code", None)
        if isinstance(status, int) and not isinstance(status, bool) and 100 <= status <= 599:
            return f"status={status}"
        return ""

    def invoke(stage: str, candidate_id: str, system: str, user: str):
        nonlocal calls, provider, model, received_reply
        remaining = max(0.0, deadline_at - time.monotonic()) if deadline_at is not None else None
        if remaining is not None and remaining <= 0:
            raise TimeoutError("review deadline exhausted before model call")
        kwargs = (
            {"deadline_seconds": remaining} if accepts_deadline and remaining is not None else {}
        )
        # These are protective, uncalibrated caps. Reject full oversized inputs
        # rather than clipping source witnesses or silently retrying paid work.
        if len(system) + len(user) > 80_000:
            raise ValueError("scoped_review_input_budget_exceeded")
        for name, value in {
            "max_input_chars": 80_000,
            "max_output_chars": 100_000,
            "max_tokens": AUDITOR_MAX_TOKENS,
            "max_attempts": 1,
        }.items():
            if accepts_kwargs or (signature is not None and name in signature.parameters):
                kwargs[name] = value
        record = {
            "stage": stage,
            "candidate_id": candidate_id,
            "provider": "",
            "model": "",
            "status": "started",
            "response_valid": False,
        }
        call_records.append(record)
        calls += 1
        stage_name = {
            "source": "核对引用原文",
            "source_recheck": "重新核对引用原文",
            "semantic": "核对结论是否有据",
            "triage": "整理待核问题",
            "dedup": "合并重复问题",
        }.get(stage, "核对候选问题")
        ordinal = int(candidate_id[1:]) + 1 if candidate_id.startswith("q") else len(findings)
        progress(stage, candidate_id, "started", f"正在{stage_name}（第 {ordinal} 项）")
        try:
            reply = model_chat("auditor", system, user, **kwargs)
        except Exception as exc:
            record.update(
                status="failed", error_type=type(exc).__name__, error_detail=error_detail(exc)
            )
            progress(stage, candidate_id, "failed", f"{stage_name}调用失败，保留待人工核验")
            raise
        record.update(
            provider=str(getattr(reply, "provider", "")),
            model=str(getattr(reply, "model", "")),
            status="returned",
        )
        provider = record["provider"] or provider
        model = record["model"] or model
        if getattr(reply, "mock", False):
            record.update(status="failed", error_type="mock_response")
            raise RuntimeError("scoped review unexpectedly used a Mock response")
        received_reply = True
        progress(
            stage,
            candidate_id,
            "response_received",
            f"{stage_name}已收到模型回复，正在检查格式与来源",
        )
        return reply, record

    def checked_invoke(stage: str, candidate_id: str, system: str, user: str, validate: Callable):
        from ..diagnostics import log_diagnostic

        current_user = user
        for repair_attempt in range(2):
            reply, record = invoke(stage, candidate_id, system, current_user)
            record["repair_attempt"] = repair_attempt
            try:
                value = validate(reply.content)
            except ValueError as exc:
                reason = _validation_reason(exc)
                record.update(
                    status="validation_failed", error_type=type(exc).__name__, error_reason=reason
                )
                log_diagnostic(
                    {
                        "role": "auditor",
                        "phase": stage,
                        "candidate_id": candidate_id,
                        "status": "validation_failed",
                        "error_reason": reason,
                        "repair_attempt": repair_attempt,
                    }
                )
                progress(stage, candidate_id, "validation_failed", f"模型回复未通过校验：{reason}")
                if repair_attempt:
                    raise
                request = json.loads(user)
                request["repair_instruction"] = (
                    f"上次回复未通过校验：{reason}。请按完整JSON契约重新核对并生成回复。"
                    "不得编造或改写原文引用；每条supported/contradicted事实的全部source_ids"
                    "均须有逐字连续的quotes。type_verdict=supported/uncertain时corrected_type"
                    "必须为JSON null、corrected_statement为空字符串；只有incorrect且明确"
                    "可支持不同类型的替代问题时才给更正。不为通过格式校验升级事实或结论。"
                )
                current_user = json.dumps(request, ensure_ascii=False)
                progress(stage, candidate_id, "repair_started", "正在按原文与输出要求重新核对一次")
            else:
                record["response_valid"] = True
                return value, record

    def capture_router_observations(audit: dict, candidate_id: str) -> None:
        nonlocal calls
        observations = audit.get("request_observations", [])
        if not isinstance(observations, list):
            return
        for observation in observations:
            if not isinstance(observation, dict):
                continue
            call_records.append(
                {
                    "stage": "router_fallback",
                    "candidate_id": candidate_id,
                    "provider": str(observation.get("provider", "")),
                    "model": str(observation.get("model", "")),
                    "status": "returned" if observation.get("success") else "failed",
                    "response_valid": bool(observation.get("valid_response")),
                    "error_type": observation.get("error_kind", ""),
                    "http_attempts": observation.get("http_attempts"),
                }
            )
            calls += 1

    def add_witnesses(evidence: dict, candidate_id: str) -> list[dict]:
        candidate_witnesses: dict[str, dict] = {}
        for fact in evidence.get("facts", []):
            for source_quote in fact.get("quotes", []):
                for quote_id in source_quote.get("quote_ids", []):
                    entry = {
                        "quote_id": quote_id,
                        "material_id": source_quote["material_id"],
                        "quoted_text": source_quote["quote"],
                        "source_match_status": "verbatim",
                        "source_fact_status": fact["status"],
                        "citation_state": "claim",
                    }
                    stored = witness_library.setdefault(
                        quote_id, {**entry, "candidate_ids": [], "claims": []}
                    )
                    if candidate_id not in stored["candidate_ids"]:
                        stored["candidate_ids"].append(candidate_id)
                    claim_record = {
                        "candidate_id": candidate_id,
                        "claim": fact["claim"],
                        "status": fact["status"],
                    }
                    if claim_record not in stored["claims"]:
                        stored["claims"].append(claim_record)
                    if fact["status"] == "supported":
                        candidate_witnesses[quote_id] = entry
        return list(candidate_witnesses.values())

    def unverified_pending(
        candidate_id: str,
        finding: Finding,
        stage: str,
        exc: Exception,
        evidence: dict | None,
        state: dict,
    ) -> None:
        detail = _validation_reason(exc) if isinstance(exc, ValueError) else error_detail(exc)
        reason = f"{stage}阶段未完成：{type(exc).__name__} {detail}".strip()
        errors.append(f"{candidate_id}:{stage}:{type(exc).__name__} {detail}".strip())
        source_ids = list(
            dict.fromkeys(
                [
                    mid
                    for fact in (evidence or {}).get("facts", [])
                    for mid in fact.get("source_ids", [])
                ]
                + [citation.material_id for citation in finding.citations]
            )
        )
        source_witness_ids = sorted(
            {
                quote_id
                for fact in (evidence or {}).get("facts", [])
                for witness in fact.get("quotes", [])
                for quote_id in witness.get("quote_ids", [])
            }
        )
        pending.append(
            {
                "candidate_id": candidate_id,
                "original_finding": finding.model_dump(mode="json"),
                "verdict": "unverified",
                "reason": reason,
                "preserve_point": "",
                "narrow_issue": "",
                "source_ids": source_ids,
                "source_witness_ids": source_witness_ids,
            }
        )
        state.update(
            status="pending", error_type=type(exc).__name__, error_reason=detail, failed_stage=stage
        )

    for index, finding in enumerate(findings):
        item_id = f"q{index}"
        state = {"status": "processing", "source": "pending", "semantic": "skipped"}
        candidate_status[item_id] = state
        evidence = None
        checked_evidence = None
        active_stage = "router"
        progress("candidate", item_id, "started", f"正在核对第 {index + 1}/{len(findings)} 项候选")
        try:
            packet = context_router.materials(
                {
                    "id": "candidate:" + item_id,
                    "candidate": finding.model_dump(mode="json"),
                    "rule": _rule_brief(rules, crime_id, finding),
                },
                materials,
                pinned_ids={citation.material_id for citation in finding.citations},
            )
            audit = getattr(packet, "audit", {})
            if isinstance(audit, dict):
                capture_router_observations(audit, item_id)
                routing_events.append(routing_event(audit, "auditor"))
            sources = [
                {
                    "material_id": material["material_id"],
                    "source_file": Path(str(material.get("source_file", ""))).name,
                    "text": str(material.get("text", "")),
                }
                for material in packet.items
            ]
            source_texts = {source["material_id"]: source["text"] for source in sources}
            candidate = {"id": item_id, "type": finding.type, "statement": finding.statement}
            source_user = json.dumps(
                {
                    "candidate": candidate,
                    "document_inventory": inventory,
                    "selected_excerpts": sources,
                },
                ensure_ascii=False,
            )

            active_stage = "source"
            evidence, call_record = checked_invoke(
                active_stage,
                item_id,
                SOURCE_SYSTEM,
                source_user,
                lambda content, source_texts=source_texts: _source_check(content, source_texts),
            )
            candidate_witnesses = add_witnesses(evidence, item_id)
            checked_evidence = evidence
            state["source"] = "complete"

            active_stage = "semantic"
            reasoning_user = json.dumps(
                {
                    "candidate": {**candidate, "remediation": finding.remediation},
                    "rule": _rule_brief(rules, crime_id, finding),
                    "source_check": evidence,
                    "key_excerpts": sources,
                },
                ensure_ascii=False,
            )
            judgment, call_record = checked_invoke(
                active_stage,
                item_id,
                REASON_SYSTEM,
                reasoning_user,
                lambda content, original_type=finding.type: _reason_check(content, original_type),
            )
            if judgment["verdict"] == "supported" and (
                not evidence["facts"]
                or any(fact["status"] != "supported" for fact in evidence["facts"])
            ):
                has_contradiction = any(
                    fact["status"] == "contradicted" for fact in evidence["facts"]
                )
                judgment = {
                    **judgment,
                    "verdict": "unsupported" if has_contradiction else "uncertain",
                    "reason": (
                        "材料核对未支持全部原子事实主张，结论层不得升级为已确认。"
                        "结论层意见：" + judgment["reason"]
                    ),
                }

            effective_finding = finding
            type_corrected = False
            if judgment["type_verdict"] == "uncertain" and judgment["verdict"] == "supported":
                judgment = {
                    **judgment,
                    "verdict": "uncertain",
                    "reason": "候选类型未能确认，原结论不得按当前类型发布。",
                }
            elif judgment["type_verdict"] == "incorrect":
                corrected = (
                    _corrected_finding(finding, judgment, rules, crime_id)
                    if judgment["verdict"] == "supported"
                    and evidence["facts"]
                    and all(fact["status"] == "supported" for fact in evidence["facts"])
                    else None
                )
                if corrected is not None:
                    corrected_candidate = {
                        "id": item_id,
                        "type": corrected.type,
                        "statement": corrected.statement,
                    }
                    correction_user = json.dumps(
                        {
                            "candidate": corrected_candidate,
                            "document_inventory": inventory,
                            "selected_excerpts": sources,
                        },
                        ensure_ascii=False,
                    )
                    active_stage = "source_recheck"
                    correction_evidence, call_record = checked_invoke(
                        active_stage,
                        item_id,
                        SOURCE_SYSTEM,
                        correction_user,
                        lambda content, source_texts=source_texts: _source_check(
                            content, source_texts
                        ),
                    )
                    candidate_witnesses.extend(add_witnesses(correction_evidence, item_id))
                    checked_evidence = {
                        "facts": evidence["facts"] + correction_evidence["facts"],
                        "source_limit": (
                            evidence["source_limit"]
                            + "；更正陈述："
                            + correction_evidence["source_limit"]
                        ),
                    }
                    if not correction_evidence["facts"] or any(
                        fact["status"] != "supported" for fact in correction_evidence["facts"]
                    ):
                        corrected = None
                        has_contradiction = any(
                            fact["status"] == "contradicted"
                            for fact in correction_evidence["facts"]
                        )
                        judgment = {
                            **judgment,
                            "verdict": "unsupported" if has_contradiction else "uncertain",
                            "reason": (
                                judgment["reason"]
                                + "；更正后的实质表述未通过独立来源复核，不能发布。"
                            ),
                        }
                if corrected is None and judgment["verdict"] == "supported":
                    judgment = {
                        **judgment,
                        "verdict": "uncertain",
                        "reason": (
                            judgment["reason"]
                            + "；类型更正缺少允许的规则引用或有效grounding，不能发布。"
                        ),
                    }
                elif corrected is not None:
                    effective_finding = corrected
                    type_corrected = True

            triage = None
            if judgment["verdict"] != "supported":
                active_stage = "triage"
                triage_user = json.dumps(
                    {
                        "candidate": candidate,
                        "source_check": checked_evidence,
                        "reason_check": judgment,
                        "type_assessment": {
                            "type_verdict": judgment["type_verdict"],
                            "corrected_type": judgment["corrected_type"],
                            "corrected_statement": judgment["corrected_statement"],
                        },
                        "selected_source_ids": [source["material_id"] for source in sources],
                    },
                    ensure_ascii=False,
                )
                reply, call_record = invoke(active_stage, item_id, TRIAGE_SYSTEM, triage_user)
                triage = _triage_check(reply.content, {source["material_id"] for source in sources})
                call_record["response_valid"] = True

            state["semantic"] = "complete"
            state["status"] = "reviewed"
            candidate_witnesses = list(
                {witness["quote_id"]: witness for witness in candidate_witnesses}.values()
            )
            results.append(
                {
                    "id": item_id,
                    "finding": effective_finding,
                    "original_finding": finding,
                    "type_corrected": type_corrected,
                    "sources": sources,
                    "source_check": checked_evidence,
                    "reason_check": judgment,
                    "triage": triage,
                    "witnesses": candidate_witnesses,
                }
            )
        except Exception as exc:
            if active_stage in {"router", "source", "source_recheck"}:
                source_stage_failed = True
                state["source"] = "incomplete"
            semantic_stage_failed = True
            if active_stage in {"semantic", "source_recheck", "triage"}:
                state["semantic"] = "incomplete"
            unverified_pending(
                item_id, finding, active_stage, exc, checked_evidence or evidence, state
            )
            continue
        finally:
            progress(
                "candidate",
                item_id,
                "processed",
                f"已核对 {index + 1}/{len(findings)} 项候选，正在继续审查",
            )

    groups: list[dict] = []
    eligible = [
        item
        for item in results
        if item["reason_check"]["verdict"] == "supported"
        or (item["triage"] and item["triage"]["keep_pending"])
    ]
    dedup_status = "skipped"
    dedup_decisions: list[dict] = []
    if len(eligible) > 1:
        active_stage = "dedup"
        dedup_user = json.dumps(
            {
                "issues": [
                    {
                        "id": item["id"],
                        "type": item["finding"].type,
                        "rule_ref": item["finding"].rule_ref,
                        "statement": item["finding"].statement,
                        "reason_check": item["reason_check"],
                        "triage": item["triage"],
                        "checked_source_ids": _reviewed_core(item)["source_ids"],
                        "supported_cores": [
                            {
                                "issue": core["issue"],
                                "source_ids": core["source_ids"],
                                "source_witnesses": core["witnesses"],
                            }
                            for core in _source_supported_cores(item)
                        ],
                        "verification_requests": _verification_requests(item),
                        "not_shown_claims": _not_shown_claims(item),
                        "effective_issue": _dedup_issue(item),
                        "source_witnesses": [
                            {
                                "quote_id": witness["quote_id"],
                                "material_id": witness["material_id"],
                                "quote": witness["quoted_text"],
                            }
                            for witness in item["witnesses"]
                            if witness["material_id"] in _reviewed_core(item)["source_ids"]
                        ],
                    }
                    for item in eligible
                ]
            },
            ensure_ascii=False,
        )
        try:
            reply, call_record = invoke(active_stage, "dedup", DEDUP_SYSTEM, dedup_user)
            groups = _dedup_check(reply.content, {item["id"] for item in eligible})
            call_record["response_valid"] = True
            dedup_status = "complete"
        except Exception as exc:
            dedup_status = "incomplete"
            errors.append(f"dedup:{type(exc).__name__} {error_detail(exc)}".strip())
            dedup_decision = {
                "accepted": False,
                "reason": "dedup_stage_incomplete_all_reviewed_issues_kept_separate",
                "error_type": type(exc).__name__,
                "error_detail": error_detail(exc),
            }
            dedup_decisions = [dedup_decision]
    else:
        dedup_decisions = []

    by_result_id = {item["id"]: item for item in results}
    duplicate_of: dict[str, str] = {}
    accepted_groups: list[dict] = []
    issue_links: list[dict] = []
    if dedup_status == "complete":
        for group in groups:
            remaining = [by_result_id[item_id] for item_id in group["ids"]]
            partitions: list[list[dict]] = []
            while remaining:
                best: list[dict] = []
                for seed in remaining:
                    clique = [seed]
                    for candidate in remaining:
                        if candidate is seed:
                            continue
                        if all(
                            _same_reviewed_problem(
                                candidate, member, core_evidence="explicit_dedup_group"
                            )
                            for member in clique
                        ):
                            clique.append(candidate)
                    if len(clique) > len(best):
                        best = clique
                if len(best) < 2:
                    break
                partitions.append(best)
                selected = {member["id"] for member in best}
                remaining = [member for member in remaining if member["id"] not in selected]

            valid_subgroups = []
            for members in partitions:

                def rank(item: dict) -> tuple[bool, int, int]:
                    cited = {citation.material_id for citation in item["finding"].citations}
                    supported = set(_reviewed_core(item)["source_ids"])
                    return (
                        item["reason_check"]["verdict"] == "supported",
                        len(cited & supported),
                        len(supported),
                    )

                winner = max(members, key=rank)
                member_ids = [member["id"] for member in members]
                valid_subgroups.append(member_ids)
                duplicate_of.update(
                    {
                        member["id"]: winner["id"]
                        for member in members
                        if member["id"] != winner["id"]
                    }
                )
                accepted_group = {"ids": member_ids, "reason": group["reason"]}
                accepted_groups.append(accepted_group)
                issue_links.append(
                    {
                        "winner_id": winner["id"],
                        "confirmed": winner["reason_check"]["verdict"] == "supported",
                        "canonical_issue": winner["finding"].statement,
                        "canonical_rule_ref": winner["finding"].rule_ref,
                        "source_witness_ids": [
                            witness["quote_id"] for witness in winner["witnesses"]
                        ],
                        "members": [_issue_link_member(member) for member in members],
                    }
                )
            dedup_decisions.append(
                {
                    "group": group,
                    "accepted": bool(valid_subgroups),
                    "valid_subgroups": valid_subgroups,
                    "unmerged_ids": [member["id"] for member in remaining],
                    "reason": (
                        "verifiable_subgroups_extracted"
                        if valid_subgroups
                        else "no_pair_shared_a_verifiable_fact_core"
                    ),
                }
            )

    if dedup_status == "complete":
        for item in results:
            target_id = _shared_core_target(item, results, duplicate_of)
            if target_id is None or item["id"] in duplicate_of:
                continue
            duplicate_of[item["id"]] = target_id
            linked_group = next(
                (group for group in accepted_groups if target_id in group["ids"]), None
            )
            if linked_group is None:
                linked_group = {
                    "ids": [target_id],
                    "reason": "Candidates share an independently source-supported fact core.",
                }
                accepted_groups.append(linked_group)
            if item["id"] not in linked_group["ids"]:
                linked_group["ids"].append(item["id"])
                linked_group["reason"] += (
                    f"附属候选{item['id']}的同一有据核心已归并；"
                    "其后续核验请求和未验证影响保留在成员审计中。"
                )

            issue_link = next(
                (link for link in issue_links if link["winner_id"] == target_id), None
            )
            if issue_link is None:
                target = by_result_id[target_id]
                issue_link = {
                    "winner_id": target_id,
                    "confirmed": True,
                    "canonical_issue": target["finding"].statement,
                    "canonical_rule_ref": target["finding"].rule_ref,
                    "source_witness_ids": [witness["quote_id"] for witness in target["witnesses"]],
                    "members": [_issue_link_member(target)],
                }
                issue_links.append(issue_link)
            if all(member["candidate_id"] != item["id"] for member in issue_link["members"]):
                issue_link["members"].append(_issue_link_member(item))
            dedup_decisions.append(
                {
                    "group": {
                        "ids": [target_id, item["id"]],
                        "reason": "Shared source-supported fact core; follow-up requests remain attached.",
                    },
                    "accepted": True,
                    "valid_subgroups": [[target_id, item["id"]]],
                    "unmerged_ids": [],
                    "reason": "source_supported_core_linked_to_existing_finding",
                }
            )

    kept: list[Finding] = []
    for item in results:
        finding = item["finding"]
        original_finding = item["original_finding"]
        judgment = item["reason_check"]
        item_id = item["id"]
        state = candidate_status[item_id]
        if item_id in duplicate_of:
            rejected.append((original_finding, f"duplicate of {duplicate_of[item_id]}"))
            state.update(status="duplicate", duplicate_of=duplicate_of[item_id])
            continue
        if judgment["verdict"] == "supported":
            if item["type_corrected"]:
                rejected.append(
                    (
                        original_finding,
                        f"类型经独立复核更正为 {finding.type}，沿用原规则和检索依据",
                    )
                )
            kept.append(finding)
            state["status"] = "confirmed"
            continue
        rejected.append((original_finding, judgment["reason"]))
        triage = item["triage"]
        if not triage or not triage["keep_pending"]:
            state["status"] = "rejected"
            continue
        if not _source_supported_cores(item):
            rejected[-1] = (
                original_finding,
                judgment["reason"] + "；来源核验没有支持可独立列出的异常核心，仅保留原候选审计。",
            )
            state.update(
                status="rejected",
                pending_block_reason="no_source_supported_issue_core",
                verification_requests=_verification_requests(item),
            )
            continue
        state["status"] = "pending"
        supported_cores = _source_supported_cores(item)
        pending.append(
            {
                "candidate_id": item_id,
                "original_finding": original_finding.model_dump(mode="json"),
                "verdict": judgment["verdict"],
                "reason": judgment["reason"],
                "preserve_point": judgment["preserve_point"],
                "narrow_issue": "；".join(core["issue"] for core in supported_cores),
                "triage_issue": triage["issue"],
                "source_ids": list(
                    dict.fromkeys(mid for core in supported_cores for mid in core["source_ids"])
                ),
                "source_witness_ids": [
                    witness["quote_id"] for core in supported_cores for witness in core["witnesses"]
                ],
                "triage_reason": triage["reason"],
                "proposed_type": judgment["corrected_type"],
                "supported_cores": [core["issue"] for core in supported_cores],
                "verification_requests": _verification_requests(item),
                "not_shown_claims": _not_shown_claims(item),
            }
        )

    incomplete = source_stage_failed or semantic_stage_failed or dedup_status == "incomplete"
    stage_status = {
        "source": "incomplete" if source_stage_failed else "complete",
        "semantic": "incomplete" if semantic_stage_failed else "complete",
        "dedup": dedup_status,
    }
    return ScopedReviewResult(
        findings=kept,
        pending=pending,
        rejected=rejected,
        duplicate_groups=accepted_groups,
        provider=provider,
        model=model,
        performed=received_reply,
        error="; ".join(dict.fromkeys(errors))[:500] if incomplete else "",
        calls=calls,
        routing_events=routing_events,
        issue_links=issue_links,
        dedup_decisions=dedup_decisions,
        stage_status=stage_status,
        candidate_status=candidate_status,
        call_records=call_records,
        witness_library=witness_library,
    )
