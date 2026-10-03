"""印证 · Legacy Builder 兼容模块—共享解析/流式工具保留。

真实模式的旧业务入口统一委托 functional_builder.build，避免绕过统一预算和草稿边界。
历史实现只用于显式 Mock 夹具；共享解析和转换工具仍供现有调用方使用。

输入：段落级 Material 列表 + 规则表（crime224/266/176 YAML）
输出：候选问题和覆盖草稿。真实模式不在本模块生成权威覆盖判断。
旧 build_stream 在真实模式完成 Builder 后输出候选；实时进度由主链回调提供。
"""

from __future__ import annotations

import json
import re
from difflib import SequenceMatcher
from pathlib import Path

from ..schemas import Citation, Finding, dimension_of
from . import llm

PROMPT_VERSION = "builder-v0.7"  # v0.6.1 + 三性标注 + 结构化 procedure_checks 法律后果引用
LEGACY_BUILDER_STATUS = "mock_only_real_delegates_to_functional"


def _functional_compat(
    materials: list[dict],
    rules: dict,
    crime_id: str,
    run_id: str,
    search_log_ids: list[str],
    entrypoint: str,
) -> tuple[list[Finding], list[dict], list[dict], dict]:
    from .functional_builder import build as functional_build

    findings, coverage, events, metadata = functional_build(
        materials, rules, crime_id, run_id, search_log_ids
    )
    return findings, coverage, events, {**metadata, "legacy_entrypoint": entrypoint}

SYSTEM = (
    "你是刑事案审辅助系统的链条构建者。依据给定的证据标准规则表，从卷宗材料中"
    "抽取证据要素、判定各构成要件的证据覆盖，并产出疑似问题结论。"
    "硬性要求：1) conflict/procedure 类结论必须引用卷宗原文片段（逐字，quoted_text）；"
    "2) gap 类结论 statement 必须以「在已检索范围内未发现」开头，并引用检索日志 id；"
    "3) 每个构成要件都必须给出覆盖判定，search_log_ids 引用系统提供的检索日志 id；"
    "4) 缺口主动报缺：把规则表每个要件的 required_evidence 类型与卷宗材料清单"
    "（material_id + doc_type）逐一对照，凡标准要求应存在而卷宗中未出现的证据类型，"
    "必须产出对应 gap 类结论（rule_ref 指向该要件，search_log_ids 引用该要件检索日志）；"
    "coverage 判为 partial/missing 的要件，其缺失的每类 required_evidence "
    "都必须逐类产出 gap，不得用一条笼统 gap 概括；"
    "5) 金额勾稽（做减法）：把统计表合计、审计认定合计、流水入账合计各自加总并"
    "两两对比，任何差额都要检查卷内是否有差异说明——无说明即产出 conflict；"
    "供述/陈述与审计覆盖不一致（如大额资金去向无记录）同样产出 conflict；"
    "但差额幅度 ≤1% 且审计已说明合理来源（如按约定浮动缴纳）的，"
    "属于正常情形，不作为冲突产出；"
    "6) 程序核对（逐条过）：把规则表 procedure_checks 清单逐条对照卷宗材料核验，"
    "发现违反即产出 procedure 类结论并引用对应材料原文——一条都不许跳过，"
    "也不得只挑熟悉的两三条。procedure_checks 每项含 check（核对项）/legal_basis"
    "（法条依据）/consequence（法律后果），产出的程序结论须在 remediation 中引用"
    "对应 legal_basis，并在 statement 中点明 consequence（补正或排除的后果）——"
    "这是非法证据排除维度的落地要求；"
    "7) rule_ref 格式铁律：必须严格形如 R-<crime_id>-<element_id>，其中 crime_id"
    "和 element_id 必须逐字采用当前提示指定罪名及其规则表中的值；绝对不得改写罪名"
    "或套用其他罪名的编号——不匹配的结论将被系统直接拦截，等于白写；"
    "8) 只输出 JSON。"
)

_JSON_INSTR = (
    '输出JSON：{"findings":[{"type":"gap|conflict|procedure","statement":"…",'
    '"severity":"high|medium|low","citations":[{"material_id":"…","quoted_text":"原文片段"}],'
    '"rule_ref":"R-<crime_id>-<elm>","search_log_ids":["L-…"],"remediation":"…"}],'
    '"coverage":[{"element_id":"elm…","verdict":"covered|partial|missing",'
    '"search_log_ids":["L-…"],"linked_material_ids":[],"note":"…"}]}'
)


def _extract_json(text: str) -> str:
    """剥掉 markdown 围栏与前后杂文，取第一个 { 到最后一个 }。"""
    t = text.strip()
    if t.startswith("```"):
        t = re.sub(r"^```[A-Za-z]*\s*", "", t)
        if t.rstrip().endswith("```"):
            t = t.rstrip()[:-3]
    i, j = t.find("{"), t.rfind("}")
    return t[i : j + 1] if 0 <= i < j else t


def _loads_model_json(reply: str) -> dict:
    """兼容名（旧测试引用）：_extract_json 剥壳 + raw_decode 兜底取第一个完整对象。"""
    text = _extract_json(reply)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        obj, _end = json.JSONDecoder().raw_decode(text.lstrip())
        return obj


