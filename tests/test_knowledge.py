"""P0-2 法规 RAG 链路测试（全量语料、真实 BM25 分数、零命中语义）。

语料：data/laws/raw/（蒋宇翔线入库的 CC0 快照 ce5e48b，412 部 26030 条；
上游缺陷 2 项已登记豁免——刑法为修正案十二前版本，224/266/176 逐字核对无影响）。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.knowledge import (
    AmbiguousLawArticleIdError,
    BM25Index,
    LawIndex,
    VectorBackendDisabledError,
    default_law_paths,
    get_vector_backend,
    load_law_articles,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def law_index() -> LawIndex:
    paths = default_law_paths(PROJECT_ROOT)
    assert paths, "raw 语料缺失（data/laws/raw/）"
    return LawIndex(load_law_articles(*paths))


def test_corpus_loaded_with_expected_articles(law_index: LawIndex):
    assert "criminal-law-0224" in law_index.articles
    assert "criminal-procedure-law-0162" in law_index.articles
    assert len(law_index.articles) >= 25000, "应为全量语料（26030 条量级），不是 bootstrap 子集"


def test_search_finds_article_224_for_contract_fraud(law_index: LawIndex):
    hits = law_index.search("以非法占有为目的 在签订履行合同过程中 骗取对方当事人财物 保证金", k=5)
    assert hits, "真实 BM25 必须有命中"
    assert hits[0][0]["stable_id"] == "criminal-law-0224", \
        f"224 条应为第一名（全量实测第一），实际：{hits[0][0]['stable_id']}"
    assert all(score > 0 for _, score in hits), "真实检索分数必须 > 0"


def test_search_finds_cpl_162_for_termination_opinion(law_index: LawIndex):
    """蒋宇翔侧冒烟口径：侦查终结+起诉意见书 → 刑诉法第 162 条（全量实测第一）。"""
    hits = law_index.search("公安机关侦查终结 移送人民检察院审查决定 起诉意见书", k=5)
    assert hits
    assert hits[0][0]["stable_id"] == "criminal-procedure-law-0162"


def test_cite_renders_human_readable(law_index: LawIndex):
    assert law_index.cite("criminal-law-0224") == "《刑法》第二百二十四条"
    assert law_index.cite("criminal-procedure-law-0162") == "《刑事诉讼法》第一百六十二条"


def test_law_hit_keeps_authority_and_review_unverified(law_index: LawIndex):
    article = law_index.articles["criminal-law-0224"]
    assert article["authority_status"] == "unverified"
    assert article["legal_review_status"] == "unreviewed_reference"
    assert article["source_metadata_status"] in {"declared", "unverified"}
    assert article["version_metadata_status"] in {"declared", "unverified"}


def test_missing_law_provenance_and_version_are_explicitly_unverified(tmp_path: Path):
    source = tmp_path / "law.json"
    source.write_text(
        '{"id":"example-law","title":"示例法","articles":'
        '[{"articleNumber":1,"displayNumber":"第一条","text":"示例条文"}]}',
        encoding="utf-8",
    )
    article = load_law_articles(source)[0]
    assert article["source_metadata_status"] == "unverified"
    assert article["version_metadata_status"] == "unverified"
    assert article["authority_status"] == "unverified"
    assert article["legal_review_status"] == "unreviewed_reference"
    assert article["source_file"] == source.as_posix()
    assert article["source_article_index"] == 1


def _article(stable_id: str, text: str, source_file: str, source_article_index: int) -> dict:
    return {
        "law_id": "example-law",
        "law_title": "示例法",
        "stable_id": stable_id,
        "article_number": 1,
        "display_number": "第一条",
        "path": "总则",
        "text": text,
        "source_file": source_file,
        "source_article_index": source_article_index,
    }


def test_conflicting_duplicate_ids_are_searchable_by_source_and_external_cite_rejected():
    index = LawIndex([
        _article("duplicate-law-0001", "甲方交付设备", "one.json", 4),
        _article("duplicate-law-0001", "乙方退还保证金", "two.json", 9),
    ])

    assert "duplicate-law-0001" not in index.articles
    internal_ids = index._ambiguous_external_ids["duplicate-law-0001"]
    assert len(internal_ids) == 2
    assert len(set(index._idx.ids)) == 2
    assert set(internal_ids) == set(index._idx.ids)
    with pytest.raises(AmbiguousLawArticleIdError, match="多个内容"):
        index.cite("duplicate-law-0001")
    for internal_id in internal_ids:
        citation = index.cite(internal_id)
        assert "语料来源" in citation
        assert "条〕" in citation


def test_exact_duplicate_ids_merge_and_keep_each_source_row():
    index = LawIndex([
        _article("same-law-0001", "相同条文内容", "one.json", 4),
        _article("same-law-0001", "相同条文内容", "two.json", 9),
    ])

    article = index.articles["same-law-0001"]
    assert article["internal_id"] == "same-law-0001"
    assert article["source_records"] == [
        {"source_file": "one.json", "source_article_index": 4},
        {"source_file": "two.json", "source_article_index": 9},
    ]
    assert index._idx.ids == ["same-law-0001"]


def test_explicit_vector_request_fails_clearly(monkeypatch):
    monkeypatch.setenv("YINZHENG_VECTOR", "1")
    with pytest.raises(VectorBackendDisabledError, match="not implemented"):
        get_vector_backend()


def test_vector_backend_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("YINZHENG_VECTOR", raising=False)
    assert get_vector_backend() is None


def test_bm25_zero_hit_is_honest_empty():
    # BM25 微语料边界：N=2 时"只出现在 1 篇"的词 IDF 恰为 0；N≥3 才恒正。真实语料（26000+ 条）不受影响
    idx = BM25Index([
        ("A-01-001", "合同约定设备采购预付款"),
        ("A-02-001", "讯问笔录记录资金流向"),
        ("A-03-001", "审计报告记载转账明细"),
    ])
    assert idx.search("量子纠缠波函数坍缩", k=5) == [], "零命中必须如实为空（不注水）"
    hits = idx.search("设备采购", k=5)
    assert hits and hits[0][0] == "A-01-001"


def test_default_paths_find_raw_not_index():
    paths = default_law_paths(PROJECT_ROOT)
    assert len(paths) >= 412, f"应装载全量 412 部+补录，实际 {len(paths)}"
    assert all(p.parent.name in ("laws", "extra") for p in paths)
    assert all(p.name != "index.json" for p in paths)
    # 补录两部必在（程序瑕疵检测的法律依据）
    names = {p.stem for p in paths}
    assert "police-procedure-reg" in names and "e-evidence-reg" in names
