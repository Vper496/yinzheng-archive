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

    findings = []
    for c in data.get("findings", []):
        f = Finding(
            type=c["type"],
            statement=c["statement"],
            severity=c.get("severity", "medium"),
            rule_ref=c.get("rule_ref", ""),
            citations=[Citation(material_id=x["material_id"], quoted_text=x["quoted_text"])
                       for x in c.get("citations", [])],
            search_log_ids=c.get("search_log_ids", []),
            remediation=c.get("remediation", ""),
        )
        findings.append(f)

    coverage = data.get("coverage", [])
    meta = {"provider": reply.provider, "model": reply.model, "prompt_version": PROMPT_VERSION}
    events = [{"stage": "builder", "event_type": "stage_completed",
               "payload": {"candidates": len(findings), "coverage": len(coverage)},
               "message": f"抽取完成：{len(findings)} 条候选结论，{len(coverage)} 项要件覆盖判定"}]
    return findings, coverage, events, meta
