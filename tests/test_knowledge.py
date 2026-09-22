"""P0-2 法规 RAG 链路测试（真实语料、真实 BM25 分数、零命中语义）。

语料：data/laws/bootstrap/（CC0 语料 ce5e48b 的刑法+刑诉法，见其 MANIFEST.md——
刑法为修正案十二前版本，224/266/176 三条已逐字核对无影响）。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.knowledge import BM25Index, LawIndex, default_law_paths, load_law_articles

BOOTSTRAP = Path(__file__).resolve().parents[1] / "data" / "laws" / "bootstrap"


@pytest.fixture(scope="module")
def law_index() -> LawIndex:
    paths = sorted(BOOTSTRAP.glob("*.json"))
    assert paths, "bootstrap 语料缺失（data/laws/bootstrap/）"
    return LawIndex(load_law_articles(*paths))


def test_corpus_loaded_with_expected_articles(law_index: LawIndex):
    assert "criminal-law-0224" in law_index.articles
    assert "criminal-procedure-law-0162" in law_index.articles
    assert len(law_index.articles) == 452 + 308


def test_search_finds_article_224_for_contract_fraud(law_index: LawIndex):
    hits = law_index.search("以非法占有为目的 在签订履行合同过程中 骗取对方当事人财物 保证金", k=5)
    assert hits, "真实 BM25 必须有命中"
    top_ids = [a["stable_id"] for a, _ in hits[:3]]
    assert "criminal-law-0224" in top_ids, f"224 条应进前三，实际：{top_ids}"
    assert all(score > 0 for _, score in hits), "真实检索分数必须 > 0"


def test_search_finds_cpl_162_for_termination_opinion(law_index: LawIndex):
    """蒋宇翔侧冒烟口径：侦查终结+起诉意见书 → 刑诉法第 162 条。"""
    hits = law_index.search("公安机关侦查终结 移送人民检察院审查决定 起诉意见书", k=5)
    assert hits
    top_ids = [a["stable_id"] for a, _ in hits[:3]]
    assert "criminal-procedure-law-0162" in top_ids, f"162 条应进前三，实际：{top_ids}"


def test_cite_renders_human_readable(law_index: LawIndex):
    assert law_index.cite("criminal-law-0224") == "《刑法》第二百二十四条"
    assert law_index.cite("criminal-procedure-law-0162").startswith("《刑事诉讼法》第一百六十二")


def test_bm25_zero_hit_is_honest_empty():
    # BM25 微语料边界：N=2 时"只出现在 1 篇"的词 IDF 恰为 0；N≥3 才恒正。真实语料（760+ 条）不受影响
    idx = BM25Index([
        ("A-01-001", "合同约定设备采购预付款"),
        ("A-02-001", "讯问笔录记录资金流向"),
        ("A-03-001", "审计报告记载转账明细"),
    ])
    assert idx.search("量子纠缠波函数坍缩", k=5) == [], "零命中必须如实为空（不注水）"
    hits = idx.search("设备采购", k=5)
    assert hits and hits[0][0] == "A-01-001"


def test_default_paths_find_bootstrap():
    paths = default_law_paths(BOOTSTRAP.parents[2])
    assert any("criminal-law" in p.name for p in paths)
