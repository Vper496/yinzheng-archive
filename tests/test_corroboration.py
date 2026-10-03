"""Candidate-link and descriptive coverage-count boundaries."""

import sys

sys.path.insert(0, ".")
from app.corroboration import CorroborationPair, chain_closure_score, find_corroboration_pairs


def _mat(mid, doc_type, text, source_file=None):
    return {
        "material_id": mid,
        "case_id": "X",
        "doc_type": doc_type,
        "title": mid,
        "source_file": source_file or f"data/cases/X/{mid}.docx",
        "page": 0,
        "seq": 1,
        "text": text,
    }


MATS = [
    _mat(
        "X-01-001", "讯问笔录", "2024年5月12日我转账86000元给魏某，他以某建设集团项目部名义签约。"
    ),
    _mat("X-02-001", "银行流水", "2024年5月12日无入账；2024年5月15日收到网银转账86000元。"),
    _mat(
        "X-03-001", "合同", "2024年5月12日签订劳务承包协议，甲方某建设集团项目部，保证金86000元。"
    ),
]


def test_different_document_types_only_make_a_candidate_link():
    pairs = find_corroboration_pairs(
        MATS, {"elm3": ["X-01-001", "X-03-001"]}, min_shared_entities=1
    )
    assert len(pairs) == 1
    pair = pairs[0]
    assert pair.cross_type is True  # Descriptive label difference only.
    assert pair.association_status == "candidate"
    assert pair.support_status == "unverified"
    assert pair.source_independence == "unknown"
    assert pair.strength is None
    assert pair.to_dict()["source_independence"] == "unknown"


def test_same_document_paragraphs_are_not_independent_sources():
    mats = [
        _mat("X-01-001", "其他", "2024年5月12日支付86000元。", "data/cases/X/同一文书.docx"),
        _mat("X-01-002", "银行流水", "2024年5月12日收到86000元。", "data/cases/X/同一文书.docx"),
    ]
    pairs = find_corroboration_pairs(mats, {"elm1": ["X-01-001", "X-01-002"]})
    assert len(pairs) == 1
    assert pairs[0].source_relationship == "same_document"
    assert pairs[0].source_independence == "not_independent"


def test_fact_registry_and_scoped_witnesses_are_ids_only():
    mats = [
        _mat("X-01-001", "讯问笔录", "2024年5月12日支付86000元。"),
        _mat("X-02-001", "银行流水", "2024年5月12日收到86000元。"),
    ]
    registry = {
        "facts": [
            {
                "fact_id": "f1",
                "citations": [
                    {"material_id": "X-01-001", "quote_id": "q1"},
                    {"material_id": "X-02-001", "quote_id": "q2"},
                ],
            }
        ]
    }
    review = {
        "witness_library": {
            "q1": {
                "material_id": "X-01-001",
                "source_match_status": "verbatim",
                "quoted_text": "2024年5月12日支付86000元。",
            },
            "q2": {
                "material_id": "X-02-001",
                "source_match_status": "verbatim",
                "quoted_text": "2024年5月12日收到86000元。",
            },
            "q3": {
                "material_id": "X-02-001",
                "source_match_status": "fuzzy",
                "quoted_text": "2024年5月12日收到86000元。",
            },
        }
    }
    pair = find_corroboration_pairs(
        mats,
        {"elm1": ["X-01-001", "X-02-001"]},
        fact_registry=registry,
        review_metadata=review,
    )[0]
    assert pair.builder_fact_ids == ["f1"]
    assert pair.verbatim_witness_ids_a == ["q1"]
    assert pair.verbatim_witness_ids_b == ["q2"]
    assert pair.support_status == "unverified"
    assert pair.source_independence == "unknown"


def test_different_amounts_do_not_match_after_unit_normalization():
    mats = [
        _mat("X-01-001", "讯问笔录", "2024年5月12日我向对方支付了100万元保证金。"),
        _mat("X-02-001", "合同", "合同约定保证金100元，2024年5月12日签订。"),
    ]
    pairs = find_corroboration_pairs(
        mats, {"elm3": ["X-01-001", "X-02-001"]}, min_shared_entities=3
    )
    assert pairs == []


def test_equivalent_amount_text_is_a_candidate_anchor():
    mats = [
        _mat("X-01-001", "讯问笔录", "2024年5月12日转账46万元给对方。"),
        _mat("X-02-001", "银行流水", "2024年5月12日收到转账460,000.00元。"),
    ]
    pairs = find_corroboration_pairs(
        mats, {"elm3": ["X-01-001", "X-02-001"]}, min_shared_entities=2
    )
    assert len(pairs) == 1
    assert "¥460000" in pairs[0].shared_entities
    assert pairs[0].association_status == "candidate"


def test_amount_format_avoids_scientific_notation():
    from app.corroboration import _entities

    entities = _entities("共支付100万元。")
    assert "¥1000000" in entities
    assert not any("e+" in entity for entity in entities)


def test_decimal_amounts_do_not_round_into_the_same_anchor():
    mats = [
        _mat("X-01-001", "讯问笔录", "2024年5月12日支付0.009元。"),
        _mat("X-02-001", "银行流水", "2024年5月12日支付0.01元。"),
    ]
    assert find_corroboration_pairs(mats, {"elm1": ["X-01-001", "X-02-001"]}) == []


def test_oversized_or_malformed_amounts_are_not_numeric_anchors():
    from app.corroboration import _amount_status, _entities

    oversized = "9" * 129
    assert "¥" not in " ".join(_entities(f"2024年5月12日支付{oversized}元。"))
    assert _amount_status(f"支付{oversized}元") == "unparsed_amount"
    assert not any(entity.startswith("¥") for entity in _entities("支付1,23元。"))


def test_cross_type_and_legacy_strength_do_not_change_descriptive_counts():
    coverage = [
        {"element_id": "elm1", "verdict": "covered"},
        {"element_id": "elm2", "verdict": "partial"},
        {"element_id": "elm3", "verdict": "missing"},
        {"element_id": "elm4", "verdict": "not_applicable"},
        {"element_id": "elm5", "verdict": "disputed"},
        {"element_id": "elm6", "review_status": "draft"},
    ]
    pair = CorroborationPair(
        element_id="elm1",
        proposition="legacy constructor",
        material_a="A",
        material_b="B",
        cross_type=True,
        strength="strong",
    )
    result = chain_closure_score(coverage, [pair])
    assert result["closure_score"] is None
    assert result["closure_level"] is None
    assert result["element_counts"] == {
        "covered": 1,
        "partial": 1,
        "missing": 1,
        "disputed": 1,
        "not_applicable": 1,
        "unverified": 1,
    }
    assert "elm5(disputed)" in result["review_elements"]
    assert "elm6(unverified)" in result["review_elements"]
    assert result["total_elements"] == 6
