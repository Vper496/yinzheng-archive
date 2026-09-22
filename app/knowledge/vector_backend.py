"""可选向量后端（P0-2 预留接口，与 Locator.vb 同一哲学）。

启用条件：环境变量 YINZHENG_VECTOR=1 且 chromadb/sentence-transformers 可导入、
BGE 模型可加载。任一不满足即返回 None，调用方回落 BM25——检索正确性不依赖本后端。

不装重依赖的原因（2026-09-23 工程决策）：chromadb+BGE 在国内网络下载模型不稳，
BM25 已提供真实可复现的检索基线；向量语义增强在演示站部署阶段（P2）再启用。
"""
from __future__ import annotations

import os


def get_vector_backend() -> object | None:
    if os.environ.get("YINZHENG_VECTOR") != "1":
        return None
    try:
        from chromadb import PersistentClient  # noqa: F401
        from sentence_transformers import SentenceTransformer  # noqa: F401
    except ImportError:
        return None
    # P2 接入点：PersistentClient + bge-small-zh-v1.5 封装为与 BM25Index 同签名的 search()
    raise NotImplementedError("向量后端为 P2 接入点：YINZHENG_VECTOR=1 且依赖就绪后实现")
