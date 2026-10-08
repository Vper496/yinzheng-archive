"""非模板卷宗的结构覆盖、来源隔离、命名与失败检查。"""

from __future__ import annotations

import io

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from fastapi.testclient import TestClient
from openpyxl import Workbook
from PIL import Image

from app.agents.reconciler import check_evidence_integrity
from app.api.app import create_app
from app.ingest import parse_document, pdf


def save(document, path):
    document.save(path)
    return path


def add_control(document, text):
    sdt = OxmlElement("w:sdt")
    content = OxmlElement("w:sdtContent")
    p = OxmlElement("w:p")
    r = OxmlElement("w:r")
    t = OxmlElement("w:t")
    t.text = text
    r.append(t)
    p.append(r)
    content.append(p)
    sdt.append(content)
    document.element.body.insert(1, sdt)


def test_rename_does_not_disable_integrity_check(tmp_path):
    document = Document()
    document.add_heading("电子数据提取笔录", 1)
    document.add_paragraph("对手机微信电子数据进行提取。提取人：甲某。")
    for name in ["提取笔录.docx", "扫描001.docx", "任意合同.docx"]:
        mats = parse_document(save(document, tmp_path / name), "A", 1)
        assert all(m.doc_type == "提取笔录" for m in mats)
        assert len(check_evidence_integrity([m.model_dump(mode="json") for m in mats])) == 1


def test_clear_fields_work_without_document_heading(tmp_path):
    document = Document()
    document.add_paragraph("对手机微信电子数据进行提取。提取人：甲某。")
    mats = parse_document(save(document, tmp_path / "a.docx"), "A", 1)
    assert mats[0].doc_type == "提取笔录" and mats[0].meta["doc_type_basis"] == "正文明确字段"


def test_mentioning_contract_in_answer_is_not_a_title(tmp_path):
    document = Document()
    document.add_paragraph("答：我没有签订合同")
    assert parse_document(save(document, tmp_path / "a.docx"), "A", 1)[0].doc_type == "其他"


def test_combined_dossier_assigns_types_by_section_heading(tmp_path):
    document = Document()
    document.add_heading("询问笔录", 1)
    document.add_paragraph("问：何时转账？")
    document.add_heading("电子数据提取笔录", 1)
    document.add_paragraph("提取手机微信记录。")
    mats = parse_document(save(document, tmp_path / "扫描001.docx"), "A", 1)
    assert [m.doc_type for m in mats] == ["询问笔录", "询问笔录", "提取笔录", "提取笔录"]


def test_regions_nested_table_and_controls_are_not_lost(tmp_path):
    document = Document()
    document.add_paragraph("正文")
    document.sections[0].header.paragraphs[0].text = "页眉86000"
    document.sections[0].footer.paragraphs[0].text = "页脚20240305"
    add_control(document, "内容控件260000")
    table = document.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "外层"
    table.cell(0, 0).add_table(rows=1, cols=1).cell(0, 0).text = "内层79000"
    mats = parse_document(save(document, tmp_path / "a.docx"), "A", 1)
    text = "\n".join(m.text for m in mats)
    for marker in ["正文", "页眉86000", "页脚20240305", "内容控件260000", "内层79000"]:
        assert text.count(marker) == 1
    assert {m.meta["source_region"] for m in mats} == {"正文", "页眉", "页脚"}
    assert all(m.page == 0 for m in mats)


def test_hyperlink_text_and_textbox_are_read_once(tmp_path):
    document = Document()
    p = document.add_paragraph("正文")
    hyperlink = OxmlElement("w:hyperlink")
    r = OxmlElement("w:r")
    t = OxmlElement("w:t")
    t.text = "链接文字"
    r.append(t)
    hyperlink.append(r)
    p._p.append(hyperlink)
    run = OxmlElement("w:r")
    drawing = OxmlElement("w:drawing")
    textbox = OxmlElement("w:txbxContent")
    child = OxmlElement("w:p")
    r2 = OxmlElement("w:r")
    t2 = OxmlElement("w:t")
    t2.text = "文本框795000"
    r2.append(t2)
    child.append(r2)
    textbox.append(child)
    drawing.append(textbox)
    run.append(drawing)
    p._p.append(run)
    mats = parse_document(save(document, tmp_path / "a.docx"), "A", 1)
    assert [m.text for m in mats] == ["正文链接文字", "文本框795000"]
    assert mats[1].meta["source_region"] == "文本框"


