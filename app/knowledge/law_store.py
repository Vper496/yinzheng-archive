"""法规快照装载与 BM25 检索。

此模块检索本地 raw/extra JSON，不在线更新、核实现行效力或确认法律解释。
缺失的出处、版本或审核记录会显式标为 unverified / unreviewed_reference。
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
_SOURCE_FIELDS = {
    "source_file",
    "source_article_index",
    "source_records",
    "source_metadata",
    "source_metadata_status",
    "version_metadata",
    "version_metadata_status",
    "declared_legal_status",
    "internal_id",
}


def _source_metadata(doc: dict) -> tuple[dict, str]:
    source = doc.get("source")
    if isinstance(source, dict):
        metadata = dict(source)
    elif isinstance(source, str) and source.strip():
        metadata = {"reference": source.strip()}
    else:
        metadata = {}
    if doc.get("issuingAuthority"):
        metadata["declared_issuing_authority"] = doc["issuingAuthority"]
    return metadata, "declared" if metadata else "unverified"


def _version_metadata(doc: dict) -> tuple[dict, str]:
    source = doc.get("source") if isinstance(doc.get("source"), dict) else {}
    fields = {
        "promulgation_date": doc.get("promulgationDate"),
        "effective_date": doc.get("effectiveDate"),
        "consolidated_text_date": source.get("consolidatedTextDate"),
        "amendment_xii_adopted_date": source.get("amendmentXIIAdoptedDate"),
        "amendment_xii_effective_date": source.get("amendmentXIIEffectiveDate"),
    }
    metadata = {key: value for key, value in fields.items() if value not in (None, "")}
    return metadata, "declared" if metadata else "unverified"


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
        source_metadata, source_status = _source_metadata(doc)
        version_metadata, version_status = _version_metadata(doc)
        for source_article_index, a in enumerate(doc.get("articles", []), start=1):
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
                "source_metadata": source_metadata,
                "source_metadata_status": source_status,
                "version_metadata": version_metadata,
                "version_metadata_status": version_status,
                "declared_legal_status": doc.get("status"),
                # Corpus declarations are not a legal-currentness review.
                "authority_status": "unverified",
                "legal_review_status": "unreviewed_reference",
                # Duplicate upstream IDs must be traceable to the actual input row.
                "source_file": p.as_posix(),
                "source_article_index": source_article_index,
            })
    return articles


def default_law_paths(base: str | Path = ".") -> list[Path]:
    """Load configured raw and extra snapshots; filenames do not verify authority."""
    root = Path(base)
    current_criminal_law = root / "data/laws/extra/criminal-law-current.json"
    if not current_criminal_law.is_file():
        raise FileNotFoundError(f"缺少配置的刑法快照覆盖文件：{current_criminal_law}")
    raw = [
        p for p in sorted((root / "data/laws/raw").glob("*/laws/*.json"))
        if p.name not in {"index.json", "criminal-law.json"}
    ]
    extra = sorted((root / "data/laws/extra").glob("*.json"))
    return raw + extra


class LawIndex:
    """BM25 index of stored legal references with provenance limits on each hit."""

    def __init__(self, articles: list[dict]):
        # Upstream stable IDs are not guaranteed unique (the source corpus has
        # known collisions). Merge only identical article identity/content;
        # keep every version/source declaration per row and separate conflicts.
        grouped: dict[str, list[dict]] = {}
        seen_by_id: dict[str, list[dict]] = {}
        for input_ordinal, raw in enumerate(articles, start=1):
            article = dict(raw)
            stable_id = article["stable_id"]
            source_record = _source_record(article, input_ordinal)
            article["source_records"] = [source_record]
            comparable = _comparable_article(article)
            matches = next(
                (existing for existing in seen_by_id.get(stable_id, [])
                 if _comparable_article(existing) == comparable),
                None,
            )
            if matches is not None:
                _merge_source_records(matches, article["source_records"])
                continue
            seen_by_id.setdefault(stable_id, []).append(article)
            grouped.setdefault(stable_id, []).append(article)

        self.articles: dict[str, dict] = {}
        self._articles_by_internal_id: dict[str, dict] = {}
        self._ambiguous_external_ids: dict[str, tuple[str, ...]] = {}
        reserved_internal_ids: set[str] = set()
        for stable_id, records in grouped.items():
            if len(records) == 1:
                records[0]["internal_id"] = stable_id
                self.articles[stable_id] = records[0]
            else:
                for article in records:
                    article["internal_id"] = _internal_id(stable_id, article["source_records"][0])
            for article in records:
                internal_id = article["internal_id"]
                if internal_id in reserved_internal_ids:
                    # Make malformed duplicate source coordinates explicit too.
                    suffix = 2
                    candidate = f"{internal_id}::conflict-{suffix}"
                    while candidate in reserved_internal_ids:
                        suffix += 1
                        candidate = f"{internal_id}::conflict-{suffix}"
                    article["internal_id"] = candidate
                    internal_id = candidate
                reserved_internal_ids.add(internal_id)
                self._articles_by_internal_id[internal_id] = article
            if len(records) > 1:
                self._ambiguous_external_ids[stable_id] = tuple(
                    article["internal_id"] for article in records
                )

        docs = [
            (a["internal_id"], f"{a['display_number']} {a['path']} {a['text']}")
            for a in self._articles_by_internal_id.values()
        ]
        self._idx = BM25Index(docs)

    def search(self, query: str, k: int = 5) -> list[tuple[dict, float]]:
        """返回 [(法条记录, bm25分数)]，按分排序，零命中为空。"""
        return [
            (self._articles_by_internal_id[internal_id], score)
            for internal_id, score in self._idx.search(query, k)
        ]

    def cite(self, stable_id: str) -> str:
        """Format a readable citation; formatting does not validate legal authority."""
        ambiguous = self._ambiguous_external_ids.get(stable_id)
        if ambiguous:
            choices = ", ".join(ambiguous)
            raise AmbiguousLawArticleIdError(
                f"法条 ID {stable_id!r} 在语料中对应多个内容；请使用带来源定位的 internal_id：{choices}"
            )
        a = self._articles_by_internal_id.get(stable_id) or self.articles.get(stable_id)
        if not a:
            return stable_id
        short = a["law_title"].replace("中华人民共和国", "《", 1) + "》"
        citation = f"{short}{a['display_number']}"
        if stable_id != a["stable_id"]:
            source = a["source_records"][0]
            return f"{citation}〔语料来源：{source['source_file']} 第{source['source_article_index']}条〕"
        return citation


class AmbiguousLawArticleIdError(ValueError):
    """Raised when a source-provided article ID points to conflicting records."""


def _source_record(article: dict, input_ordinal: int) -> dict:
    fields = (
        "source_file", "source_article_index", "source_metadata",
        "source_metadata_status", "version_metadata", "version_metadata_status",
        "declared_legal_status",
    )
    record = {key: article[key] for key in fields if key in article}
    if "source_file" not in record:
        record["source_file"] = f"<input:{input_ordinal}>"
    if "source_article_index" not in record:
        record["source_article_index"] = input_ordinal
    return record


def _comparable_article(article: dict) -> dict:
    return {key: value for key, value in article.items() if key not in _SOURCE_FIELDS}


def _merge_source_records(target: dict, source_records: list[dict]) -> None:
    known = {
        (record.get("source_file"), record.get("source_article_index"))
        for record in target["source_records"]
    }
    for record in source_records:
        key = (record.get("source_file"), record.get("source_article_index"))
        if key not in known:
            target["source_records"].append(record)
            known.add(key)


def _internal_id(stable_id: str, source: dict) -> str:
    return f"{stable_id}::source:{source['source_file']}#{source['source_article_index']}"
