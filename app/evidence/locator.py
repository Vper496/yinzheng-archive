"""原文引文定位与检索日志。模型给出的引文只能由本模块独立定位。"""

from __future__ import annotations

from datetime import datetime
from difflib import SequenceMatcher

from ..schemas import Citation, SearchLog

_PUNCT = str.maketrans("", "", "，。、；：？！“”‘’（）《》 \n\t\r,.;:?!()[]'")
_FUZZY_MIN_LENGTH = 12
_FUZZY_MIN_SCORE = 0.92


def _norm(text: str) -> str:
    return text.translate(_PUNCT).casefold()


def _norm_with_offsets(text: str) -> tuple[str, list[int]]:
    """Return normalized characters and their source character offsets.

    Punctuation is ignored for matching, so every surviving normalized character
    needs its own raw offset. A normalized span then maps to the smallest raw span
    containing its first and last matched characters.
    """
    normalized: list[str] = []
    offsets: list[int] = []
    for raw_offset, char in enumerate(text):
        translated = char.translate(_PUNCT).casefold()
        normalized.extend(translated)
        offsets.extend([raw_offset] * len(translated))
    return "".join(normalized), offsets


class Locator:
    def __init__(self, materials: list[dict], run_id: str, vector_backend=None):
        """材料按段落传入；保留 vector_backend 参数以兼容旧调用方。

        旧向量接口没有稳定契约，当前显式禁用。未经原文字符定位的向量
        命中不能产生 verified Citation。
        """
        self.materials = {m["material_id"]: m for m in materials}
        self.run_id = run_id
        self.vb = None
        self.search_logs: list[SearchLog] = []
        self._n = 0
        self._index: list[tuple[str, int, str, list[int], str]] = []
        for material in materials:
            normalized, offsets = _norm_with_offsets(material["text"])
            self._index.append(
                (
                    material["material_id"],
                    material["seq"],
                    normalized,
                    offsets,
                    material["text"],
                )
            )

    def log_search(self, query: str, hits: list[dict]) -> str:
        self._n += 1
        log = SearchLog(
            log_id=f"L-{self.run_id}-{self._n}",
            run_id=self.run_id,
            query=query,
            hits=hits,
            ts=datetime.now(),
        )
        self.search_logs.append(log)
        return log.log_id

    @staticmethod
    def _raw_span(offsets: list[int], start: int, end: int) -> list[int]:
        if start < 0 or end <= start or end > len(offsets):
            return [-1, -1]
        return [offsets[start], offsets[end - 1] + 1]

    @staticmethod
    def _best_fuzzy_start(target: str, candidate: str) -> tuple[float, int]:
        if len(target) < _FUZZY_MIN_LENGTH or len(candidate) < _FUZZY_MIN_LENGTH:
            return 0.0, -1
        step = max(len(target) // 8, 1)
        last_start = len(candidate) - len(target)
        starts = list(range(0, last_start + 1, step))
        if not starts or starts[-1] != last_start:
            starts.append(last_start)
        best_score, best_start = 0.0, -1
        for start in starts:
            score = SequenceMatcher(
                None, target, candidate[start : start + len(target)], autojunk=False
            ).ratio()
            if score > best_score:
                best_score, best_start = score, start
        return best_score, best_start

    def locate(
        self,
        quoted_text: str,
        prefer_material: str | None = None,
        run_id: str = "",
    ) -> Citation | None:
        """Locate the caller's original quote; fuzzy hits remain unverified candidates."""
        target = _norm(quoted_text)
        if not target:
            return None

        hits: list[dict] = []
        best_exact: Citation | None = None
        best_normalized: Citation | None = None
        best_fuzzy: tuple[float, Citation] | None = None

        for mid, seq, normalized, offsets, raw_text in self._index:
            if prefer_material and mid != prefer_material:
                continue

            raw_position = raw_text.find(quoted_text)
            if raw_position >= 0:
                citation = Citation(
                    state="verified",
                    material_id=mid,
                    quoted_text=quoted_text,
                    locator={
                        "path": "exact",
                        "page": self.materials[mid].get("page", 0),
                        "span": [raw_position, raw_position + len(quoted_text)],
                        "score": 1.0,
                        "seq": seq,
                    },
                )
                hits.append({"material_id": mid, "score": 1.0, "path": "exact"})
                if best_exact is None:
                    best_exact = citation
                continue

            position = normalized.find(target)
            if position >= 0:
                span = self._raw_span(offsets, position, position + len(target))
                citation = Citation(
                    state="claim",
                    material_id=mid,
                    quoted_text=quoted_text,
                    locator={
                        "path": "normalized_candidate",
                        "page": self.materials[mid].get("page", 0),
                        "span": span,
                        "score": 1.0,
                        "seq": seq,
                        "raw_quote": raw_text[span[0] : span[1]],
                    },
                )
                hits.append({"material_id": mid, "score": 1.0, "path": "normalized"})
                if best_normalized is None:
                    best_normalized = citation
                continue

            score, fuzzy_start = self._best_fuzzy_start(target, normalized)
            hits.append({"material_id": mid, "score": round(score, 4), "path": "fuzzy"})
            if score >= _FUZZY_MIN_SCORE and fuzzy_start >= 0:
                span = self._raw_span(
                    offsets, fuzzy_start, fuzzy_start + len(target)
                )
                citation = Citation(
                    state="claim",
                    material_id=mid,
                    quoted_text=quoted_text,
                    locator={
                        "path": "fuzzy_candidate",
                        "page": self.materials[mid].get("page", 0),
                        "span": span,
                        "score": round(score, 4),
                        "seq": seq,
                        "raw_quote": raw_text[span[0] : span[1]],
                    },
                )
                if best_fuzzy is None or score > best_fuzzy[0]:
                    best_fuzzy = (score, citation)

        self.log_search(quoted_text, sorted(hits, key=lambda h: -h["score"])[:5])
        if best_exact is not None:
            return best_exact
        if best_normalized is not None:
            return best_normalized
        if best_fuzzy is not None:
            return best_fuzzy[1]
        return None

    @property
    def last_log_ids(self) -> list[str]:
        """All log IDs produced by this locator, for CoverageJudgment references."""
        return [log.log_id for log in self.search_logs]