def test_merged_table_cells_do_not_duplicate_text(tmp_path):
    document = Document()
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).merge(table.cell(0, 1)).text = "合并标题"
    table.cell(1, 0).text = "日期"
    table.cell(1, 1).text = "金额"
    mats = parse_document(save(document, tmp_path / "a.docx"), "A", 1)
    assert [m.text for m in mats] == ["合并标题", "日期\t金额"]


def test_word_image_uses_ocr_and_keeps_body_order(tmp_path, monkeypatch):
    result = {
        "engine": "rapidocr",
        "rotation": 0,
        "layout": "rows",
        "image_size": [200, 80],
        "lines": [
            {
                "text": "合成扫描79000元",
                "confidence": 0.75,
                "boxes": [[[0, 0], [190, 0], [190, 60], [0, 60]]],
            }
        ],
    }
    monkeypatch.setattr(pdf, "recognize_image_bytes", lambda *a: result)
    buffer = io.BytesIO()
    Image.new("RGB", (200, 80), "white").save(buffer, format="PNG")
    buffer.seek(0)
    document = Document()
    document.add_paragraph("之前")
    document.add_picture(buffer)
    document.add_paragraph("之后")
    mats = parse_document(save(document, tmp_path / "a.docx"), "A", 1)
    assert [m.text for m in mats] == ["之前", "合成扫描79000元", "之后"]
    assert mats[1].meta["text_origin"] == "ocr" and mats[1].meta["requires_original_check"]
    assert mats[1].meta["ocr_low_confidence"] and mats[1].page == 0


def test_txt_preserves_non_template_text_and_gb_encoding(tmp_path):
    path = tmp_path / "随意.txt"
    path.write_bytes("甲某收到79.5万元。\r\n乙某否认。".encode("gb18030"))
    assert (
        "".join(m.text for m in parse_document(path, "A", 1)) == "甲某收到79.5万元。\r\n乙某否认。"
    )


def test_xlsx_keeps_sheet_rows_and_formula_without_inventing_value(tmp_path):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "交易明细"
    sheet.append(["交易日期", "对方", "收入", "余额"])
    sheet.append(["2024/03/05", "甲某", 795000, "=C2"])
    path = tmp_path / "随意.xlsx"
    workbook.save(path)
    mats = parse_document(path, "A", 1)
    assert mats[1].text == "2024/03/05\t甲某\t795000\t=C2"
    assert mats[1].meta["sheet"] == "交易明细" and mats[1].meta["table_row"] == 2
    assert mats[1].meta["parse_warnings"]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("YINZHENG_DATA", str(tmp_path))
    monkeypatch.setenv("YINZHENG_RUNS_DB", str(tmp_path / "runs.sqlite3"))
    monkeypatch.setenv("YINZHENG_API_TOKEN", "test-admin-token")
    with TestClient(create_app()) as c:
        yield c


def test_unread_file_cannot_hide_in_mixed_upload(client, tmp_path):
    normal = Document()
    normal.add_paragraph("正常材料")
    empty = Document()
    payload = []
    for name, doc in [("正常.docx", normal), ("空白.docx", empty)]:
        buffer = io.BytesIO()
        doc.save(buffer)
        payload.append(("files", (name, buffer.getvalue())))
    response = client.post(
        "/api/v1/sessions", headers={"Authorization": "Bearer test-admin-token"}, files=payload
    )
    assert response.status_code == 422 and "空白.docx" in response.json()["detail"]
    assert list((tmp_path / "cases/BLIND/sessions").iterdir()) == []


def test_upload_reports_each_file_and_origin(client):
    response = client.post(
        "/api/v1/sessions",
        headers={"Authorization": "Bearer test-admin-token"},
        files=[
            ("files", ("扫描001.txt", "电子数据提取笔录\n提取手机微信记录。".encode())),
            ("files", ("说明.txt", "普通说明文字".encode())),
        ],
    )
    assert response.status_code == 200, response.text
    reports = response.json()["files"]
    assert len(reports) == 2 and all(r["character_count"] > 0 for r in reports)
    assert next(r for r in reports if r["filename"] == "扫描001.txt")["doc_types"] == ["提取笔录"]
    assert next(r for r in reports if r["filename"] == "说明.txt")["warnings"]


