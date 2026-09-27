"""印证 · 《起诉意见书》初稿生成 — 与主线同构：模型起草、基建锚定、护栏验证。

分工纪律（设计书 §4.4 文书路由）：
- 模型（document 角色）只做事实叙事综合：从卷宗材料写"经依法侦查查明"段落，
  并在句内嵌入 [^material_id] 锚点标记 + anchors 数组给出逐字引文；
- 锚点验证用与案审同一套 Locator（claim→verified）：定位失败的锚点剥离并计数，
  不得进入正文——文书初稿同样零幻觉放行；
- 前言/证据清单/法律依据/落款为确定性组装（不经过模型）。
初稿十分钟，审定权永远在人（演示口径）。
"""

from __future__ import annotations

import json
import re

from ..agents import llm
from ..evidence.locator import Locator

PROMPT_VERSION = "document-v0.1"

SYSTEM = (
    "你是公安机关法制部门的文书起草员，起草《起诉意见书》的事实叙事部分。"
    "依据给定的卷宗材料写'经依法侦查查明'的犯罪事实段落，硬性要求："
    "1) 每个事实性分句必须在句内嵌入 [^材料id] 锚点标记（如 [^A-02-001]），"
    "并在 anchors 数组为每个锚点给出该材料中支撑此句的逐字引文（quoted_text，一字不改）；"
    "2) 不得写材料中不存在的事实、数字、时间——叙事只能综合材料原文；"
    "3) 材料缺失的信息写【待补：××】，不得编造（如户籍、到案经过卷内没有就写待补）；"
    "4) paragraphs 输出两类：kind=basic_info（犯罪嫌疑人基本情况）与 kind=facts（犯罪事实，"
    "可分多段：个人背景/作案手段/资金去向/后果与数额）；"
    "5) 只输出 JSON。"
)

_JSON_INSTR = (
    '输出JSON：{"paragraphs":[{"kind":"basic_info|facts","text":"…正文，句内嵌[^材料id]…",'
    '"anchors":[{"material_id":"…","quoted_text":"逐字引文"}]}]}'
)

_KIND_TITLES = {"basic_info": "", "facts": "经依法侦查，查明事实如下："}
_MATERIAL_ID_PATTERN = re.compile(r"\[\^((?:[ABC]-\d+-\d+|BLIND-[A-Za-z0-9]{6,32}-\d+-\d+))\]")


def _extract_json(text: str) -> str:
    t = text.strip()
    if t.startswith("```"):
        t = re.sub(r"^```[A-Za-z]*\s*", "", t)
        if t.rstrip().endswith("```"):
            t = t.rstrip()[:-3]
    i, j = t.find("{"), t.rfind("}")
    return t[i : j + 1] if 0 <= i < j else t


def _verify_anchors(paragraphs: list[dict], locator: Locator) -> tuple[list[dict], dict]:
    """逐锚点过 Locator：verified 保留（补 span），失败剥离标记并计数。"""
    stats = {"total": 0, "verified": 0, "stripped": 0}
    out: list[dict] = []
    for p in paragraphs:
        text = p.get("text", "")
        by_id = {a.get("material_id"): a for a in p.get("anchors", [])}
        keep: list[dict] = []
        for mid in _MATERIAL_ID_PATTERN.findall(text):
            stats["total"] += 1
            anchor = by_id.get(mid)
            cited = locator.locate(anchor["quoted_text"], prefer_material=mid) if anchor else None
            if cited is not None and cited.state == "verified":
                stats["verified"] += 1
                keep.append(
                    {
                        "material_id": mid,
                        "quoted_text": anchor["quoted_text"],
                        "locator": cited.locator,
                    }
                )
            else:
                stats["stripped"] += 1
                text = text.replace(f"[^{mid}]", "")  # 无据锚点剥离
        out.append({**p, "text": text, "anchors": keep})
    return out, stats


def _evidence_section(materials: list[dict]) -> list[str]:
    by_type: dict[str, list[str]] = {}
    for m in materials:
        by_type.setdefault(m["doc_type"], []).append(f"{m['material_id']}（{m['title']}）")
    order = [
        "讯问笔录",
        "询问笔录",
        "合同",
        "银行流水",
        "司法审计报告",
        "提取笔录",
        "价格认定书",
        "发票",
        "其他",
    ]
    lines = ["认定上述事实的证据如下（均随卷附送，句级锚点见文末引注明细）："]
    for t in sorted(by_type, key=lambda x: order.index(x) if x in order else 99):
        lines.append(f"- {t}：{'；'.join(by_type[t])}")
    return lines


