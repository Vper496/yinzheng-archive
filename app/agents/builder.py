"""印证 · Builder（链条构建者）— 刘政地盘。

输入：段落级 Material 列表 + 规则表（crime224/266/176 YAML）
输出：Finding 列表（claim 态引用/含 gap 类 search_log_ids）+ CoverageJudgment 列表
真实模式：分块抽取 → 合并去重（200页卷宗超上下文的标准解法，设计书 §1.7⑥）；
Mock 模式：返回样例数据（联调用，样例含一条"无据结论"供 Auditor 拦截测试）。
"""
from __future__ import annotations

import json
import re

from ..schemas import Citation, Finding
from . import llm

PROMPT_VERSION = "builder-v0.5"

SYSTEM = (
    "你是刑事案审辅助系统的链条构建者。依据给定的证据标准规则表，从卷宗材料中"
    "抽取证据要素、判定各构成要件的证据覆盖，并产出疑似问题结论。"
    "硬性要求：1) conflict/procedure 类结论必须引用卷宗原文片段（逐字，quoted_text）；"
    "2) gap 类结论 statement 必须以「在已检索范围内未发现」开头，并引用检索日志 id；"
    "3) 每个构成要件都必须给出覆盖判定，search_log_ids 引用系统提供的检索日志 id；"
    "4) 只输出 JSON。"
    # v0.5 三指令（刘政线实测：案例A检出率 60%→100%，陷阱误报清零）
    "5) 缺口主动报缺：对照规则表各要件的 required_evidence（应然证据清单）逐项核对卷宗，"
    "应当存在而未出现的证据类型，产出 gap 类结论（不得因『没看到』而沉默）；"
    "6) 金额四口径勾稽：对涉案金额，将合同约定、供述与被害人陈述、审计认定、银行流水"
    "四个口径逐项核对，同一笔款项口径不一致的产出 conflict 类结论；"
    "7) 金额容差豁免：差额≤1% 且审计报告已说明来源口径的金额差异，不作为冲突产出。"
)

_JSON_INSTR = (
    '输出JSON：{"findings":[{"type":"gap|conflict|procedure","statement":"…",'
    '"severity":"high|medium|low","citations":[{"material_id":"…","quoted_text":"原文片段"}],'
    '"rule_ref":"R-crime224-elm3（规则编号字面用 crime_id 英文标识，不得写中文罪名）",'
    '"search_log_ids":["L-…"],"remediation":"…"}],'
    '"coverage":[{"element_id":"elm…","verdict":"covered|partial|missing",'
    '"search_log_ids":["L-…"],"linked_material_ids":[],"note":"…"}]}'
)


_FENCE_RE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")


def _loads_model_json(reply: str) -> dict:
    """真实模型输出的两种脏法都兜住（P1-⑤）：
    ①裹 ```json 围栏——剥壳；②合法 JSON 后附言（"以上是分析结果…"）——取第一个完整对象。"""
    text = _FENCE_RE.sub("", reply.strip()).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        obj, _end = json.JSONDecoder().raw_decode(text.lstrip())
        return obj


def to_finding(c: dict) -> Finding:
    """模型候选 dict → Finding（build/build_stream 共用映射）。"""
    return Finding(
        type=c["type"],
        statement=c["statement"],
        severity=c.get("severity", "medium"),
        rule_ref=c.get("rule_ref", ""),
        citations=[Citation(material_id=x["material_id"], quoted_text=x["quoted_text"])
                   for x in c.get("citations", [])],
        search_log_ids=c.get("search_log_ids", []),
        remediation=c.get("remediation", ""),
    )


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
        self.state = "seek"        # seek（找 "findings":[ ）→ array → done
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
                    self.pos = max(i, n - 12)   # 余量防关键词跨块
                    i = n                        # 本块无可推进，退出等下一块（防死循环）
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
                            out.append(self.buf[self.obj_start:i + 1])
                            self.obj_start = -1
                    elif ch == "]" and self.depth == 0:
                        self.state = "done"
                i += 1
            else:
                break
        self.pos = i if self.state != "seek" else self.pos
        # 对象间已消费前缀可安全丢弃（防长卷宗 buf 无限膨胀）
        if self.state == "array" and self.obj_start < 0 and self.pos > 8192:
            self.buf = self.buf[self.pos:]
            self.pos = 0
        return out


def build(materials: list[dict], rules: dict, crime_id: str, run_id: str,
          search_log_ids: list[str], fixture: dict | None = None, mock: bool = False):
    """返回 (findings, coverage, events, meta)。

    search_log_ids：检索基础设施为本次运行落盘的日志 id（模型只能引用，不能自造）。
    mock=True 强制 Mock（API 演示模式——Key 就绪也不花钱不联网）。
    """
    crime_rules = rules.get(crime_id, {})
    rule_brief = json.dumps(crime_rules, ensure_ascii=False)
    materials_brief = "\n".join(
        f"[{m['material_id']}|{m['doc_type']}]\n{m['text']}" for m in materials
    )
    logs_brief = "本次运行可引用的检索日志 id：" + "、".join(search_log_ids)
    user = (f"== 规则表 ==\n{rule_brief}\n\n== 卷宗材料 ==\n{materials_brief}\n\n"
            f"== {logs_brief} ==\n\n{_JSON_INSTR}")

    reply = llm.chat("builder", SYSTEM, user, fixture=fixture, force_mock=mock)
    data = _loads_model_json(reply.content)

    findings = [to_finding(c) for c in data.get("findings", [])]

    coverage = data.get("coverage", [])
    meta = {"provider": reply.provider, "model": reply.model, "prompt_version": PROMPT_VERSION}
    events = [{"stage": "builder", "event_type": "stage_completed",
               "payload": {"candidates": len(findings), "coverage": len(coverage)},
               "message": f"抽取完成：{len(findings)} 条候选结论，{len(coverage)} 项要件覆盖判定"}]
    return findings, coverage, events, meta


def build_stream(materials: list[dict], rules: dict, crime_id: str, run_id: str,
                 search_log_ids: list[str], fixture: dict | None = None, mock: bool = False):
    """流式构建（D22 真流式，真实模式专用）：

    yield ("candidate", 候选raw_dict, 序号n) —— 模型每吐完一条结论对象即产出，
        供编排层即到即审（定位+审计事件随生成实时外发）；
    yield ("reset", None, 0) —— 网络重试，消费方应清空对应状态；
    return (findings, coverage, events, meta) —— 权威全量结果（与 build 同构）。
    """
    crime_rules = rules.get(crime_id, {})
    rule_brief = json.dumps(crime_rules, ensure_ascii=False)
    materials_brief = "\n".join(
        f"[{m['material_id']}|{m['doc_type']}]\n{m['text']}" for m in materials
    )
    logs_brief = "本次运行可引用的检索日志 id：" + "、".join(search_log_ids)
    user = (f"== 规则表 ==\n{rule_brief}\n\n== 卷宗材料 ==\n{materials_brief}\n\n"
            f"== {logs_brief} ==\n\n{_JSON_INSTR}")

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

    data = _loads_model_json(reply.content)
    findings = [to_finding(c) for c in data.get("findings", [])]
    coverage = data.get("coverage", [])
    meta = {"provider": reply.provider, "model": reply.model, "prompt_version": PROMPT_VERSION}
    events = [{"stage": "builder", "event_type": "stage_completed",
               "payload": {"candidates": len(findings), "coverage": len(coverage)},
               "message": f"抽取完成：{len(findings)} 条候选结论，{len(coverage)} 项要件覆盖判定"}]
    return findings, coverage, events, meta