def test_type_correction_needs_session_token_and_preserves_text(client):
    headers = {"Authorization": "Bearer test-admin-token"}
    response = client.post(
        "/api/v1/sessions", headers=headers, files={"files": ("材料.txt", "原文86000元".encode())}
    )
    body = response.json()
    sid = body["session_id"]
    token = body["session_token"]
    req = {"filename": "材料.txt", "doc_type": "提取笔录"}
    assert (
        client.put(f"/api/v1/sessions/{sid}/file-type", headers=headers, json=req).status_code
        == 401
    )
    authenticated = headers | {"X-Session-Token": token}
    updated = client.put(f"/api/v1/sessions/{sid}/file-type", headers=authenticated, json=req)
    assert updated.status_code == 200 and updated.json()["file"]["doc_types"] == ["提取笔录"]
    material = client.get(
        "/api/v1/materials/" + body["materials"][0]["material_id"], headers=authenticated
    ).json()
    assert material["text"] == "原文86000元" and material["meta"]["doc_type_basis"] == "用户指定"
    assert (
        client.put(
            f"/api/v1/sessions/{sid}/file-type",
            headers=authenticated,
            json={"filename": "../不存在.txt", "doc_type": "合同"},
        ).status_code
        == 404
    )
    assert (
        client.put(
            f"/api/v1/sessions/{sid}/file-type",
            headers=authenticated,
            json={"filename": "材料.txt", "doc_type": "任意类型"},
        ).status_code
        == 422
    )


def test_referenced_footnote_text_is_read(tmp_path):
    from zipfile import ZIP_DEFLATED, ZipFile

    from lxml import etree

    doc = Document()
    paragraph = doc.add_paragraph("正文")
    run = OxmlElement("w:r")
    ref = OxmlElement("w:footnoteReference")
    ref.set(qn("w:id"), "1")
    run.append(ref)
    paragraph._p.append(run)
    path = save(doc, tmp_path / "note.docx")
    with ZipFile(path) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    relations = etree.fromstring(parts["word/_rels/document.xml.rels"])
    rel = etree.SubElement(
        relations, "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship"
    )
    rel.set("Id", "rIdFootnote")
    rel.set("Type", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/footnotes")
    rel.set("Target", "footnotes.xml")
    parts["word/_rels/document.xml.rels"] = etree.tostring(relations)
    types = etree.fromstring(parts["[Content_Types].xml"])
    override = etree.SubElement(
        types, "{http://schemas.openxmlformats.org/package/2006/content-types}Override"
    )
    override.set("PartName", "/word/footnotes.xml")
    override.set(
        "ContentType",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml",
    )
    parts["[Content_Types].xml"] = etree.tostring(types)
    parts["word/footnotes.xml"] = (
        '<w:footnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:footnote w:id="1"><w:p><w:r><w:t>脚注79000</w:t></w:r></w:p></w:footnote></w:footnotes>'
    ).encode()
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        for name, content in parts.items():
            archive.writestr(name, content)
    mats = parse_document(path, "A", 1)
    assert [m.text for m in mats] == ["正文", "脚注79000"]
    assert mats[1].meta["source_region"] == "脚注"


def test_long_single_paragraph_keeps_all_text_and_remains_reviewable(tmp_path):
    doc = Document()
    text = "甲某收到79.5万元。" * 2500
    doc.add_paragraph(text)
    mats = parse_document(save(doc, tmp_path / "随意.docx"), "A", 1)
    assert "".join(m.text for m in mats) == text
    assert all(len(m.text) <= 8000 for m in mats)
    assert [m.seq for m in mats] == list(range(1, len(mats) + 1))
    assert all(
        m.meta["source_text_span"][1] - m.meta["source_text_span"][0] == len(m.text) for m in mats
    )


def test_table_rows_wrapped_in_content_controls_are_read(tmp_path):
    doc = Document()
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "甲某"
    table.cell(0, 1).text = "795000元"
    row = table._tbl.tr_lst[0]
    table._tbl.remove(row)
    sdt = OxmlElement("w:sdt")
    content = OxmlElement("w:sdtContent")
    content.append(row)
    sdt.append(content)
    table._tbl.append(sdt)
    mats = parse_document(save(doc, tmp_path / "a.docx"), "A", 1)
    assert [m.text for m in mats] == ["甲某\t795000元"]


def test_unexpanded_imported_content_is_not_silently_skipped(tmp_path):
    doc = Document()
    doc.add_paragraph("可读正文")
    doc.element.body.insert(1, OxmlElement("w:altChunk"))
    with pytest.raises(pdf.PdfInputError, match="未展开"):
        parse_document(save(doc, tmp_path / "a.docx"), "A", 1)


def test_embedded_attachment_has_visible_warning(tmp_path):
    doc = Document()
    p = doc.add_paragraph("正文")
    run = OxmlElement("w:r")
    run.append(OxmlElement("w:object"))
    p._p.append(run)
    mats = parse_document(save(doc, tmp_path / "a.docx"), "A", 1)
    assert any("嵌入附件" in w for w in mats[0].meta["parse_warnings"])
