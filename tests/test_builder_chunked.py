"""分块抽取（map-reduce）测试：fixture 驱动，验证合并/去重/coverage 最差判定/reduce 引用。"""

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
    # 块2：产出1条重复 + coverage elm1=partial（最差判定应胜出）、elm2=covered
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
                        "linked_material_ids": [],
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
                        "linked_material_ids": [],
                        "note": "",
                    },
                    {
                        "element_id": "elm2",
                        "verdict": "covered",
                        "search_log_ids": [],
                        "linked_material_ids": [],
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
            ]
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
    # coverage 最差判定：elm1 partial（不是 covered）
    cv = {c["element_id"]: c["verdict"] for c in coverage}
    assert cv["elm1"] == "partial" and cv["elm2"] == "covered"
    assert "chunked" in meta["prompt_version"]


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