def to_finding(c: dict) -> Finding:
    """模型候选 dict → Finding（build/build_stream/reconciler 共用映射）。"""
    return Finding(
        type=c["type"],
        dimension=dimension_of(c["type"]),
        statement=c["statement"],
        severity=c.get("severity", "medium"),
        rule_ref=c.get("rule_ref", ""),
        citations=[
            Citation(material_id=x["material_id"], quoted_text=x["quoted_text"])
            for x in c.get("citations", [])
        ],
        search_log_ids=c.get("search_log_ids", []),
        remediation=c.get("remediation", ""),
    )


def _user_prompt(
    materials: list[dict], rules: dict, crime_id: str, search_log_ids: list[str]
) -> str:
    """v0.6 提示：材料清单单独列出，供模型做 required_evidence 对照报缺；
    实务口径参考（MIT 裁判规则库三案由精选卡）一并注入。"""
    crime_rules = rules.get(crime_id, {})
    rule_brief = json.dumps(crime_rules, ensure_ascii=False)
    inventory = "\n".join(f"- {m['material_id']} | {m['doc_type']}" for m in materials)
    materials_brief = "\n".join(
        f"[{m['material_id']}|{m['doc_type']}]\n{m['text']}" for m in materials
    )
    logs_brief = "本次运行可引用的检索日志 id：" + "、".join(search_log_ids)
    return (
        f"== 当前适用罪名 ==\n{_crime_scope(crime_id)}\n\n"
        f"== 规则表 ==\n{rule_brief}\n\n{_judicial_brief(crime_id)}\n\n"
        f"== 卷宗材料清单（缺什么在此对照）==\n{inventory}\n\n"
        f"== 卷宗材料全文 ==\n{materials_brief}\n\n"
        f"== {logs_brief} ==\n\n{_JSON_INSTR}"
    )


def _crime_scope(crime_id: str) -> str:
    """把当前罪名写明，避免模型沿用其他请求或提示中的罪名编号。"""
    return (
        f"当前 crime_id={crime_id}。仅适用本次规则表中 {crime_id} 的构成要件；"
        f"rule_ref 必须使用 R-{crime_id}-<element_id>，element_id 必须取自该规则表。"
    )


JUDICIAL_RULES_PATH = Path("data/standards/judicial_rules.json")
EVIDENCE_REVIEW_PATH = Path("data/standards/evidence_review_rules.yaml")

# doc_type（契约九值）→ 刑诉法第50条八类法定证据
_DOC_TYPE_TO_EVIDENCE = {
    "讯问笔录": "犯罪嫌疑人被告人供述和辩解",
    "询问笔录": "被害人陈述",
    "司法审计报告": "鉴定意见",
    "价格认定书": "鉴定意见",
    "合同": "书证",
    "发票": "书证",
    "银行流水": "书证",
    "提取笔录": "视听资料电子数据",
    "其他": "物证",
}


def _evidence_review_brief(materials: list[dict]) -> str:
    """按卷宗实际证据类型生成《八类法定证据审查细则》要点文本。

    **保留但已不注入 Builder 提示词**（D29）：A/B 对照实测（tests/evals/ab_injection_test.py，
    n=2×2 案例A）注入后检出率 80%→60%——细则文本稀释了 Builder 对卷宗本身的注意力。
    细则层转 Auditor 侧（auditor._review_context + 每条结论 payload），本函数保留为
    **该 A/B 实验的对照臂**（脚本靠 patch 它做开/关对照），不得再注入 build 提示词。
    """
    try:
        import yaml

        db = yaml.safe_load(EVIDENCE_REVIEW_PATH.read_text(encoding="utf-8"))
    except Exception:  # 文件缺失/YAML 语法错 → 静默跳过（不阻断案审）
        return ""
    types = (db or {}).get("evidence_types") or {}
    present = []
    for m in materials:
        ev = _DOC_TYPE_TO_EVIDENCE.get(m.get("doc_type", ""), "物证")
        if ev not in present:
            present.append(ev)
    if not present:
        return ""
    lines = ["\n== 证据分类审查要点（刑诉法第50条八类法定证据，按卷宗实际类型给）=="]
    for ev in present:
        spec = types.get(ev)
        if not spec:
            continue
        lines.append(f"\n【{ev}】（{spec.get('legal_basis', '')}）")
        for p in spec.get("review_points", []):
            lines.append(f"  - {p}")
        if spec.get("key_risk"):
            lines.append(f"  ⚠ 主要风险：{spec['key_risk']}")
    return "\n".join(lines)


