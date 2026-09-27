"""时间线抽取器测试：日期多格式、无年份继承、分类、金额挂接、位置去重。"""
import sys

sys.path.insert(0, ".")
from app.timeline.extractor import extract


def _mat(mid: str, text: str) -> dict:
    return {"material_id": mid, "case_id": "X", "doc_type": "其他",
            "title": mid, "source_file": f"data/cases/X/{mid}.docx",
            "page": 0, "seq": 1, "text": text}


def test_basic_extraction_and_sort():
    mats = [
        _mat("X-01-001", "2024年5月12日，被害人转账86000元。2024年5月15日，款项入账。"),
        _mat("X-02-001", "犯罪嫌疑人于2024-06-01到案。5月13日其将款项转出。"),
    ]
    events = extract(mats)
    dates = [e["date"] for e in events]
    assert dates == sorted(dates)
    assert "2024-05-12" in dates and "2024-06-01" in dates
    # 无年份日期继承同材料年份且打推断标
    inferred = [e for e in events if e["date"] == "2024-05-13"]
    assert inferred and inferred[0]["date_inferred"] is True
    # 金额挂接
    ev12 = next(e for e in events if e["date"] == "2024-05-12")
    assert 86000.0 in ev12["amounts"]


def test_kind_classification_and_dedup():
    mats = [
        _mat("X-01-001", "2024年3月12日，五人到我所报案。"),
        _mat("X-01-001", "2024年3月12日，五人到我所报案。"),   # 同材料同句 → 去重
    ]
    events = extract(mats)
    assert len(events) == 1
    assert events[0]["kind"] == "报案"
    assert events[0]["significance"] == "🟡"
