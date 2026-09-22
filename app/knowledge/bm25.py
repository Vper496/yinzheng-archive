"""BM25 真实检索索引（P0-2）——法条与卷宗材料共用。

背景：骨架版"检索"把全部材料按 0.0 分记入日志（假检索，毕鑫审查 P1-②）——
本模块提供真实 BM25（jieba 分词 + rank_bm25）：任何进入 SearchLog 的分数
都来自真实词频统计，零命中即零命中，不注水。

向量后端（chromadb + bge-small-zh-v1.5）为可选增强：环境变量 YINZHENG_VECTOR=1
且依赖可用时启用（见 vector_backend.py），否则本索引即最终检索结果——
检索语义的正确性不依赖向量模型（与 Jev 门同一降级哲学）。
"""
from __future__ import annotations

import jieba
from rank_bm25 import BM25Okapi


def tokenize(text: str) -> list[str]:
    """检索分词：小写化 + jieba 切词 + 去空白单字。"""
    return [t for t in jieba.lcut(text.lower()) if t.strip()]


class BM25Index:
    """(doc_id, text) 列表建索引；search 返回真实 BM25 分数的 top-k（只留 >0 命中）。"""

    def __init__(self, docs: list[tuple[str, str]]):
        self.ids: list[str] = []
        corpus: list[list[str]] = []
        for doc_id, text in docs:
            self.ids.append(doc_id)
            corpus.append(tokenize(text))
        self._bm25 = BM25Okapi(corpus) if corpus else None

    def search(self, query: str, k: int = 5) -> list[tuple[str, float]]:
        """零命中返回空列表——这是真实检索结果，不是错误，调用方如实入日志。"""
        if self._bm25 is None or not query.strip():
            return []
        scores = self._bm25.get_scores(tokenize(query))
        ranked = sorted(zip(self.ids, scores, strict=True), key=lambda x: -x[1])[:k]
        return [(doc_id, round(float(score), 4)) for doc_id, score in ranked if score > 0]
