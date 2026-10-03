"""Local BM25 candidate retrieval for legal snapshots and material text.

Scores describe keyword ranking only. They do not establish legal authority,
rule applicability, or that an unreturned fact is absent from the dossier.
Vector search is explicitly unavailable (see ``vector_backend.py``).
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
