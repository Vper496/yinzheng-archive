"""法规库装载与法条检索（P0-2）。

数据源：data/laws/{bootstrap,raw}/ 下的 CC0 语料 JSON（lttxzmj/chinese-law-corpus），
字段 id/title/articles[{id, articleNumber, displayNumber, path, text}]。
切分口径（已拍板）：article 整条不拆款——引用语义单位是"第X条"，
款级定位归 app/evidence 定位引擎做 span 高亮。

已知缺陷（见 data/laws/bootstrap/MANIFEST.md）：bootstrap 的刑法为修正案(十二)前版本，
三罪名条文无影响，其他罪名引用前须官方源复核。
"""
from __future__ import annotations

import json
from pathlib import Path

from .bm25 import BM25Index

LAWS_DIRS = ("data/laws/bootstrap", "data/laws/raw")


def load_law_articles(*paths: str | Path) -> list[dict]:
    """装载法条记录（article 整条）。"""
    articles: list[dict] = []
    for p in paths:
        doc = json.loads(Path(p).read_text(encoding="utf-8"))
        for a in doc.get("articles", []):
            articles.append({
                "law_id": doc["id"],
                "law_title": doc["title"],
                "stable_id": a["id"],
                "article_number": a.get("articleNumber"),
                "display_number": a.get("displayNumber", ""),
                "path": " › ".join(a.get("path", [])),
                "text": a.get("text", ""),
            })
    return articles


def default_law_paths(base: str | Path = ".") -> list[Path]:
    """默认装载目录（bootstrap 在前，raw 落地后并入；stable_id 重复时以先载为准）。"""
    found: list[Path] = []
    for d in LAWS_DIRS:
        p = Path(base) / d
        if p.is_dir():
            found.extend(sorted(p.glob("*.json")))
    return found


class LawIndex:
    """法条 BM25 索引。检索文本=display_number+path+条文正文（编章节路径参与匹配）。"""

    def __init__(self, articles: list[dict]):
        self.articles = {a["stable_id"]: a for a in articles}
        docs = [
            (a["stable_id"], f"{a['display_number']} {a['path']} {a['text']}")
            for a in articles
        ]
        self._idx = BM25Index(docs)

    def search(self, query: str, k: int = 5) -> list[tuple[dict, float]]:
        """返回 [(法条记录, bm25分数)]，按分排序，零命中为空。"""
        return [
            (self.articles[stable_id], score)
            for stable_id, score in self._idx.search(query, k)
        ]

    def cite(self, stable_id: str) -> str:
        """人读引用：《刑法》第224条。"""
        a = self.articles.get(stable_id)
        if not a:
            return stable_id
        short = a["law_title"].replace("中华人民共和国", "《", 1) + "》"
        return f"{short}{a['display_number']}"
