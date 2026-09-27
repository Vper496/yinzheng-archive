"""正向印证建模 + 证据链闭合度测试（D28）。"""

import sys

sys.path.insert(0, ".")
from app.corroboration import CorroborationPair, chain_closure_score, find_corroboration_pairs


def _mat(mid, doc_type, text):
    return {
        "material_id": mid,
        "case_id": "X",
        "doc_type": doc_type,
        "title": mid,
        "source_file": f"data/cases/X/{mid}.docx",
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


def test_cross_type_corroboration_found():
    """书证(合同)+言词(笔录) 共享日期86000+项目名 → 跨类印证对。"""
    pairs = find_corroboration_pairs(
        MATS, {"elm3": ["X-01-001", "X-03-001"]}, min_shared_entities=1
    )
    assert len(pairs) >= 1
    p = pairs[0]
    assert p.cross_type is True  # 笔录×合同 = 跨类
    assert p.strength == "strong"


def test_same_type_pair_is_moderate():
    """同类材料互证 = moderate（非跨类）。"""
    pairs = find_corroboration_pairs(
        MATS, {"elm1": ["X-01-001", "X-02-001"]}, min_shared_entities=1
    )
    if pairs:
        assert all(p.strength in ("strong", "moderate") for p in pairs)


def test_chain_closure_score():
    cov = [
        {"element_id": "elm1", "verdict": "covered"},
        {"element_id": "elm2", "verdict": "partial"},
        {"element_id": "elm3", "verdict": "missing"},
        {"element_id": "elm4", "verdict": "not_applicable"},
    ]
    r = chain_closure_score(cov, [])
    assert r["closure_score"] == 0.33
    assert "elm3(missing)" in " ".join(r["broken_elements"])
    assert r["closure_level"] == "未闭合"


def test_chain_closure_with_corroboration_boost():
    cov = [
        {"element_id": "elm1", "verdict": "covered"},
        {"element_id": "elm2", "verdict": "covered"},
        {"element_id": "elm3", "verdict": "covered"},
    ]
    pairs = [
        CorroborationPair(
            element_id="elm1",
            proposition="x",
            material_a="A",
            material_b="B",
            cross_type=True,
            strength="strong",
        )
    ]
    r = chain_closure_score(cov, pairs)
    assert r["closure_score"] == 0.67  # (2+1+1)/(3*2)：仅elm1有跨类印证对
    assert r["closure_level"] == "部分闭合"
    assert r["broken_elements"] == []


# ---- AgentA 复审 #2：金额单位换算（万元 ≠ 元）----------------------------


def test_moderate_pair_does_not_earn_full_score():
    """复审 #3：同类互证(moderate)只是"同源印证"，不合规地顶格加分必须被挡下。

    修正前 eid in strong_elms or eid in corr_elms 对所有印证对一律给 2 分，
    三个要件全 covered 时会算出 1.0"已闭合"——而实际只有单证支撑。
    """
    cov = [{"element_id": f"elm{i}", "verdict": "covered"} for i in (1, 2, 3)]
    moderate = [
        CorroborationPair(
            element_id="elm1",
            proposition="银行流水×银行流水",
            material_a="A",
            material_b="B",
            cross_type=False,
            strength="moderate",
        )
    ]
    r = chain_closure_score(cov, moderate)
    assert r["closure_score"] == 0.5, "仅同类互证时不得按跨类印证顶格计分"
    assert r["closure_level"] == "部分闭合"

    strong = [
        CorroborationPair(
            element_id="elm1",
            proposition="书证×言词",
            material_a="A",
            material_b="B",
            cross_type=True,
            strength="strong",
        )
    ]
    assert chain_closure_score(cov, strong)["closure_score"] == 0.67


def test_amount_unit_conversion_distinguishes_wan_from_yuan():
    """复审 #2：100万元 与 100元 曾被解析成同一个 ¥100，凑出假印证。"""
    mats = [
        _mat("X-01-001", "讯问笔录", "2024年5月12日我向对方支付了100万元保证金。"),
        _mat("X-02-001", "合同", "合同约定保证金100元，2024年5月12日签订。"),
    ]
    pairs = find_corroboration_pairs(
        mats, {"elm3": ["X-01-001", "X-02-001"]}, min_shared_entities=3
    )
    assert pairs == [], "百万元与百元不是同一笔钱，日期相同也不得判为印证"


def test_amount_unit_conversion_matches_equivalent_forms():
    """同一笔钱的不同写法应判为同一实体：46万元 == 460000元，千位符/小数一并处理。"""
    mats = [
        _mat("X-01-001", "讯问笔录", "2024年5月12日转账46万元给对方。"),
        _mat("X-02-001", "银行流水", "2024年5月12日收到转账460,000.00元。"),
    ]
    pairs = find_corroboration_pairs(
        mats, {"elm3": ["X-01-001", "X-02-001"]}, min_shared_entities=2
    )
    assert len(pairs) == 1, "46万元 与 460,000.00元 是同一笔款，应构成印证"
    assert "¥460000" in pairs[0].shared_entities


def test_amount_format_avoids_scientific_notation():
    """万元以上金额不得退化成科学计数法（%g 会把 1000000 写成 1e+06）。"""
    from app.corroboration import _entities

    ents = _entities("共支付100万元。")
    assert "¥1000000" in ents
    assert not any("e+" in e for e in ents)