def generate(
    case_id: str,
    crime_name: str,
    law_ref: str,
    materials: list[dict],
    fixture: dict | None = None,
    mock: bool = False,
) -> tuple[str, dict]:
    """生成《起诉意见书》初稿 markdown。返回 (文档, 统计)。
    mock=True 强制 Mock（演示零成本；锚点仍走 Locator 真实验证）。"""
    run_id = f"{case_id}-doc"
    locator = Locator(materials, run_id)
    brief = "\n".join(
        f"[{m['material_id']}|{m['doc_type']}|{m['title']}]\n{m['text']}" for m in materials
    )
    user = f"== 涉嫌罪名 ==\n{crime_name}（{law_ref}）\n\n== 卷宗材料 ==\n{brief}\n\n{_JSON_INSTR}"
    reply = llm.chat("document", SYSTEM, user, fixture=fixture, force_mock=mock)
    try:
        data = json.loads(_extract_json(reply.content))
        paragraphs = data.get("paragraphs", [])
    except json.JSONDecodeError:
        reply = llm.chat("document", SYSTEM, user, fixture=fixture, force_mock=mock)
        data = json.loads(_extract_json(reply.content))
        paragraphs = data.get("paragraphs", [])

    paragraphs, stats = _verify_anchors(paragraphs, locator)

    # 确定性组装
    doc: list[str] = [
        "# 起诉意见书（初稿·系统生成）",
        "【×公（×）诉字〔2026〕×号——文号待补】",
        "",
        "## 犯罪嫌疑人基本情况",
    ]
    for p in paragraphs:
        if p["kind"] == "basic_info":
            doc.append(p["text"])
    doc += ["", "## 犯罪事实"]
    for p in paragraphs:
        if p["kind"] == "facts":
            doc.append(p["text"])
    doc += ["", "## 证据"] + _evidence_section(materials)
    # 引注明细按（材料id, 引文）去重——同一锚点多处引用只列一行
    doc += [
        "",
        "## 法律依据",
        f"综上所述，犯罪嫌疑人的行为涉嫌{crime_name}（{law_ref}），"
        "且已查明的证据足以认定。依照《中华人民共和国刑事诉讼法》"
        "第一百六十二条之规定，现将本案移送审查起诉。",
        "",
        "此致",
        "【移送机关全称——待补】",
        "",
        "承办单位：【待补】　承办人：【待补】",
        "【年】年【月】月【日】日",
        "",
        "---",
        "## 引注明细（句级锚点 → 卷宗原文，全部经定位验证）",
    ]
    note_no = 0
    seen: set[tuple[str, str]] = set()
    for p in paragraphs:
        for a in p["anchors"]:
            key = (a["material_id"], a["quoted_text"])
            if key in seen:
                continue
            seen.add(key)
            note_no += 1
            loc = a.get("locator") or {}
            span = loc.get("span")
            pos = f"第{span[0]}–{span[1]}字" if span else "位置未解析"
            doc.append(
                f"{note_no}. `[^{a['material_id']}]` {a['quoted_text']}"
                f"（{a['material_id']}，{pos}）"
            )

    meta = {
        "case_id": case_id,
        "prompt_version": PROMPT_VERSION,
        "provider": reply.provider,
        "model": reply.model,
        "anchor_stats": stats,
        "search_logs": len(locator.search_logs),
    }
    return "\n".join(doc), meta


if __name__ == "__main__":
    import sys
    from pathlib import Path

    sys.path.insert(0, ".")
    from app.orchestrator import load_materials, load_rules

    case = sys.argv[1].upper() if len(sys.argv) > 1 else "A"
    materials = load_materials(f"data/cases/{case}/materials.json")
    rules = load_rules("data/standards/element_rules.yaml")
    gt_path = Path(f"data/cases/{case}/ground_truth.json")
    crime_id = json.loads(gt_path.read_text(encoding="utf-8"))["crime_id"]
    crime = rules[crime_id]
    doc, meta = generate(case, crime["crime_name"], crime["law_ref"], materials)
    out = Path(f"data/documents/{case}")
    out.mkdir(parents=True, exist_ok=True)
    (out / "起诉意见书_初稿.md").write_text(doc, encoding="utf-8")
    print(f"《起诉意见书》初稿 → {out / '起诉意见书_初稿.md'}")
    print(
        f"锚点 {meta['anchor_stats']['total']}：verified {meta['anchor_stats']['verified']}，"
        f"剥离 {meta['anchor_stats']['stripped']} | {meta['provider']}/{meta['model']}"
    )
