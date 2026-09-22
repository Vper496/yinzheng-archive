"""app/knowledge · 法规 RAG（P0-2）。

- bm25.BM25Index：法条与卷宗材料共用的真实检索（jieba + rank_bm25）
- law_store.LawIndex：CC0 语料装载 + 法条检索 + 人读引用
- vector_backend：可选 chromadb+BGE（YINZHENG_VECTOR=1），默认 BM25 为最终结果
- SearchLog 落盘由调用方（orchestrator/Locator）统一执行——检索基础设施记账（D8）
"""
from .bm25 import BM25Index, tokenize
from .law_store import LawIndex, default_law_paths, load_law_articles

__all__ = ["BM25Index", "tokenize", "LawIndex", "default_law_paths", "load_law_articles"]