def _judicial_brief(crime_id: str) -> str:
    """裁判规则库口径卡片（MIT，精选≤6条/案由）——给 Builder 实务口径参照。"""
    try:
        db = json.loads(JUDICIAL_RULES_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    cards = db.get(crime_id, {}).get("rules", [])
    if not cards:
        return ""
    lines = [
        f"- 【{c['争议焦点']}】裁判规则：{c['裁判规则']}｜判断标准：{c['判断标准']}" for c in cards
    ]
    return "\n== 实务口径参考（权威裁判规则库精选，判断时对照）==\n" + "\n".join(lines)


def _attach_gap_logs(findings: list[Finding]) -> None:
    """gap 候选机械补挂日志（2026-09-24 patch，三路共用）：v0.6 逐类报缺产出的
    gap 常漏 search_log_ids 或写错占位符 → 被 Auditor 拦（线上实测 3 条）。
    D19 语义下 gap 的 grounding 就是所属要件的检索日志——rule_ref 可解析出 elmN
    即自动补挂占位符 L:elmN（orchestrator remap 映射真实 id）。"""
    for f in findings:
        if f.type == "gap" and not f.search_log_ids:
            m = re.search(r"elm\d+", f.rule_ref or "")
            if m:
                f.search_log_ids = [f"L:{m.group(0)}"]


def _parse_with_retry(user: str, fixture: dict | None, force_mock: bool) -> dict:
    """解析模型输出；大卷宗长输出偶发未转义引号——落盘备查并重打一次。"""
    reply = llm.chat("builder", SYSTEM, user, fixture=fixture, force_mock=force_mock)
    try:
        return json.loads(_extract_json(reply.content))
    except json.JSONDecodeError:
        from pathlib import Path

        Path("data/debug").mkdir(parents=True, exist_ok=True)
        Path("data/debug/builder_raw_malformed.json").write_text(reply.content, encoding="utf-8")
        reply = llm.chat("builder", SYSTEM, user, fixture=fixture, force_mock=force_mock)
        return json.loads(_extract_json(reply.content))


def build(
    materials: list[dict],
    rules: dict,
    crime_id: str,
    run_id: str,
    search_log_ids: list[str],
    fixture: dict | None = None,
    mock: bool = False,
):
    """兼容入口：真实模式委托 Functional Builder；显式 Mock 复放历史夹具。

    返回 (findings, coverage, events, meta)。

    search_log_ids：检索基础设施为本次运行落盘的日志 id（模型只能引用，不能自造）。
    mock=True 强制 Mock（API 演示模式——Key 就绪也不花钱不联网）。
    """
    if not mock:
        return _functional_compat(
            materials, rules, crime_id, run_id, search_log_ids, "build"
        )
    user = _user_prompt(materials, rules, crime_id, search_log_ids)
    reply = llm.chat("builder", SYSTEM, user, fixture=fixture, force_mock=mock)
    data = _loads_model_json(reply.content)

    findings = [to_finding(c) for c in data.get("findings", [])]
    _attach_gap_logs(findings)
    coverage = data.get("coverage", [])
    meta = {"provider": reply.provider, "model": reply.model, "prompt_version": PROMPT_VERSION}
    events = [
        {
            "stage": "builder",
            "event_type": "stage_completed",
            "payload": {"candidates": len(findings), "coverage": len(coverage)},
            "message": f"抽取完成：{len(findings)} 条候选结论，{len(coverage)} 项要件覆盖判定",
        }
    ]
    return findings, coverage, events, meta


class _FindingStreamScanner:
    """从流式 JSON 增量中提取 findings 数组内逐个完整对象。

    字符串感知的花括号配平（引号内的 {} 不计数）；跨增量边界安全
    （seek 态保留 12 字符余量防 "findings" 关键词被切块截断）。
    仅用于实时事件——权威结果始终以最终全量解析为准。
    """

    __slots__ = ("buf", "pos", "state", "depth", "in_str", "esc", "obj_start")

    def __init__(self):
        self.buf = ""
        self.pos = 0
        self.state = "seek"  # seek（找 "findings":[ ）→ array → done
        self.depth = 0
        self.in_str = False
        self.esc = False
        self.obj_start = -1

    def reset(self):
        self.__init__()

    def feed(self, piece: str) -> list[str]:
        self.buf += piece
        out: list[str] = []
        i = self.pos
        n = len(self.buf)
        while i < n:
            ch = self.buf[i]
            if self.state == "seek":
                idx = self.buf.find('"findings"', i)
                if idx == -1:
                    self.pos = max(i, n - 12)  # 余量防关键词跨块
                    i = n  # 本块无可推进，退出等下一块（防死循环）
                else:
                    j = self.buf.find("[", idx)
                    if j == -1:
                        self.pos = idx
                        i = n
                    else:
                        self.state = "array"
                        i = j + 1
            elif self.state == "array":
                if self.in_str:
                    if self.esc:
                        self.esc = False
                    elif ch == "\\":
                        self.esc = True
                    elif ch == '"':
                        self.in_str = False
                else:
                    if ch == '"':
                        self.in_str = True
                    elif ch == "{":
                        if self.depth == 0:
                            self.obj_start = i
                        self.depth += 1
                    elif ch == "}":
                        self.depth -= 1
                        if self.depth == 0 and self.obj_start >= 0:
                            out.append(self.buf[self.obj_start : i + 1])
                            self.obj_start = -1
                    elif ch == "]" and self.depth == 0:
                        self.state = "done"
                i += 1
            else:
                break
        self.pos = i if self.state != "seek" else self.pos
        # 对象间已消费前缀可安全丢弃（防长卷宗 buf 无限膨胀）
        if self.state == "array" and self.obj_start < 0 and self.pos > 8192:
            self.buf = self.buf[self.pos :]
            self.pos = 0
        return out


def build_stream(
    materials: list[dict],
    rules: dict,
    crime_id: str,
    run_id: str,
    search_log_ids: list[str],
    fixture: dict | None = None,
    mock: bool = False,
):
    """兼容迭代接口；真实模式在 Functional Builder 完成后输出候选。

    yield ("candidate", 候选raw_dict, 序号n)；主链的实时阶段进度使用新 Builder 回调。
    yield ("reset", None, 0) —— 网络重试，消费方应清空对应状态；
    return (findings, coverage, events, meta) —— 全量候选与覆盖草稿（与 build 同构）。
    """
    if not mock:
        result = _functional_compat(
            materials, rules, crime_id, run_id, search_log_ids, "build_stream"
        )
        result[3]["candidate_delivery"] = "after_builder_complete"
        for index, finding in enumerate(result[0], 1):
            yield ("candidate", finding.model_dump(mode="json"), index)
        return result
    user = _user_prompt(materials, rules, crime_id, search_log_ids)

    scanner = _FindingStreamScanner()
    reply = None
    n = 0
    for kind, val in llm.chat_iter("builder", SYSTEM, user, fixture=fixture, force_mock=mock):
        if kind == "reset":
            scanner.reset()
            n = 0
            yield ("reset", None, 0)
        elif kind == "delta":
            for obj_text in scanner.feed(val):
                try:
                    raw = json.loads(obj_text)
                except json.JSONDecodeError:
                    continue
                if isinstance(raw, dict) and "type" in raw and "statement" in raw:
                    n += 1
                    yield ("candidate", raw, n)
        elif kind == "reply":
            reply = val

    try:
        data = _loads_model_json(reply.content)
    except (json.JSONDecodeError, ValueError):
        data = _parse_with_retry(user, fixture, mock)  # 偶发脏输出：非流式重打一次
    findings = [to_finding(c) for c in data.get("findings", [])]
    _attach_gap_logs(findings)
    coverage = data.get("coverage", [])
    meta = {"provider": reply.provider, "model": reply.model, "prompt_version": PROMPT_VERSION}
    events = [
        {
            "stage": "builder",
            "event_type": "stage_completed",
            "payload": {"candidates": len(findings), "coverage": len(coverage)},
            "message": f"抽取完成：{len(findings)} 条候选结论，{len(coverage)} 项要件覆盖判定",
        }
    ]
    return findings, coverage, events, meta


# ---- 分块抽取（设计书 §1.7⑥）：大卷宗 map-reduce --------------------------

CHUNK_SIZE = 5
AUTO_CHUNK_THRESHOLD = 15  # >15 材料走分块（14 材料属分块下界有跨块损失，整包质量更优）
CHUNK_SYSTEM_EXTRA = (
    "本块仅提供部分卷宗材料的全文——只允许引用【本块材料全文】中出现的原文；"
    "材料清单仅供了解全卷结构，不得引用其中未给出全文的材料。"
    "本块看不到全卷，gap 只能作为本块未见的局部候选，不能断言全卷缺失；"
    "系统不会直接放行局部 gap，全卷缺口由 reduce 阶段统一逐证据类型判断。"
    "另外逐块采集关键事实句：把含日期、金额、姓名、账号、时间节点的原文句子"
    "（无论与结论是否相关都要采）放入输出 JSON 的 key_facts 数组，格式："
    '[{"material_id":"…","quoted_text":"原句"}]。'
)
KEYFACTS_INSTR = (
    '附加输出要求：在 JSON 顶层增加 "key_facts" 数组——采集本块材料中含'
    "日期、金额、姓名、账号、时间节点的原文句子（无论与结论是否相关都要采），"
    '格式 [{"material_id":"…","quoted_text":"逐字原句"}]。'
)
REDUCE_SYSTEM = (
    "你是刑事案审辅助系统的跨块核对员。下面是全卷各块已采集的关键事实句"
    "（均为卷宗原文）、各块覆盖观察与各块已产出的结论清单。你的任务："
    "一、找出跨材料矛盾——陈述与流水的时间/金额不一致、供述与审计覆盖不一致、"
    "文书之间的口径冲突；二、综合所有块的覆盖观察，给出全卷覆盖判定；"
    "三、只根据全卷清单和观察，对确实缺失的 required_evidence 类型逐类输出 gap。"
    "每个要件的每个缺失证据类型最多一条 gap，不能把不同块的局部未见重复报成全卷缺失。"
    "覆盖判定要求：局部 missing 只表示本块未见，不能覆盖其他块的 linked_material_ids、"
    "partial/covered 观察或事实句；missing 仅在全卷均无支持材料时使用。只有规则要求的"
    "证据类型均有材料支持时才判 covered，且 note 必须说明证据类型及支持材料；"
    "证据不足但有支持材料时判 partial。"
    "硬性要求：1) 只允许引用 key_facts 中给出的原句（quoted_text 逐字）；"
    "2) 单材料内部的程序瑕疵不要重复产出（各块已查过）；"
    "3) 覆盖数组需按当前罪名规则表逐要件输出；"
    "4) gap 的 statement 必须以「在已检索范围内未发现」开头并指向本罪名要件；"
    "5) 只输出 JSON。"
)


_COVERAGE_VERDICTS = {"covered", "partial", "missing", "not_applicable", "disputed"}


def _coverage_rules_brief(crime_rules: dict) -> str:
    """Reduce 仅需当前罪名的要件与必要证据标准，避免再复制完整规则表。"""
    elements = []
    for element in crime_rules.get("elements", []):
        elements.append(
            {
                "element_id": element.get("element_id", ""),
                "desc": element.get("desc", ""),
                "required_evidence": element.get("required_evidence", []),
            }
        )
    return json.dumps({"elements": elements}, ensure_ascii=False, separators=(",", ":"))


def _merge_coverage(
    crime_rules: dict,
    observations: dict[str, list[dict]],
    reduced: list[dict],
    material_ids: set[str],
    search_log_ids: list[str],
) -> list[dict]:
    """按全卷观察合并覆盖；局部 missing 不可抹掉其他块的证据链接。"""
    reduced_by_elm = {
        cv.get("element_id"): cv for cv in reduced if isinstance(cv, dict) and cv.get("element_id")
    }
    valid_logs = set(search_log_ids)
    merged: list[dict] = []

    for element in crime_rules.get("elements", []):
        eid = element.get("element_id")
        if not eid:
            continue
        seen = observations.get(eid, [])
        aggregate = dict(reduced_by_elm.get(eid) or {})
        coverage_sources = [*seen, aggregate] if aggregate else seen
        linked = list(
            dict.fromkeys(
                mid
                for cv in coverage_sources
                for mid in (
                    cv.get("linked_material_ids", [])
                    if isinstance(cv.get("linked_material_ids", []), list)
                    else []
                )
                if isinstance(mid, str) and mid in material_ids
            )
        )
        logs = list(
            dict.fromkeys(
                log_id
                for cv in coverage_sources
                for log_id in (
                    cv.get("search_log_ids", [])
                    if isinstance(cv.get("search_log_ids", []), list)
                    else []
                )
                if isinstance(log_id, str) and log_id in valid_logs
            )
        )
        verdict = aggregate.get("verdict")
        if verdict not in _COVERAGE_VERDICTS:
            # Without a usable whole-volume reduction, local positive signals are
            # enough for partial, never enough to claim complete coverage.
            states = {cv.get("verdict") for cv in seen}
            if states == {"not_applicable"}:
                verdict = "not_applicable"
            elif states == {"disputed"}:
                verdict = "disputed"
            elif linked or states & {"covered", "partial"}:
                verdict = "partial"
            else:
                verdict = "missing"

        local_positive = any(cv.get("verdict") in {"covered", "partial"} for cv in seen)
        # A valid reduce verdict represents the whole dossier. Local links can be
        # irrelevant to this element, so they must not override an explicit
        # whole-volume missing verdict.
        # A covered verdict needs at least one concrete link into this volume.
        if verdict == "covered" and (not linked or not str(aggregate.get("note", "")).strip()):
            verdict = "partial" if local_positive else "missing"

        aggregate.update(
            element_id=eid,
            verdict=verdict,
            search_log_ids=logs,
            linked_material_ids=linked,
        )
        merged.append(aggregate)
    return merged


def _gap_group_key(finding: Finding, element: dict) -> str:
    """按规则证据类型归并局部缺口；未知类型只合并完全同文案。"""
    for index, spec in enumerate(element.get("required_evidence", [])):
        for term in (spec.get("type", ""), spec.get("desc", "")):
            if isinstance(term, str) and len(term) >= 2 and term in finding.statement:
                return f"type:{index}"
    return "text:" + re.sub(r"[\W_]+", "", finding.statement.casefold())


_ALTERNATIVE_PATH_ALIASES = {
    "amount": ("数额较大",),
    "multiple_theft": ("多次盗窃",),
    "home_theft": ("入户盗窃",),
    "weapon_theft": ("携带凶器",),
    "pickpocketing": ("扒窃",),
}
_ALTERNATIVE_PATH_SIGNALS = {
    "multiple_theft": (
        re.compile(r"(?:二年内|两年内).{0,8}(?:三次|3次)"),
        re.compile(r"多次盗窃"),
        re.compile(r"(?:因盗窃|盗窃前科|盗窃记录).{0,12}(?:判刑|刑罚|处罚|前科|再次)"),
    ),
    "home_theft": (
        re.compile(r"(?:进入|闯入|侵入|入户).{0,10}(?:住宅|住处|家中|家里|民宅)"),
        re.compile(r"(?:住宅|住处|家中|家里|民宅).{0,10}(?:被盗|盗窃|拿走|取走)"),
        re.compile(r"入户盗窃"),
    ),
    "weapon_theft": (
        re.compile(
            r"(?:携带|持有|手持|随身携带|带着|拿着).{0,8}(?:凶器|管制刀具|刀具|匕首|枪支|枪|棍棒|器械|爆炸物)"
        ),
        re.compile(
            r"(?:凶器|管制刀具|刀具|匕首|枪支|枪|棍棒|器械|爆炸物).{0,8}(?:携带|持有|作案|盗窃)"
        ),
    ),
    "pickpocketing": (
        re.compile(r"扒窃"),
        re.compile(r"从.{0,10}(?:口袋|衣袋|随身物品|背包|包内).{0,8}(?:偷|窃|取走)"),
        re.compile(r"(?:口袋|衣袋|随身物品|背包|包内).{0,8}(?:被盗|被偷|被窃)"),
    ),
}
_AMOUNT_PATH_SIGNAL = re.compile(
    r"(?:价值|价格|认定金额|购入价|估价|估值).{0,12}\d{2,}(?:\.\d+)?"
    r"\s*(?:元|万元)?|\d{2,}(?:\.\d+)?\s*(?:元|万元).{0,8}"
    r"(?:价值|价格|认定|购入价)"
)
_NEGATED_PATH_SIGNAL = re.compile(
    r"未发现|未见|未有|未曾|不曾|没有|并无|否认|不存在|未携带|未进入|未盗窃|"
    r"未取得|未查到|無前科|无前科|未发生|不构成|是否|有无"
)
_GAP_WORDING = re.compile(r"未发现|未见|缺少|缺失|缺乏|未附|未提供|不足|不完整|无法核验")


def _alternative_path_specs(element: dict) -> dict[str, dict]:
    """只识别规则明示“路径之一”且逐类标注路径的 required_evidence。"""
    description = str(element.get("desc", ""))
    if "之一" not in description or "路径" not in description:
        return {}

    branches: dict[str, dict] = {}
    for spec in element.get("required_evidence", []):
        if not isinstance(spec, dict):
            continue
        spec_text = f"{spec.get('type', '')} {spec.get('desc', '')}"
        for path, aliases in _ALTERNATIVE_PATH_ALIASES.items():
            if any(alias in spec_text for alias in aliases):
                branches[path] = spec
                break
    return branches if len(branches) >= 2 else {}


def _has_positive_path_signal(path: str, materials: list[dict]) -> bool:
    """材料事实出现明确路径线索才视为适用；规则描述和 gap 文案不算线索。"""
    patterns = _ALTERNATIVE_PATH_SIGNALS.get(path, ())
    for material in materials:
        text = str(material.get("text", ""))
        if path == "amount" and _has_unnegated_match(_AMOUNT_PATH_SIGNAL, text):
            return True
        if any(_has_unnegated_match(pattern, text) for pattern in patterns):
            return True
    return False


def _has_unnegated_match(pattern: re.Pattern, text: str) -> bool:
    for match in pattern.finditer(text):
        context = text[max(0, match.start() - 12) : min(len(text), match.end() + 8)]
        if not _NEGATED_PATH_SIGNAL.search(context):
            return True
    return False


def _mentions_missing_branch_evidence(statement: str, path: str, spec: dict) -> bool:
    """从 gap 原文核对它是否也在主张某个替代路径缺证。"""
    aliases = _ALTERNATIVE_PATH_ALIASES[path]
    description = str(spec.get("desc", ""))
    head = re.split(r"[（(]", description, maxsplit=1)[0]
    terms = [*aliases, str(spec.get("type", ""))]
    terms.extend(re.split(r"[、/／与和及，,\s]+", head))
    terms = [term for term in dict.fromkeys(terms) if len(term) >= 2]

    for term in terms:
        for match in re.finditer(re.escape(term), statement):
            context = statement[max(0, match.start() - 36) : min(len(statement), match.end() + 20)]
            if _GAP_WORDING.search(context):
                return True
    return False


def _is_untriggered_alternative_path_gap(
    finding: Finding, element: dict, materials: list[dict]
) -> bool:
    """过滤仅报未触发替代路径的复合 gap，保留已触发路径自身的证据缺口。"""
    if finding.type != "gap":
        return False
    branches = _alternative_path_specs(element)
    if not branches:
        return False

    active = {path for path in branches if _has_positive_path_signal(path, materials)}
    if not active:
        return False
    claimed_missing = {
        path
        for path, spec in branches.items()
        if _mentions_missing_branch_evidence(finding.statement, path, spec)
    }
    return bool(claimed_missing) and claimed_missing.isdisjoint(active)


def build_chunked(
    materials: list[dict],
    rules: dict,
    crime_id: str,
    run_id: str,
    search_log_ids: list[str],
    chunk_size: int = CHUNK_SIZE,
    fixture: dict | None = None,
    mock: bool = False,
):
    """兼容入口：真实模式委托 Functional Builder；历史 map-reduce 仅供 Mock。

    map=逐块抽取+采集事实句，reduce=跨块矛盾核对。

    fixture 约定（仅 Mock 态生效）：{"chunks": [第1块payload, 第2块payload…],
    "reduce": reduce段payload}，payload 为该次调用的目标 JSON（dict）。
    返回与 build() 同形：(findings, coverage, events, meta)。
    """
    if not mock:
        return _functional_compat(
            materials, rules, crime_id, run_id, search_log_ids, "build_chunked"
        )
    crime_rules = rules.get(crime_id, {})
    rule_brief = json.dumps(crime_rules, ensure_ascii=False)
    logs_brief = "本次运行可引用的检索日志 id：" + "、".join(search_log_ids)
    all_findings: list[Finding] = []
    map_gaps: list[Finding] = []
    coverage_observations: dict[str, list[dict]] = {}
    key_facts: list[dict] = []
    material_ids = {m.get("material_id") for m in materials if m.get("material_id")}
    chunks = [materials[i : i + chunk_size] for i in range(0, len(materials), chunk_size)]
    chunk_fixtures = (fixture or {}).get("chunks", [])

    for n, chunk in enumerate(chunks, 1):
        inventory = "\n".join(
            f"- {m['material_id']} | {m['doc_type']} | {m.get('title', '')}" for m in materials
        )
        chunk_brief = "\n".join(f"[{m['material_id']}|{m['doc_type']}]\n{m['text']}" for m in chunk)
        user = (
            f"== 当前适用罪名 ==\n{_crime_scope(crime_id)}\n\n"
            f"== 规则表 ==\n{rule_brief}\n\n"
            f"== 全卷材料清单（仅供了解结构）==\n{inventory}\n\n"
            f"== 本块材料全文（第{n}/{len(chunks)}块，仅可引用这些）==\n{chunk_brief}\n\n"
            f"== {logs_brief} ==\n\n{_JSON_INSTR}\n\n{KEYFACTS_INSTR}"
        )
        fx = {"builder": chunk_fixtures[n - 1]} if n <= len(chunk_fixtures) else None
        reply = llm.chat("builder", SYSTEM + CHUNK_SYSTEM_EXTRA, user, fixture=fx, force_mock=mock)
        try:
            data = json.loads(_extract_json(reply.content))
        except json.JSONDecodeError:
            reply = llm.chat(
                "builder", SYSTEM + CHUNK_SYSTEM_EXTRA, user, fixture=fx, force_mock=mock
            )
            data = json.loads(_extract_json(reply.content))

        for kf in data.get("key_facts", []):
            if kf.get("material_id") and kf.get("quoted_text"):
                key_facts.append(kf)
        for c in data.get("findings", []):
            finding = to_finding(c)
            if finding.type == "gap":
                map_gaps.append(finding)  # 局部报缺仅作 reduce 参考，不直接进入全卷结论。
            else:
                all_findings.append(finding)
        for cv in data.get("coverage", []):
            eid = cv.get("element_id")
            if not eid:
                continue
            coverage_observations.setdefault(eid, []).append(
                {
                    "chunk": n,
                    "verdict": cv.get("verdict"),
                    "search_log_ids": cv.get("search_log_ids", []),
                    "linked_material_ids": cv.get("linked_material_ids", []),
                    "note": cv.get("note", ""),
                }
            )

    # reduce：跨块矛盾核对（用采集到的全卷事实句做语料，引用可被 Locator 验证）
    reduce_findings: list[Finding] = []
    reduce_coverage: list[dict] = []
    if key_facts:
        facts_brief = "\n".join(f"[{k['material_id']}] {k['quoted_text']}" for k in key_facts)
        findings_brief = "\n".join(f"- [{f.type}] {f.statement}" for f in all_findings) or "（无）"
        gap_brief = "\n".join(f"- {f.rule_ref}: {f.statement}" for f in map_gaps[:60]) or "（无）"
        coverage_lines = []
        for eid, observations in coverage_observations.items():
            for cv in observations:
                block_ids = cv["linked_material_ids"]
                if not isinstance(block_ids, list):
                    block_ids = []
                linked = [mid for mid in block_ids if isinstance(mid, str) and mid in material_ids]
                note = str(cv.get("note", ""))[:80]
                coverage_lines.append(
                    f"- {eid} 块{cv['chunk']}: {cv['verdict']}；"
                    f"linked={','.join(linked) or '无'}；观察={note or '无'}"
                )
        coverage_brief = "\n".join(coverage_lines) or "（各块未给覆盖观察）"
        reduce_user = (
            f"== 当前适用罪名 ==\n{_crime_scope(crime_id)}\n"
            f"全卷覆盖标准：{_coverage_rules_brief(crime_rules)}\n\n"
            f"== 各块结论清单 ==\n{findings_brief}\n\n"
            f"== 局部缺口候选（只供全卷核对，不能直接输出）==\n{gap_brief}\n\n"
            f"== 全卷材料类型与标题 ==\n{inventory}\n\n"
            f"== 各块覆盖观察（局部 missing 仅表示本块未见）==\n{coverage_brief}\n\n"
            f"== 全卷关键事实句 ==\n{facts_brief}\n\n{logs_brief}\n\n{_JSON_INSTR}"
        )
        r_fx = {"builder": fixture["reduce"]} if fixture and "reduce" in fixture else None
        r_reply = llm.chat("builder", REDUCE_SYSTEM, reduce_user, fixture=r_fx, force_mock=mock)
        try:
            r_data = json.loads(_extract_json(r_reply.content))
        except json.JSONDecodeError:
            r_reply = llm.chat("builder", REDUCE_SYSTEM, reduce_user, fixture=r_fx, force_mock=mock)
            r_data = json.loads(_extract_json(r_reply.content))
        for c in r_data.get("findings", []):
            reduce_findings.append(to_finding(c))
        reduce_coverage = r_data.get("coverage", [])

    coverage = _merge_coverage(
        crime_rules, coverage_observations, reduce_coverage, material_ids, search_log_ids
    )
    gap_eligible_elms = {
        cv["element_id"] for cv in coverage if cv["verdict"] in {"partial", "missing"}
    }
    gap_limits = {
        e["element_id"]: max(1, len(e.get("required_evidence", [])))
        for e in crime_rules.get("elements", [])
        if e.get("element_id")
    }
    elements_by_id = {
        e["element_id"]: e for e in crime_rules.get("elements", []) if e.get("element_id")
    }
    # A reduce gap means this element already received a full-volume decision,
    # even when deterministic applicability filtering removes that candidate.
    reduce_gap_refs = {f.rule_ref for f in reduce_findings if f.type == "gap"}
    selected_reduce: list[Finding] = []
    for finding in reduce_findings:
        if finding.type != "gap":
            selected_reduce.append(finding)
            continue
        eid = finding.rule_ref.rsplit("-", 1)[-1]
        element = elements_by_id.get(eid)
        if eid not in gap_eligible_elms or element is None:
            continue
        if _is_untriggered_alternative_path_gap(finding, element, materials):
            continue
        same_elm = [
            kept
            for kept in selected_reduce
            if kept.type == "gap" and kept.rule_ref == finding.rule_ref
        ]
        if len(same_elm) >= gap_limits.get(eid, 1) or any(
            _gap_group_key(finding, element) == _gap_group_key(kept, element) for kept in same_elm
        ):
            continue
        selected_reduce.append(finding)
    reduce_findings = selected_reduce
    # 仅当全卷仍判 missing 且没有任何已链接材料时，才允许局部 gap 回退。
    # partial 表示卷内已有支持材料；局部“未见”不能越过全卷判断直接发布。
    # reduce 已审后被确定性过滤的 gap 也不得触发局部候选回退。
    fallback_gaps: list[Finding] = []
    coverage_by_id = {cv["element_id"]: cv for cv in coverage}
    for element in crime_rules.get("elements", []):
        eid = element.get("element_id")
        if not eid or eid not in gap_eligible_elms or f"R-{crime_id}-{eid}" in reduce_gap_refs:
            continue
        whole_volume = coverage_by_id[eid]
        if whole_volume["verdict"] != "missing" or whole_volume["linked_material_ids"]:
            continue
        relevant = [
            f
            for f in map_gaps
            if f.rule_ref == f"R-{crime_id}-{eid}"
            and not _is_untriggered_alternative_path_gap(f, element, materials)
        ]
        limit = max(1, len(element.get("required_evidence", [])))
        for finding in relevant:
            if len([f for f in fallback_gaps if f.rule_ref == finding.rule_ref]) >= limit:
                break
            if not any(
                _gap_group_key(finding, element) == _gap_group_key(kept, element)
                for kept in fallback_gaps
                if kept.rule_ref == finding.rule_ref
            ):
                fallback_gaps.append(finding)

    merged = _merge_findings(all_findings + reduce_findings + fallback_gaps)
    _attach_gap_logs(merged)
    meta = {
        "provider": "chunked-map-reduce",
        "model": f"{len(chunks)}map+1reduce",
        "prompt_version": PROMPT_VERSION + "+chunked",
    }
    events = [
        {
            "stage": "builder",
            "event_type": "stage_completed",
            "payload": {
                "candidates": len(merged),
                "coverage": len(coverage),
                "chunks": len(chunks),
                "key_facts": len(key_facts),
            },
            "message": f"分块抽取完成：{len(chunks)} 块 map + 1 次 reduce，"
            f"事实句 {len(key_facts)} 条，合并后 {len(merged)} 条候选结论",
        }
    ]
    return merged, coverage, events, meta


def _merge_findings(findings: list[Finding]) -> list[Finding]:
    """只合并同类型、同要件、引用重叠且表述相近的问题；保留跨度更广的版本。"""

    def norm(r: str) -> str:
        m = re.search(r"elm\w+", r or "")
        return m.group(0) if m else (r or "")

    def span(f: Finding) -> int:
        return len({c.material_id.rsplit("-", 1)[0] for c in f.citations})

    def statement_similarity(a: Finding, b: Finding) -> float:
        left = re.sub(r"[\W_]+", "", a.statement.casefold())
        right = re.sub(r"[\W_]+", "", b.statement.casefold())
        if not left or not right:
            return 0.0
        return SequenceMatcher(None, left, right).ratio()

    def shares_quote(a: Finding, b: Finding) -> bool:
        by_material: dict[str, set[str]] = {}
        for citation in a.citations:
            quote = re.sub(r"[\W_]+", "", citation.quoted_text.casefold())
            if quote:
                by_material.setdefault(citation.material_id, set()).add(quote)
        for citation in b.citations:
            quote = re.sub(r"[\W_]+", "", citation.quoted_text.casefold())
            if quote and quote in by_material.get(citation.material_id, set()):
                return True
        return False

    kept: list[Finding] = []
    for f in findings:
        dup_idx = None
        for i, k in enumerate(kept):
            if (
                k.type == f.type
                and norm(k.rule_ref) == norm(f.rule_ref)
                and {c.material_id for c in k.citations} & {c.material_id for c in f.citations}
                and (
                    statement_similarity(k, f) >= 0.78
                    or (span(k) != span(f) and shares_quote(k, f))
                )
            ):
                dup_idx = i
                break
        if dup_idx is None:
            kept.append(f)
        else:
            k = kept[dup_idx]
            if (span(f), len(f.statement)) > (span(k), len(k.statement)):
                kept[dup_idx] = f
    return kept
