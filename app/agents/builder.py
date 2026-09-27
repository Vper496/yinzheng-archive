"""印证 · Builder（链条构建者）— 刘政地盘。

输入：段落级 Material 列表 + 规则表（crime224/266/176 YAML）
输出：Finding 列表（claim 态引用/含 gap 类 search_log_ids）+ CoverageJudgment 列表

三条路径（2026-09-24 统一版）：
- build()          整包抽取（Mock 复放 / 中小卷宗真实模式）
- build_stream()   真流式（D22：候选即出即审，≤15 材料的真实模式）
- build_chunked()  分块 map-reduce（B 席夜间队列：>15 材料的大卷宗，3.2× 提速）

v0.6 SYSTEM：报缺逐类化 + 勾稽做减法 + procedure_checks 逐条过（B 案 3/5→4/5 实证）。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from ..schemas import Citation, Finding, dimension_of
from . import llm

PROMPT_VERSION = "builder-v0.7"  # v0.6.1 + 三性标注 + 结构化 procedure_checks 法律后果引用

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
    "7) rule_ref 格式铁律：必须严格形如 R-crime224-elm1（规则表 crime_id 的英文字面值"
    "+ elm 编号），绝对不得写中文罪名（如 R-合同诈骗-elm1）或英文翻译"
    "（如 R-contractfraud-elm1）——rule_ref 与规则表 crime_id 字面不匹配的结论"
    "将被系统直接拦截，等于白写；"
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
        f"== 规则表 ==\n{rule_brief}\n\n{_judicial_brief(crime_id)}\n\n"
        f"== 卷宗材料清单（缺什么在此对照）==\n{inventory}\n\n"
        f"== 卷宗材料全文 ==\n{materials_brief}\n\n"
        f"== {logs_brief} ==\n\n{_JSON_INSTR}"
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
    """整包抽取。返回 (findings, coverage, events, meta)。

    search_log_ids：检索基础设施为本次运行落盘的日志 id（模型只能引用，不能自造）。
    mock=True 强制 Mock（API 演示模式——Key 就绪也不花钱不联网）。
    """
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
    """流式构建（D22 真流式，真实模式专用）：

    yield ("candidate", 候选raw_dict, 序号n) —— 模型每吐完一条结论对象即产出，
        供编排层即到即审（定位+审计事件随生成实时外发）；
    yield ("reset", None, 0) —— 网络重试，消费方应清空对应状态；
    return (findings, coverage, events, meta) —— 权威全量结果（与 build 同构）。
    """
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
    "（均为卷宗原文）与各块已产出的结论清单。你的唯一任务：找出**跨材料的矛盾**——"
    "陈述与流水的时间/金额不一致、供述与审计覆盖不一致、文书之间的口径冲突。"
    "硬性要求：1) 只允许引用 key_facts 中给出的原句（quoted_text 逐字）；"
    "2) 单材料内部的程序瑕疵不要重复产出（各块已查过）；"
    "3) 没有跨块矛盾就输出空 findings；4) 只输出 JSON。"
)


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
    """分块 map-reduce 抽取：map=逐块抽取+采集事实句，reduce=跨块矛盾核对。

    fixture 约定（仅 Mock 态生效）：{"chunks": [第1块payload, 第2块payload…],
    "reduce": reduce段payload}，payload 为该次调用的目标 JSON（dict）。
    返回与 build() 同形：(findings, coverage, events, meta)。
    """
    crime_rules = rules.get(crime_id, {})
    rule_brief = json.dumps(crime_rules, ensure_ascii=False)
    logs_brief = "本次运行可引用的检索日志 id：" + "、".join(search_log_ids)
    all_findings: list[Finding] = []
    coverage_by_elm: dict[str, dict] = {}
    key_facts: list[dict] = []
    chunks = [materials[i : i + chunk_size] for i in range(0, len(materials), chunk_size)]
    chunk_fixtures = (fixture or {}).get("chunks", [])

    for n, chunk in enumerate(chunks, 1):
        inventory = "\n".join(
            f"- {m['material_id']} | {m['doc_type']} | {m.get('title', '')}" for m in materials
        )
        chunk_brief = "\n".join(f"[{m['material_id']}|{m['doc_type']}]\n{m['text']}" for m in chunk)
        user = (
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
            all_findings.append(to_finding(c))
        for cv in data.get("coverage", []):
            eid = cv.get("element_id")
            if not eid:
                continue
            rank = {"covered": 0, "partial": 1, "missing": 2}
            prev = coverage_by_elm.get(eid)
            if prev is None or rank.get(cv.get("verdict"), 0) > rank.get(prev.get("verdict"), 0):
                coverage_by_elm[eid] = cv

    # reduce：跨块矛盾核对（用采集到的全卷事实句做语料，引用可被 Locator 验证）
    reduce_findings: list[Finding] = []
    if key_facts:
        facts_brief = "\n".join(f"[{k['material_id']}] {k['quoted_text']}" for k in key_facts)
        findings_brief = "\n".join(f"- [{f.type}] {f.statement}" for f in all_findings) or "（无）"
        reduce_user = (
            f"== 各块结论清单 ==\n{findings_brief}\n\n"
            f"== 全卷关键事实句 ==\n{facts_brief}\n\n{_JSON_INSTR}"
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

    merged = _merge_findings(all_findings + reduce_findings)
    coverage = list(coverage_by_elm.values())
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
    """跨块去重：同 (type, rule_ref) 且引用材料重叠 ≥1 → 视为同一问题族，保留：
    ① 引用跨文档数更多者（跨材料矛盾 > 单材料观察）；② 同跨度和长 statement。"""

    def norm(r: str) -> str:
        m = re.search(r"elm\w+", r or "")
        return m.group(0) if m else (r or "")

    def span(f: Finding) -> int:
        return len({c.material_id.rsplit("-", 1)[0] for c in f.citations})

    kept: list[Finding] = []
    for f in findings:
        dup_idx = None
        for i, k in enumerate(kept):
            if (
                k.type == f.type
                and norm(k.rule_ref) == norm(f.rule_ref)
                and {c.material_id for c in k.citations} & {c.material_id for c in f.citations}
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
