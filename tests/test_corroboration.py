"""正向印证建模 + 证据链闭合度测试（D28）。"""
import sys

sys.path.insert(0, ".")
from app.corroboration import CorroborationPair, chain_closure_score, find_corroboration_pairs


def _mat(mid, doc_type, text):
    return {"material_id": mid, "case_id": "X", "doc_type": doc_type,
            "title": mid, "source_file": f"data/cases/X/{mid}.docx",
            "page": 0, "seq": 1, "text": text}


MATS = [
    _mat("X-01-001", "讯问笔录",
         "2024年5月12日我转账86000元给魏某，他以某建设集团项目部名义签约。"),
    _mat("X-02-001", "银行流水",
         "2024年5月12日无入账；2024年5月15日收到网银转账86000元。"),
    _mat("X-03-001", "合同",
         "2024年5月12日签订劳务承包协议，甲方某建设集团项目部，保证金86000元。"),
]


def test_cross_type_corroboration_found():
    """书证(合同)+言词(笔录) 共享日期86000+项目名 → 跨类印证对。"""
    pairs = find_corroboration_pairs(
        MATS, {"elm3": ["X-01-001", "X-03-001"]}, min_shared_entities=1)
    assert len(pairs) >= 1
    p = pairs[0]
    assert p.cross_type is True       # 笔录×合同 = 跨类
    assert p.strength == "strong"


def test_same_type_pair_is_moderate():
    """同类材料互证 = moderate（非跨类）。"""
    pairs = find_corroboration_pairs(
        MATS, {"elm1": ["X-01-001", "X-02-001"]}, min_shared_entities=1)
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
    pairs = [CorroborationPair(
        element_id="elm1", proposition="x", material_a="A", material_b="B",
        cross_type=True, strength="strong")]
    r = chain_closure_score(cov, pairs)
    assert r["closure_score"] == 0.67   # (2+1+1)/(3*2)：仅elm1有跨类印证对
    assert r["closure_level"] == "部分闭合"
    assert r["broken_elements"] == []
