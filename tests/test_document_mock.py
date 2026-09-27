"""文书生成 Mock 测试：锚点验证护栏（无据锚点剥离）+ 确定性组装。

注意：fixture 仅在 Mock 态生效——测试须摘掉 DEEPSEEK_API_KEY，
否则有 Key 时 llm.chat 走真实调用（曾因此打出 19 锚点的真模型结果）。
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, ".")
from app.documents.indictment import generate

MATS = json.loads(Path("data/cases/A/materials.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _force_mock(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("ZHIPU_API_KEY", raising=False)


def _fixture(paragraphs):
    # 约定：fixture 值直接给 dict（mock 侧统一 json.dumps，传字符串会双重编码）
    return {"document": {"paragraphs": paragraphs}}


def test_verified_anchor_kept_and_stripped_anchor_removed():
    # 引文1=真实原文（保留）；引文2=编造（剥离标记）
    paras = [
        {"kind": "basic_info", "text": "魏某，男。【待补：户籍】", "anchors": []},
        {
            "kind": "facts",
            "text": "魏某供述保证金[^A-03-001]基本用于还债。此外魏某自称曾担任高管[^A-99-999]。",
            "anchors": [
                {"material_id": "A-03-001", "quoted_text": "基本上都拿去还债了"},
                {"material_id": "A-99-999", "quoted_text": "材料里根本不存在的一句话"},
            ],
        },
    ]
    doc, meta = generate("A", "合同诈骗罪", "刑法第224条", MATS, fixture=_fixture(paras))
    assert meta["anchor_stats"]["total"] == 2
    assert meta["anchor_stats"]["verified"] == 1
    assert meta["anchor_stats"]["stripped"] == 1
    assert "[^A-99-999]" not in doc  # 无据标记剥离
    assert "[^A-03-001]" in doc  # 有据标记保留
    assert "材料里根本不存在的一句话" not in doc
    assert "引注明细" in doc and "第一百六十二条" in doc
    assert meta["prompt_version"] == "document-v0.1"


def test_evidence_section_groups_all_materials():
    doc, _ = generate(
        "A",
        "合同诈骗罪",
        "刑法第224条",
        MATS,
        fixture=_fixture([{"kind": "facts", "text": "x", "anchors": []}]),
    )
    assert "- 讯问笔录：" in doc
    assert "- 司法审计报告：" in doc


def test_blind_session_material_anchor_is_verified():
    material_id = "BLIND-abc123-1-1"
    materials = [
        {
            "material_id": material_id,
            "case_id": "BLIND",
            "doc_type": "讯问笔录",
            "title": "讯问笔录",
            "source_file": "data/cases/BLIND/sessions/abc123/01.docx",
            "page": 0,
            "seq": 1,
            "text": "我收到款项后转入个人账户。",
        }
    ]
    paras = [
        {
            "kind": "facts",
            "text": f"嫌疑人称款项转入个人账户[^{material_id}]",
            "anchors": [{"material_id": material_id, "quoted_text": "转入个人账户"}],
        }
    ]
    doc, meta = generate("BLIND", "合同诈骗罪", "刑法第224条", materials, fixture=_fixture(paras))
    assert meta["anchor_stats"] == {"total": 1, "verified": 1, "stripped": 0}
    assert f"[^{material_id}]" in doc
