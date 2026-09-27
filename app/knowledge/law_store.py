"""法规库装载与法条检索（P0-2）。

数据源：data/laws/raw/ 下的 CC0 语料 JSON 快照（蒋宇翔线入库，commit ce5e48b，
对账 412 法 + 278 指导案例 + 446 公报案例，SHA-256 清单见 raw/sha256sums.txt）。
刑法 raw 快照保留原样，但其 2009 年版本不再进入 LawIndex；由 data/laws/extra/
criminal-law-current.json 覆盖，依据国家法律法规数据库 2020 年整编文本叠加刑法修正案（十二）。
字段 id/title/articles[{id, articleNumber, displayNumber, path, text}]。
切分口径（已拍板）：article 整条不拆款——引用语义单位是"第X条"，
款级定位归 app/evidence 定位引擎做 span 高亮。

已知上游缺陷（登记于语料线，校验器豁免且可检出）：
①其余 raw 法规沿用上游版本；
②sfjs-a2df6ac48b 存在重复条文 id。bootstrap 临时语料已退役（git 史可查）。
"""
from __future__ import annotations

import json
from pathlib import Path

from .bm25 import BM25Index

RAW_LAWS_GLOB = "data/laws/raw/*/laws/*.json"


def load_law_articles(*paths: str | Path) -> list[dict]:
    """装载法条记录（article 整条）。laws/index.json（目录清单，list 结构）跳过。"""
    articles: list[dict] = []
    for p in paths:
        p = Path(p)
        if p.name == "index.json":
            continue
        doc = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            continue
        for a in doc.get("articles", []):
            # laws/extra（159号令/电子数据规定）条文无 id 字段，按 {law_id}-{条号:04d} 合成
            stable_id = a.get("id") or f"{doc['id']}-{int(a.get('articleNumber') or 0):04d}"
            articles.append({
                "law_id": doc["id"],
                "law_title": doc["title"],
                "stable_id": stable_id,
                "article_number": a.get("articleNumber"),
                "display_number": a.get("displayNumber", ""),
                "path": " › ".join(a.get("path", [])),
                "text": a.get("text", ""),
            })
    return articles


def default_law_paths(base: str | Path = ".") -> list[Path]:
    """装载全量 raw 法规与补录，同时以官方现行整编刑法覆盖旧 raw 快照。
    指导案例/公报案例不入 LawIndex（另有用途，见 raw/PROVENANCE.md）。"""
    root = Path(base)
    current_criminal_law = root / "data/laws/extra/criminal-law-current.json"
    if not current_criminal_law.is_file():
        raise FileNotFoundError(f"缺少官方现行刑法覆盖文件：{current_criminal_law}")
    raw = [
        p for p in sorted((root / "data/laws/raw").glob("*/laws/*.json"))
        if p.name not in {"index.json", "criminal-law.json"}
    ]
    extra = sorted((root / "data/laws/extra").glob("*.json"))  # 刑法现行文本+159号令+电子数据规定
    return raw + extra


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
