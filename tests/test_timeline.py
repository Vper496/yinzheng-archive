"""Date precision, calendar validation, local year context, and event matching."""

import sys

sys.path.insert(0, ".")
from app.timeline.extractor import extract


def _mat(mid: str, text: str) -> dict:
    return {
        "material_id": mid,
        "case_id": "X",
        "doc_type": "其他",
        "title": mid,
        "source_file": f"data/cases/X/{mid}.docx",
        "page": 0,
        "seq": 1,
        "text": text,
    }


def test_basic_extraction_and_adjacent_sentence_year_inference():
    materials = [
        _mat("X-01-001", "2024年5月12日，被害人转账86000元。2024年5月15日，款项入账。"),
        _mat("X-02-001", "犯罪嫌疑人于2024-06-01到案。5月13日其将款项转出。"),
    ]
    events = extract(materials)
    dates = [event["date"] for event in events if event["date"]]
    assert dates == sorted(dates)
    assert "2024-05-12" in dates and "2024-06-01" in dates
    inferred = next(event for event in events if event["date"] == "2024-05-13")
    assert inferred["date_inferred"] is True
    assert inferred["year_inferred_from"] == "2024-06-01"
    assert inferred["date_precision"] == "day"
    event_12 = next(event for event in events if event["date"] == "2024-05-12")
    assert "86000" in event_12["amounts"]


def test_yearless_date_is_not_inferred_from_a_future_date_in_same_sentence():
    events = extract(
        [_mat("X-01-001", "5月12日收到款项，预计2024年5月15日移送。")]
    )
    observation = next(event for event in events if event["date_text"] == "5月12日")
    assert observation["date"] is None
    assert observation["date_status"] == "year_unknown"
    assert observation["year_inferred_from"] is None


def test_calendar_validation_and_precision_are_preserved():
    materials = [
        _mat(
            "X-01-001",
            "2024年2月30日转账99元。约在2024年5月发生交易。2024年形成笔录。",
        )
    ]
    events = extract(materials)
    assert all(event["date"] != "2024-02-30" for event in events)
    month = next(event for event in events if event["date"] == "2024-05")
    year = next(event for event in events if event["date"] == "2024")
    assert month["date_precision"] == "month"
    assert year["date_precision"] == "year"
    assert all("-01" not in (event["date"] or "") for event in events)


def test_yearless_date_without_local_anchor_stays_unanchored():
    material = _mat(
        "X-01-001",
        "2022年形成早期记录。中间材料较长。后来在5月12日收到转账86000元。",
    )
    events = extract([material])
    observation = next(event for event in events if event["date_text"] == "5月12日")
    assert observation["date"] is None
    assert observation["date_status"] == "year_unknown"
    assert observation["year_inferred_from"] is None
    assert observation["date_inferred"] is False


def test_invalid_yearless_calendar_date_is_discarded():
    events = extract([_mat("X-01-001", "2月30日发生交易。")])
    assert events == []


def test_impossible_calendar_date_is_discarded_but_leap_day_is_valid():
    events = extract(
        [
            _mat(
                "X-01-001",
                "2024-02-30转账10元。2024.2.29转账20元。",
            )
        ]
    )
    assert len(events) == 1
    assert events[0]["date"] == "2024-02-29"


def test_multiple_dates_in_clear_clauses_keep_separate_amounts():
    events = extract(
        [_mat("X-01-001", "2024年5月1日转账100元，2024年5月2日入账200元。")]
    )
    assert [event["date"] for event in events] == ["2024-05-01", "2024-05-02"]
    assert events[0]["amounts"] == ["100"]
    assert events[1]["amounts"] == ["200"]
    assert events[0]["quoted_text"].endswith("100元")


