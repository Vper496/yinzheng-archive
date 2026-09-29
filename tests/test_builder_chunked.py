"""分块抽取（map-reduce）测试：fixture 驱动，不调用付费模型。"""

import sys

import pytest

sys.path.insert(0, ".")
from app.agents.builder import _merge_findings, build_chunked
from app.schemas import Citation, Finding


@pytest.fixture(autouse=True)
def _force_mock(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("ZHIPU_API_KEY", raising=False)


def _mat(mid: str, text: str) -> dict:
    return {
        "material_id": mid,
        "case_id": "X",
        "doc_type": "讯问笔录",
        "title": mid,
        "source_file": f"data/cases/X/{mid}.docx",
        "page": 0,
        "seq": 1,
        "text": text,
    }


def test_chunked_merge_and_reduce():
    mats = [_mat(f"X-0{i}-001", f"材料{i}的内容。") for i in (1, 2, 3, 4, 5, 6)]
    rules = {
        "crime224": {
            "crime_name": "合同诈骗罪",
            "law_ref": "刑法第224条",
            "elements": [{"element_id": "elm1"}, {"element_id": "elm2"}],
        }
    }
    # 块1：产出2条（其中一条与块2重复同材料同类型）+ key_facts + coverage elm1=covered
    # 块2：产出1条重复 + coverage elm1=partial、elm2=covered
    fixture = {
        "chunks": [
            {
                "findings": [
                    {
                        "type": "conflict",
                        "statement": "块1发现供述与流水金额不一致且描述较长版本",
                        "severity": "high",
                        "rule_ref": "R-crime224-elm3",
                        "citations": [{"material_id": "X-01-001", "quoted_text": "材料1的内容"}],
                    },
                    {
                        "type": "procedure",
                        "statement": "块1程序问题",
                        "severity": "low",
                        "rule_ref": "R-crime224-elm1",
                        "citations": [{"material_id": "X-02-001", "quoted_text": "材料2的内容"}],
                    },
                ],
                "key_facts": [{"material_id": "X-01-001", "quoted_text": "材料1的内容。"}],
                "coverage": [
                    {
                        "element_id": "elm1",
                        "verdict": "covered",
                        "search_log_ids": [],
                        "linked_material_ids": ["X-01-001"],
                        "note": "",
                    }
                ],
            },
            {
                "findings": [
                    {
                        "type": "conflict",
                        "statement": "块1发现供述与流水金额不一致",  # 重复（短）
                        "severity": "high",
                        "rule_ref": "R-crime224-elm3",
                        "citations": [{"material_id": "X-01-001", "quoted_text": "材料1的内容"}],
                    },
                ],
                "key_facts": [{"material_id": "X-04-001", "quoted_text": "材料4的内容。"}],
                "coverage": [
                    {
                        "element_id": "elm1",
                        "verdict": "partial",
                        "search_log_ids": [],
                        "linked_material_ids": ["X-04-001"],
                        "note": "",
                    },
                    {
                        "element_id": "elm2",
                        "verdict": "covered",
                        "search_log_ids": [],
                        "linked_material_ids": ["X-06-001"],
                        "note": "",
                    },
                ],
            },
        ],
        "reduce": {
            "findings": [
                {
                    "type": "conflict",
                    "statement": "跨块时间矛盾：X-01 说 1 月到账，X-04 流水显示 2 月",
                    "severity": "high",
                    "rule_ref": "R-crime224-elm3",
                    "citations": [
                        {"material_id": "X-01-001", "quoted_text": "材料1的内容。"},
                        {"material_id": "X-04-001", "quoted_text": "材料4的内容。"},
                    ],
                },
            ],
            "coverage": [
                {
                    "element_id": "elm1",
                    "verdict": "partial",
                    "search_log_ids": ["L-2", "L-unknown"],
                    "linked_material_ids": ["X-05-001", "NOT-IN-VOLUME"],
                    "note": "全卷证据尚不足以完整满足该要件。",
                },
                {
                    "element_id": "elm2",
                    "verdict": "covered",
                    "search_log_ids": [],
                    "linked_material_ids": [],
                    "note": "规则要求证据均由 X-06-001 支持。",
                },
            ],
        },
    }
    # 合并：同族去重且跨材料版（reduce，引用两份材料）胜过单材料版
    # → 块1程序 + reduce跨块 = 2 条
    findings, coverage, events, meta = build_chunked(
        mats, rules, "crime224", "X", ["L-1", "L-2"], chunk_size=3, fixture=fixture
    )
    assert len(findings) == 2
    by_stmt = {f.statement for f in findings}
    assert any("跨块时间矛盾" in s for s in by_stmt)  # 跨材料版胜出
    assert "块1发现供述与流水金额不一致且描述较长版本" not in by_stmt  # 单材料版被吞并
    assert any("块1程序问题" in s for s in by_stmt)
    # reduce 给全卷状态；材料链接始终并入所有 map 块的有效结果。
    cv = {c["element_id"]: c for c in coverage}
    assert cv["elm1"]["verdict"] == "partial"
    assert cv["elm1"]["linked_material_ids"] == ["X-01-001", "X-04-001", "X-05-001"]
    assert cv["elm1"]["search_log_ids"] == ["L-2"]
    assert cv["elm2"]["verdict"] == "covered"
    assert cv["elm2"]["linked_material_ids"] == ["X-06-001"]
    assert "chunked" in meta["prompt_version"]


@pytest.mark.parametrize(
    ("other_verdict", "reduce_verdict", "expected"),
    [
        ("partial", "missing", "missing"),
        ("covered", "covered", "covered"),
    ],
)
def test_chunked_coverage_keeps_cross_chunk_evidence_and_active_crime(
    monkeypatch, other_verdict, reduce_verdict, expected
):
    from app.agents import builder

    mats = [_mat(f"C-0{i}-001", f"第{i}份材料记载日期和金额。") for i in range(1, 7)]
    rules = {
        "crime264": {
            "crime_name": "盗窃罪",
            "elements": [
                {
                    "element_id": "elm1",
                    "desc": "非法占有目的",
                    "required_evidence": [{"type": "言词证据", "desc": "相关供述"}],
                }
            ],
        }
    }
    fixture = {
        "chunks": [
            {
                "findings": [],
                "key_facts": [{"material_id": "C-01-001", "quoted_text": "1月记载。"}],
                "coverage": [
                    {
                        "element_id": "elm1",
                        "verdict": "missing",
                        "search_log_ids": ["L-1"],
                        "linked_material_ids": [],
                        "note": "本块未见。",
                    }
                ],
            },
            {
                "findings": [],
                "key_facts": [{"material_id": "C-04-001", "quoted_text": "4月记载。"}],
                "coverage": [
                    {
                        "element_id": "elm1",
                        "verdict": other_verdict,
                        "search_log_ids": ["L-2"],
                        "linked_material_ids": ["C-04-001", "NOT-IN-VOLUME"],
                        "note": "第二块观察。",
                    }
                ],
            },
        ],
        "reduce": {
            "findings": [],
            "coverage": [
                {
                    "element_id": "elm1",
                    "verdict": reduce_verdict,
                    "search_log_ids": ["L-1", "L-2"],
                    "linked_material_ids": [],
                    "note": (
                        "言词证据均由 C-04-001 支持。"
                        if reduce_verdict == "covered"
                        else "现有支持材料不足以完整满足要件。"
                    ),
                }
            ],
        },
    }
    prompts = []
    real_chat = builder.llm.chat

    def capture_chat(role, system, user, **kwargs):
        prompts.append((system, user))
        return real_chat(role, system, user, **kwargs)

    monkeypatch.setattr(builder.llm, "chat", capture_chat)
    _, coverage, _, _ = build_chunked(
        mats, rules, "crime264", "C", ["L-1", "L-2"], chunk_size=3, fixture=fixture
    )

    result = coverage[0]
    assert result["verdict"] == expected
    assert result["linked_material_ids"] == ["C-04-001"]
    assert result["search_log_ids"] == ["L-1", "L-2"]
    prompt_text = "\n".join(system + "\n" + user for system, user in prompts)
    assert "crime_id=crime264" in prompt_text
    assert "crime224" not in prompt_text


def test_merge_findings_keeps_distinct_questions_on_same_material():
    amount_issue = Finding(
        type="conflict",
        statement="流水中的到账金额与供述金额不一致",
        rule_ref="R-crime224-elm3",
        citations=[Citation(material_id="M1", quoted_text="到账金额为五万元")],
    )
    date_issue = Finding(
        type="conflict",
        statement="流水到账日期与合同约定付款日期不一致",
        rule_ref="R-crime224-elm3",
        citations=[Citation(material_id="M1", quoted_text="到账日期为三月十日")],
    )

    assert _merge_findings([amount_issue, date_issue]) == [amount_issue, date_issue]


def test_large_dossier_keeps_fourteen_maps_and_one_reduce(monkeypatch):
    from app.agents import builder

    mats = [_mat(f"L-0{i:2d}-001", f"第{i}份材料记载日期。") for i in range(1, 70)]
    fixture = {
        "chunks": [
            {
                "findings": [],
                "key_facts": [
                    {"material_id": mats[i * 5]["material_id"], "quoted_text": "日期记载。"}
                ],
                "coverage": [],
            }
            for i in range(14)
        ],
        "reduce": {"findings": [], "coverage": []},
    }
    calls = []
    real_chat = builder.llm.chat

    def count_calls(role, system, user, **kwargs):
        calls.append((role, system, user))
        return real_chat(role, system, user, **kwargs)

    monkeypatch.setattr(builder.llm, "chat", count_calls)
    _, _, _, meta = build_chunked(
        mats, {"crime264": {"elements": []}}, "crime264", "L", [], fixture=fixture
    )

    assert len(calls) == 15
    assert meta["model"] == "14map+1reduce"


def test_chunked_gap_is_decided_once_at_full_volume():
    mats = [_mat(f"G-0{i}-001", f"第{i}份原文。") for i in range(1, 7)]
    rules = {
        "crime264": {
            "elements": [
                {
                    "element_id": "elm1",
                    "desc": "主体",
                    "required_evidence": [
                        {"type": "身份材料", "desc": "户籍"},
                        {"type": "责任能力材料", "desc": "认定"},
                    ],
                }
            ]
        }
    }
    local_gap = {
        "type": "gap",
        "statement": "在已检索范围内未发现身份材料",
        "rule_ref": "R-crime264-elm1",
        "search_log_ids": [],
    }
    partial = {
        "element_id": "elm1",
        "verdict": "partial",
        "search_log_ids": ["L-1"],
        "linked_material_ids": ["G-01-001"],
        "note": "有部分材料",
    }
    fixture = {
        "chunks": [
            {
                "findings": [local_gap],
                "key_facts": [{"material_id": "G-01-001", "quoted_text": "第1份原文。"}],
                "coverage": [partial],
            },
            {"findings": [local_gap], "key_facts": [], "coverage": [partial]},
        ],
        "reduce": {"findings": [local_gap], "coverage": [partial]},
    }

    findings, coverage, _, _ = build_chunked(
        mats, rules, "crime264", "G", ["L-1"], chunk_size=3, fixture=fixture
    )

    assert len([finding for finding in findings if finding.type == "gap"]) == 1
    assert findings[0].search_log_ids == ["L:elm1"]
    assert coverage[0]["verdict"] == "partial"


def test_chunked_map_gap_fallback_is_bounded_by_required_types():
    mats = [_mat(f"G-0{i}-001", f"第{i}份原文。") for i in range(1, 7)]
    rules = {
        "crime264": {
            "elements": [
                {
                    "element_id": "elm1",
                    "required_evidence": [{"type": "A"}, {"type": "B"}],
                }
            ]
        }
    }
    gaps = [
        {
            "type": "gap",
            "statement": f"在已检索范围内未发现第{index}类材料",
            "rule_ref": "R-crime264-elm1",
        }
        for index in range(1, 4)
    ]
    coverage = [
        {
            "element_id": "elm1",
            "verdict": "missing",
            "search_log_ids": [],
            "linked_material_ids": [],
        }
    ]
    fixture = {
        "chunks": [
            {
                "findings": gaps,
                "key_facts": [{"material_id": "G-01-001", "quoted_text": "第1份原文。"}],
                "coverage": coverage,
            },
            {"findings": gaps, "key_facts": [], "coverage": coverage},
        ],
        "reduce": {"findings": [], "coverage": coverage},
    }

    findings, _, _, _ = build_chunked(
        mats, rules, "crime264", "G", ["L-1"], chunk_size=3, fixture=fixture
    )

    assert len([finding for finding in findings if finding.type == "gap"]) == 2


def test_merge_findings_no_overlap_keeps_both():
    a = Finding(
        type="conflict",
        statement="A",
        rule_ref="R-crime224-elm3",
        citations=[Citation(material_id="M1", quoted_text="x")],
    )
    b = Finding(
        type="conflict",
        statement="B",
        rule_ref="R-crime224-elm3",
        citations=[Citation(material_id="M2", quoted_text="y")],
    )
    assert len(_merge_findings([a, b])) == 2  # 材料不重叠 → 两条都留
