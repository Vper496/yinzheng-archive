"""Regression cases for raw quote preservation and conservative locator states."""

from __future__ import annotations

from app.evidence.locator import Locator


def _locator(text: str, vector_backend=None) -> Locator:
    return Locator(
        [{"material_id": "M-1", "seq": 1, "text": text}],
        run_id="T",
        vector_backend=vector_backend,
    )


def test_literal_quote_returns_exact_raw_span_and_preserves_request_quote():
    citation = _locator("甲，乙丙。 ").locate("乙丙", prefer_material="M-1")

    assert citation is not None
    assert citation.state == "verified"
    assert citation.quoted_text == "乙丙"
    assert citation.locator["path"] == "exact"
    assert citation.locator["span"] == [2, 4]


def test_normalized_punctuation_match_remains_unverified_and_exposes_raw_quote():
    citation = _locator("甲，乙丙。 ").locate("乙，丙", prefer_material="M-1")

    assert citation is not None
    assert citation.state == "claim"
    assert citation.quoted_text == "乙，丙"
    assert citation.locator["path"] == "normalized_candidate"
    assert citation.locator["span"] == [2, 4]
    assert citation.locator["raw_quote"] == "乙丙"


def test_fuzzy_match_above_threshold_is_a_candidate_not_verified_evidence():
    source = (
        "卷内记载甲公司账户于2024年1月1日至2024年1月31日转账涉案金额合计100000元，"
        "原始流水已经逐笔核对并有清晰记录。"
    )
    request_quote = source.replace("逐笔核对", "逐项核对")
    citation = _locator(source).locate(request_quote, prefer_material="M-1")

    assert citation is not None
    assert citation.state == "claim"
    assert citation.quoted_text == request_quote
    assert citation.locator["path"] == "fuzzy_candidate"
    assert citation.locator["score"] >= 0.92
    assert citation.locator["span"][0] >= 0


def test_short_fuzzy_guess_is_rejected():
    citation = _locator("甲乙丙丁戊己庚辛101元。 ").locate("甲乙丙丁戊己庚辛100元")

    assert citation is None


def test_legacy_vector_backend_is_explicitly_disabled():
    class InactiveBackend:
        def search(self, *args, **kwargs):
            raise AssertionError("inactive vector backend must not be called")

    locator = _locator("一段没有对应引文的原文材料。", vector_backend=InactiveBackend())

    assert locator.locate("完全不同且不存在的引文", prefer_material="M-1") is None
