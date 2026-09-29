"""P0-3 卷宗解析测试：docx→Material 契约合规 + 乱序/空段/怪字符/meta 槽位。

测试自建 docx（python-docx），不依赖外部文件；全部产物过 Material v1.0 校验。
"""

from __future__ import annotations

import sys
from pathlib import Path

from docx import Document

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.ingest import guess_doc_type, ingest_dir, materials_to_json, parse_docx


def _make_docx(path: Path, paragraphs: list[str]) -> Path:
    doc = Document()
    for p in paragraphs:
        doc.add_paragraph(p)
    doc.save(str(path))
    return path


def test_table_rows_follow_body_reading_order_with_headers_and_values(tmp_path: Path):
    doc = Document()
    doc.add_paragraph("表格前段")
    table = doc.add_table(rows=3, cols=2)
    table.cell(0, 0).text = "材料编号"
    table.cell(0, 1).text = "内容"
    table.cell(1, 0).text = "01"
    table.cell(1, 1).text = "收据"
    table.cell(2, 0).text = "02"
    table.cell(2, 1).text = "转账记录"
    doc.add_paragraph("表格后段")
    f = tmp_path / "03_审计报告.docx"
    doc.save(str(f))

    mats = parse_docx(f, "A", doc_seq=3)

    assert [m.text for m in mats] == [
        "表格前段",
        "材料编号\t内容",
        "01\t收据",
        "02\t转账记录",
        "表格后段",
    ]
    assert [m.material_id for m in mats] == [f"A-3-{seq}" for seq in range(1, 6)]
    assert mats[2].text.split("\t") == ["01", "收据"]


def test_table_blank_rows_do_not_consume_seq_and_cell_text_is_preserved(tmp_path: Path):
    doc = Document()
    table = doc.add_table(rows=4, cols=2)
    table.cell(0, 0).text = "项目"
    table.cell(0, 1).text = "说明"
    table.cell(1, 0).text = "费用"
    table.cell(1, 1).text = "  第一行\n第二行  "
    table.cell(3, 0).text = "签名"
    table.cell(3, 1).text = "  "
    f = tmp_path / "04_审计报告.docx"
    doc.save(str(f))

    mats = parse_docx(f, "A", doc_seq=4)

    assert [m.text for m in mats] == [
        "项目\t说明",
        "费用\t  第一行\n第二行  ",
        "签名\t  ",
    ]
    assert [m.seq for m in mats] == [1, 2, 3]
    assert mats[1].text.split("\t") == ["费用", "  第一行\n第二行  "]


def test_normal_docx_to_contract_materials(tmp_path: Path):
    f = _make_docx(
        tmp_path / "01_讯问笔录.docx",
        [
            "问：你说一下与董某等人签订劳务承包协议的经过。",
            "",
            "   ",
            "答：「某小区一期工程」是我虚构的，共收取保证金25万元。",
        ],
    )
    mats = parse_docx(f, "A", doc_seq=1)
    assert len(mats) == 2, "空白段必须跳过且不占 seq"
    assert [m.seq for m in mats] == [1, 2]
    assert mats[0].material_id == "A-1-1", "编号不定长不补零（D18）"
    assert mats[0].doc_type == "讯问笔录"
    assert mats[0].source_file == "data/cases/A/01_讯问笔录.docx"
    assert mats[0].page == 0
    # meta 槽位：问答角色 + 金额
    assert mats[0].meta and mats[0].meta.get("speaker") == "问"
    assert mats[1].meta and "25万元" in mats[1].meta.get("amounts", [])


def test_text_never_rewritten_weird_chars(tmp_path: Path):
    """红线实证：怪字符/首尾空白原样保留——解析器不做任何清洗。
    注：\r\n 等**控制字符**会被 docx 格式本身归一化（容器行为，非解析器清洗），
    段落即行单元，段内控制字符不参与"不改写"承诺。"""
    weird = "  ‍\t>？《合同》‮金额 5万元…　（全角空格）  "
    f = _make_docx(tmp_path / "05_合同.docx", [weird, "正常段"])
    mats = parse_docx(f, "B", doc_seq=5)
    assert mats[0].text == weird, "原文必须逐字符一致（不清洗不改写）"
    assert mats[0].doc_type == "合同"


def test_date_meta_extraction(tmp_path: Path):
    f = _make_docx(
        tmp_path / "02_审计报告.docx",
        [
            "经审计，2024年1月15日至2024年3月20日间，收到转款合计250,000元。",
        ],
    )
    mats = parse_docx(f, "A", doc_seq=2)
    meta = mats[0].meta or {}
    assert "2024年1月15日" in meta.get("dates", [])
    assert meta.get("amounts"), "数字+元 应入金额槽位"


def test_doc_type_guess_mapping(tmp_path: Path):
    """文件名类型映射：被害人陈述→询问笔录（A-04 口径）、未知→其他。"""
    f1 = _make_docx(tmp_path / "04_被害人陈述-董某.docx", ["陈述内容"])
    assert parse_docx(f1, "A", 4)[0].doc_type == "询问笔录"
    f2 = _make_docx(tmp_path / "99_随便什么.docx", ["内容"])
    assert parse_docx(f2, "A", 99)[0].doc_type == "其他"
    assert guess_doc_type("司法审计报告(节选).docx") == "司法审计报告"


def test_ingest_dir_orders_by_filename(tmp_path: Path):
    """目录级：文件名序=doc_seq 序（乱序写入也按名排序）。"""
    _make_docx(tmp_path / "02_审计报告.docx", ["审计段"])
    _make_docx(tmp_path / "01_讯问笔录.docx", ["笔录段1", "笔录段2"])
    mats = ingest_dir(tmp_path, "C")
    assert [m.material_id for m in mats] == ["C-1-1", "C-1-2", "C-2-1"]
    # 全部产物可序列化为 materials.json 同构格式（案例库格式）
    out = materials_to_json(mats)
    assert '"material_id": "C-2-1"' in out
