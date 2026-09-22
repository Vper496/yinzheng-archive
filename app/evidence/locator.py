"""印证 · 双路溯源定位器 + 检索日志 — 壁垒组件之一（刘政地盘：app/evidence）。

Q4 复审修正核心：SearchLog 由本检索基础设施落盘生成，模型只能引用 log_id——
searched 痕迹不再由模型自报（防伪造，D8）。

两路策略：
  exact：归一化字符相似度精确匹配（score≥0.92 采纳），产出字符级 span 偏移
  fuzzy/vector：语义兜底（BGE 接入后启用；未启用时自动禁用）
定位失败返回 None → Auditor 据此拦截整条 Finding。
"""
from __future__ import annotations

from datetime import datetime
from difflib import SequenceMatcher
from typing import Optional

from ..schemas import Citation, SearchLog

_PUNCT = str.maketrans("", "", "，。、；：？！“”‘’（）《》 \n\t\r,.;:?!()[]'")


def _norm(text: str) -> str:
    return text.translate(_PUNCT).lower()


class Locator:
    def __init__(self, materials: list[dict], run_id: str, vector_backend=None):
        """materials：契约 §1 的 Material 字典列表（段落级）。"""
        self.materials = {m["material_id"]: m for m in materials}
        self.run_id = run_id
        self.vb = vector_backend
        self.search_logs: list[SearchLog] = []   # 检索日志落盘（进 AuditRecord）
        self._n = 0
        self._index: list[tuple[str, int, str, str]] = [
            (m["material_id"], m["seq"], _norm(m["text"]), m["text"]) for m in materials
        ]

    # ---- 检索日志（基础设施生成，模型只引用 id）--------------------------
    def _log_search(self, query: str, hits: list[dict]) -> str:
        self._n += 1
        log = SearchLog(log_id=f"L-{self.run_id}-{self._n}", run_id=self.run_id,
                        query=query, hits=hits, ts=datetime.now())
        self.search_logs.append(log)
        return log.log_id

    # ---- 主入口 --------------------------------------------------------
    def locate(self, quoted_text: str, prefer_material: Optional[str] = None,
               run_id: str = "") -> Optional[Citation]:
        """对 Builder 主张的片段做独立定位；成功 → verified Citation（含 span 偏移）。"""
        target = _norm(quoted_text)
        if not target:
            return None

        hits: list[dict] = []
        best: Optional[Citation] = None
        best_score = 0.0

        for mid, seq, norm_para, raw_para in self._index:
            if prefer_material and mid != prefer_material:
                continue
            pos = norm_para.find(target)
            if pos >= 0:
                score = 1.0
            else:
                w = max(len(target), 12)
                step = max(w // 4, 1)
                score = 0.0
                for i in range(0, max(len(norm_para) - 1, 1), step):
                    s = SequenceMatcher(None, target, norm_para[i:i + w]).ratio()
                    if s > score:
                        score = s
            hits.append({"material_id": mid, "score": round(score, 4)})
            if score > best_score:
                best_score = score
                if score >= 0.92:
                    # 字符级 span：归一化坐标近似映射回原文（子串命中时精确）
                    start = raw_para.translate(_PUNCT).lower().find(target) if pos >= 0 else -1
                    span = [start, start + len(target)] if start >= 0 else [-1, -1]
                    best = Citation(state="verified", material_id=mid,
                                    quoted_text=raw_para,
                                    locator={"path": "exact", "page": 0,
                                             "span": span, "score": round(score, 4),
                                             "seq": seq})

        log_id = self._log_search(quoted_text, sorted(hits, key=lambda h: -h["score"])[:5])

        if best:
            return best

        # 路2：向量兜底（BGE 接入后启用）
        if self.vb is not None:
            hit = self.vb.search(quoted_text, k=1,
                                 material_filter=prefer_material,
                                 min_score=0.60)
            if hit:
                mid, score = hit[0], hit[1]
                raw = self.materials[mid]["text"]
                log2 = self._log_search(f"[vector] {quoted_text}",
                                        [{"material_id": mid, "score": round(score, 4)}])
                return Citation(state="verified", material_id=mid, quoted_text=raw,
                                locator={"path": "fuzzy", "page": 0, "span": [-1, -1],
                                         "score": round(score, 4),
                                         "log_id": log2.log_id})
        return None

    @property
    def last_log_ids(self) -> list[str]:
        """本定位器产生的全部日志 id（供 CoverageJudgment.search_log_ids 引用）。"""
        return [l.log_id for l in self.search_logs]