def test_thousands_commas_do_not_split_date_context_or_truncate_amounts():
    events = extract(
        [_mat("X-01-001", "2024年5月1日支付金额1,234,567元，2024年5月2日收到款项2,000元。")]
    )
    first = next(event for event in events if event["date"] == "2024-05-01")
    second = next(event for event in events if event["date"] == "2024-05-02")
    assert "支付金额1,234,567元" in first["quoted_text"]
    assert first["amounts"] == ["1234567"]
    assert first["amount_status"] == "exact_decimal_strings"
    assert second["amounts"] == ["2000"]
    assert second["amount_status"] == "exact_decimal_strings"


def test_multiple_dates_without_clear_clause_mapping_are_date_only():
    events = extract(
        [_mat("X-01-001", "2024年5月1日和2024年5月2日先后转账100元。")]
    )
    assert len(events) == 2
    assert all(event["kind"] == "其他" for event in events)
    assert all(event["amounts"] == [] for event in events)
    assert all(event["event_match_status"] == "date_only_ambiguous_multiple_dates" for event in events)
    assert all(event["amount_status"] == "not_assessed_ambiguous_date_mapping" for event in events)


def test_unanchored_month_day_is_visible_without_fabricated_day_or_year():
    events = extract([_mat("X-01-001", "5月12日转账46000元。")])
    assert len(events) == 1
    assert events[0]["date"] is None
    assert events[0]["date_precision"] == "day"
    assert events[0]["date_status"] == "year_unknown"
    assert events[0]["amounts"] == ["46000"]


def test_kind_classification_and_duplicate_materials():
    materials = [
        _mat("X-01-001", "2024年3月12日，五人到我所报案。"),
        _mat("X-01-001", "2024年3月12日，五人到我所报案。"),
    ]
    events = extract(materials)
    assert len(events) == 1
    assert events[0]["kind"] == "报案"
    assert events[0]["significance"] == "🟡"


def test_amount_units_are_normalized_to_yuan():
    events = extract(
        [
            _mat("X-01-001", "2024年5月12日，其向对方支付46万元保证金。"),
            _mat("X-02-001", "2024年6月1日，退还46元手续费。"),
        ]
    )
    by_date = {event["date"]: event for event in events}
    assert by_date["2024-05-12"]["amounts"] == ["460000"]
    assert by_date["2024-06-01"]["amounts"] == ["46"]


def test_amount_thousand_separator_and_decimal():
    events = extract([_mat("X-01-001", "2024年5月12日，收到转账1,234,567.89元。")])
    assert events[0]["amounts"] == ["1234567.89"]


def test_malformed_and_oversized_amounts_are_not_normalized():
    oversized = "9" * 129
    events = extract(
        [
            _mat(
                "X-01-001",
                f"2024年5月12日转账1,23元。2024年5月13日转账{oversized}元。",
            )
        ]
    )
    assert all(event["amounts"] == [] for event in events)
    assert all(event["amount_status"] == "unparsed_amount" for event in events)
    assert events[0]["amount_omitted_count"] == 1


def test_mixed_valid_and_invalid_amounts_do_not_look_partially_complete():
    event = extract(
        [_mat("X-01-001", "2024年5月12日收到100元和格式错误的1,23元。")]
    )[0]
    assert event["amounts"] == []
    assert event["amount_status"] == "unparsed_amount"
    assert event["amount_omitted_count"] == 2


def test_amount_count_over_cap_is_explicitly_unparsed():
    amounts = "，".join(f"{index}元" for index in range(1, 66))
    event = extract([_mat("X-01-001", f"2024年5月12日记录金额{amounts}。")])[0]
    assert event["amounts"] == []
    assert event["amount_status"] == "too_many_amounts_unparsed"
    assert event["amount_omitted_count"] == 65


def test_relative_dates_are_not_inferred_from_unstructured_registry_claims():
    registry = {"facts": [{"fact_id": "f1", "claim": "2024年5月1日转账，次日入账"}]}
    events = extract([_mat("X-01-001", "2024年5月1日转账，次日入账。")], fact_registry=registry)
    assert [event["date"] for event in events] == ["2024-05-01"]
