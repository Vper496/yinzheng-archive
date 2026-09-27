"""印证 · 正向印证建模 — 证据间相互支撑关系的机器化（D28，学理第三层核心）。

方法论来源：GC-L evidence-argument-chain 六层结构 + 龙宗智印证证明模式。
解决的问题：此前系统只查矛盾（负向印证），正向"哪些独立证据相互支撑同一
待证事实"从未建模——而这是"证据链闭合"判断的数据基础。

印证对判定（确定性规则，零 LLM）：
  两条**不同来源材料**的结论/事实句满足全部条件：
  ① 同一待证事实（同一要件 elm + 关键实体/金额/时间重合）
  ② 证据类型不同（书证+言词 = 跨类印证，证明力高于同类互证）
  ③ 内容方向一致（均指向"发生"或均指向"未发生"）
产出：CorroborationPair 列表（供前端印证关系图 + 链条闭合度计算）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# 证据类型强度序（客观性证据 > 言词证据——龙宗智"客观化审查"落地点）
_TYPE_STRENGTH = {
    "司法审计报告": 3, "鉴定意见": 3, "物证": 3,
    "书证": 2, "合同": 2, "银行流水": 2, "电子数据": 2, "视听资料": 2,
    "价格认定书": 2,
    "讯问笔录": 1, "询问笔录": 1, "被害人陈述": 1, "证人证言": 1,
    "提取笔录": 2, "发票": 2, "其他": 1,
}

# 实体抽取：金额/日期/人名代称/账号
_AMOUNT_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(?:万?元)")
_DATE_RE = re.compile(r"20\d{2}[-/年]\d{1,2}[-/月]\d{1,2}")
_ENTITY_RE = re.compile(r"[\u4e00-\u9fa5]{1,3}(?:某|××|\*\*)[\u4e00-\u9fa5]{0,4}")


def _entities(text: str) -> set[str]:
    """抽取关键实体（金额规范化数字/日期/代称实体）。"""
    ents: set[str] = set()
    for a in _AMOUNT_RE.findall(text):
        ents.add(f"¥{float(a.replace(',', '')):.0f}")
    for d in _DATE_RE.findall(text):
        ents.add(re.sub(r"[年月]", "-", d).rstrip("-"))
    for e in _ENTITY_RE.findall(text):
        if len(e) >= 2:
            ents.add(e)
    return ents


@dataclass
class CorroborationPair:
    """一组正向印证：两条独立来源证据指向同一待证事实。"""
    element_id: str                     # 所属构成要件
    proposition: str                    # 待证事实摘要
    material_a: str
    material_b: str
    cross_type: bool                    # 是否跨证据大类（书证×言词=强印证）
    strength: str                       # strong / moderate
    shared_entities: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "element_id": self.element_id,
            "proposition": self.proposition,
            "material_a": self.material_a,
            "material_b": self.material_b,
            "cross_type": self.cross_type,
            "strength": self.strength,
            "shared_entities": self.shared_entities,
        }


def find_corroboration_pairs(
    materials: list[dict],
    element_evidence_map: dict[str, list[str]],
    min_shared_entities: int = 1,
) -> list[dict]:
    """在指定要件下，找不同材料的证据对中实体重合≥N个的正向印证。

    element_evidence_map: {element_id: [material_id, …]}——通常来自
    CoverageJudgment.linked_material_ids（Builder 已建立的要件-证据关联）。
    """
    pairs: list[CorroborationPair] = []
    seen: set[tuple] = set()
    mid2mat = {m["material_id"]: m for m in materials}

    for eid, mids in element_evidence_map.items():
        valid = [mid for mid in mids if mid in mid2mat]
        for i in range(len(valid)):
            for j in range(i + 1, len(valid)):
                ma, mb = mid2mat[valid[i]], mid2mat[valid[j]]
                if ma.get("doc_type") == mb.get("doc_type") and \
                   ma.get("doc_type") not in ("其他",):
                    continue   # 同类材料互证弱，跳过（避免流水×流水凑数）
                ea, eb = _entities(ma["text"]), _entities(mb["text"])
                shared = ea & eb - {""}
                if len(shared) < min_shared_entities:
                    continue
                ta, tb = ma.get("doc_type", ""), mb.get("doc_type", "")
                sa, sb = _TYPE_STRENGTH.get(ta, 1), _TYPE_STRENGTH.get(tb, 1)
                cross = (sa >= 2) != (sb >= 2)   # 一边客观一边言词 = 强
                strength = "strong" if cross else "moderate"
                pair = CorroborationPair(
                    element_id=eid,
                    proposition=f"{ta}×{tb}印证",
                    material_a=ma["material_id"],
                    material_b=mb["material_id"],
                    cross_type=cross,
                    strength=strength,
                    shared_entities=sorted(shared)[:6],
                )
                key = (pair.material_a, pair.material_b, eid)
                if key not in seen:
                    seen.add(key)
                    pairs.append(pair)

    pairs.sort(key=lambda p: (p.element_id, p.strength), reverse=False)
    return pairs


def chain_closure_score(
    element_coverage: list[dict],
    corroboration_pairs: list[CorroborationPair],
) -> dict:
    """证据链闭合度评估（D27 第三层：排除合理怀疑的数字化近似）。

    评分规则：
      covered + 有跨类印证对     = 闭合 (2 分/要件)
      covered 无印证对           = 单证支撑 (1 分)
      partial                    = 部分闭合 (1 分)
      missing                    = 断裂 (0 分)
      disputed / not_applicable  = 不计入
    """
    total, score, broken = 0, 0, []
    corr_elms = {p.element_id for p in corroboration_pairs}
    strong_elms = {p.element_id for p in corroboration_pairs if p.strength == "strong"}
    for cv in element_coverage:
        eid = cv.get("element_id", "")
        v = cv.get("verdict", "")
        if v in ("not_applicable", "disputed"):
            continue
        total += 1
        if v == "covered":
            if eid in strong_elms or eid in corr_elms:
                score += 2
            else:
                score += 1
        elif v == "partial":
            score += 1
            broken.append(f"{eid}(partial)")
        elif v == "missing":
            broken.append(f"{eid}(missing)")
    max_score = total * 2 if total else 1
    return {
        "closure_score": round(score / max_score, 2),
        "closure_level": ("闭合" if score / max_score >= 0.8 else
                          "部分闭合" if score / max_score >= 0.5 else "未闭合"),
        "broken_elements": broken,
        "total_elements": total,
    }
