"""Legacy offline corpus preparation, not wired to the active review pipeline.

The generated files are a local build artifact; their presence does not mean
the main review uses legal retrieval or that the source is legally current.
"""

from __future__ import annotations

import json
from pathlib import Path

import jieba

CORPUS_DIR = Path("data/laws/chinese-law-corpus-master/laws")
EXTRA_DIR = Path("data/laws/extra")  # 官方渠道补录（部门规章/规范性文件）
OUT_DIR = Path("data/kb")
TARGET_LAWS = {
    "criminal-law.json": "刑法",
    "criminal-procedure-law.json": "刑事诉讼法",
}

_stop = set(
    "的了是的在和与及对其等为以由从向于是一二三四五六七八九十条款项但或者如果应当可以不得责任人员案件进行有关可能".split()
)


def tokenize(text: str) -> list[str]:
    return [w for w in jieba.lcut(text) if w.strip() and w not in _stop and not w.isspace()]


def build() -> dict:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    entries: list[dict] = []

    for fname, law_name in TARGET_LAWS.items():
        src = CORPUS_DIR / fname
        if not src.exists():
            continue
        law = json.loads(src.read_text(encoding="utf-8"))
        for art in law.get("articles", []):
            entries.append(
                {
                    "law": law_name,
                    "article_no": art.get("displayNumber", ""),
                    "path": " > ".join(art.get("path", [])),
                    "text": art.get("text", ""),
                    "id": art.get("id", ""),
                }
            )

    # 补录：部门规章/规范性文件（官方全文，见 data/laws/extra/*.py 解析器）
    extra_srcs = sorted(EXTRA_DIR.glob("*.json")) if EXTRA_DIR.exists() else []
    for src in extra_srcs:
        law = json.loads(src.read_text(encoding="utf-8"))
        law_name = law.get("title", src.stem)
        for art in law.get("articles", []):
            entries.append(
                {
                    "law": law_name,
                    "article_no": art.get("displayNumber", ""),
                    "path": " > ".join(art.get("path", [])),
                    "text": art.get("text", ""),
                    "id": f"{law.get('id', src.stem)}-{art.get('articleNumber', 0):04d}",
                }
            )
    corpus = [tokenize(e["law"] + " " + e["article_no"] + " " + e["text"]) for e in entries]

    (OUT_DIR / "law_kb.jsonl").write_text(
        "\n".join(json.dumps(e, ensure_ascii=False) for e in entries), encoding="utf-8"
    )
    # 词元库用 JSON 存储（弃 pickle：反序列化风险 + 静态扫描路径标记）；
    # search() 首次调用时由词元重建 BM25（1179 条构建毫秒级，进程内缓存）
    (OUT_DIR / "law_corpus.json").write_text(
        json.dumps(corpus, ensure_ascii=False), encoding="utf-8"
    )

    return {"laws": len({e["law"] for e in entries}), "articles": len(entries)}


_BM25_CACHE: dict | None = None


def _load_bm25():
    """进程内懒加载：词元 JSON → BM25Okapi（替代 pickle 索引）。"""
    global _BM25_CACHE
    if _BM25_CACHE is None:
        from rank_bm25 import BM25Okapi

        corpus = json.loads((OUT_DIR / "law_corpus.json").read_text(encoding="utf-8"))
        _BM25_CACHE = {"bm25": BM25Okapi(corpus)}
    return _BM25_CACHE["bm25"]


def search(query: str, k: int = 5) -> list[dict]:
    lines = (OUT_DIR / "law_kb.jsonl").read_text(encoding="utf-8").splitlines()
    entries = [json.loads(line) for line in lines if line]
    bm25 = _load_bm25()
    scores = bm25.get_scores(tokenize(query))
    ranked = sorted(zip(entries, scores, strict=True), key=lambda x: -x[1])[:k]
    return [{**e, "score": round(float(s), 3)} for e, s in ranked]


if __name__ == "__main__":
    stats = build()
    print(f"知识库构建完成：{stats['laws']} 部法律 / {stats['articles']} 条 → data/kb/")
    for q in ["证据确实充分", "传唤讯问犯罪嫌疑人", "电子数据的收集提取", "逮捕的条件"]:
        hits = search(q, k=2)
        print(f"\n检索「{q}」:")
        for h in hits:
            print(f"  {h['law']}{h['article_no']} ({h['score']}) {h['text'][:60]}…")
