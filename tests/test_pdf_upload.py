"""合成 PDF 的文字/扫描解析、页码和上传失败隔离；不调用外部模型。"""

from __future__ import annotations

import importlib.util
import io
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from docx import Document
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.api.app import create_app
from app.ingest import ingest_dir, parse_document, pdf
from app.ingest.ocr_models import MODEL_HASHES, model_directory


def ocr_result(text: str) -> dict:
    return {
        "engine": "rapidocr",
        "rotation": 0,
        "layout": "rows",
        "image_size": [100, 100],
        "lines": [
            {"text": text, "confidence": 0.95, "boxes": [[[0, 0], [90, 0], [90, 20], [0, 20]]]}
        ]
        if text.strip()
        else [],
    }


def text_pdf(texts: list[str], *, encrypted: bool = False) -> bytes:
    writer = PdfWriter()
    for text in texts:
        page = writer.add_blank_page(width=400, height=200)
        if text:
            font = DictionaryObject(
                {
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                }
            )
            page[NameObject("/Resources")] = DictionaryObject(
                {
                    NameObject("/Font"): DictionaryObject(
                        {NameObject("/F1"): writer._add_object(font)}
                    )
                }
            )
            stream = DecodedStreamObject()
            stream.set_data(f"BT /F1 18 Tf 30 140 Td ({text}) Tj ET".encode("ascii"))
            page[NameObject("/Contents")] = writer._add_object(stream)
    if encrypted:
        writer.encrypt("password")
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def scan_pdf(text: str = "Synthetic case material 86000 yuan") -> bytes:
    with Image.new("RGB", (1400, 500), "white") as image:
        font_path = Path("C:/Windows/Fonts/msyh.ttc")
        font = (
            ImageFont.truetype(str(font_path), 52)
            if font_path.exists()
            else ImageFont.load_default(size=40)
        )
        ImageDraw.Draw(image).text((60, 150), text, font=font, fill="black")
        buffer = io.BytesIO()
        image.save(buffer, format="PDF", resolution=180)
    return buffer.getvalue()


def save(tmp_path: Path, data: bytes, name: str = "01_讯问笔录.pdf") -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def test_text_pdf_preserves_page_sequence_and_session(tmp_path):
    materials = parse_document(
        save(tmp_path, text_pdf(["First page", "", "Third page"])), "BLIND", 2, session_id="abc123"
    )
    assert [m.page for m in materials] == [1, 3]
    assert [m.seq for m in materials] == [1, 2]
    assert [m.material_id for m in materials] == ["BLIND-abc123-2-1", "BLIND-abc123-2-2"]
    assert materials[0].text.strip() == "First page"
    assert materials[0].meta["text_origin"] == "pdf_text"
    assert materials[0].source_file == "data/cases/BLIND/sessions/abc123/01_讯问笔录.pdf"
    assert materials[0].doc_type == "讯问笔录"


def test_scan_and_mixed_page_use_ocr(tmp_path, monkeypatch):
    writer = PdfWriter()
    from pypdf import PdfReader

    writer.append(PdfReader(io.BytesIO(text_pdf(["Text page"]))))
    writer.append(PdfReader(io.BytesIO(scan_pdf())))
    buffer = io.BytesIO()
    writer.write(buffer)
    monkeypatch.setattr(
        pdf, "_ocr_page", lambda doc, index, timeout: ocr_result("答：收到86000元。\n")
    )
    materials = pdf.parse_pdf(save(tmp_path, buffer.getvalue()), "A", 1)
    assert [m.page for m in materials] == [1, 2]
    assert materials[1].text == "答：收到86000元。\n"
    assert materials[1].meta["requires_original_check"] is True
    assert materials[1].meta["speaker"] == "答"
    assert materials[1].meta["amounts"] == ["86000元"]


@pytest.mark.parametrize(
    "data, message",
    [
        (b"not a pdf", "无法打开"),
        (text_pdf(["secret"], encrypted=True), "已加密"),
        (text_pdf([""]), "没有可读取"),
    ],
)
def test_invalid_pdf_is_explicit(tmp_path, data, message):
    with pytest.raises(pdf.PdfInputError, match=message):
        pdf.parse_pdf(save(tmp_path, data), "A", 1)


def test_limits(tmp_path, monkeypatch):
    path = save(tmp_path, text_pdf(["One", "Two"]))
    monkeypatch.setattr(pdf, "MAX_PDF_PAGES", 1)
    with pytest.raises(pdf.PdfInputError, match="超过 1 页"):
        pdf.parse_pdf(path, "A", 1)
    monkeypatch.setattr(pdf, "MAX_PDF_PAGES", 200)
    monkeypatch.setattr(pdf, "MAX_PDF_TEXT_CHARS", 2)
    with pytest.raises(pdf.PdfInputError, match="文本超过"):
        pdf.parse_pdf(path, "A", 1)


def test_ocr_empty_page_cannot_silently_disappear(tmp_path, monkeypatch):
    monkeypatch.setattr(pdf, "_ocr_page", lambda *args: ocr_result(" \n"))
    with pytest.raises(pdf.PdfInputError, match="第 1 页未识别到文字"):
        pdf.parse_pdf(save(tmp_path, scan_pdf()), "A", 1)


@pytest.mark.parametrize(
    "failure,message",
    [
        (FileNotFoundError(), "无法启动"),
        (subprocess.TimeoutExpired("rapidocr", 45), "识别超时"),
        (
            SimpleNamespace(
                returncode=2, stderr=b"sensitive error", stdout=b'{"error":"dependency_missing"}'
            ),
            "依赖",
        ),
        (
            SimpleNamespace(
                returncode=2, stderr=b"secret path", stdout=b'{"error":"models_missing"}'
            ),
            "模型",
        ),
        (SimpleNamespace(returncode=1, stderr=b"secret body", stdout=b"not json"), "运行环境"),
    ],
)
def test_ocr_dependency_errors(tmp_path, monkeypatch, failure, message):
    def run(*args, **kwargs):
        if isinstance(failure, Exception):
            raise failure
        return failure

    monkeypatch.setattr(pdf.subprocess, "run", run)
    with pytest.raises(pdf.PdfInputError, match=message):
        pdf.parse_pdf(save(tmp_path, scan_pdf()), "A", 1)


def test_directory_mixes_formats_in_stable_order(tmp_path):
    save(tmp_path, text_pdf(["PDF text"]), "02.PDF")
    doc = Document()
    doc.add_paragraph("DOCX text")
    doc.save(tmp_path / "01.docx")
    materials = ingest_dir(tmp_path, "A")
    assert [m.material_id for m in materials] == ["A-1-1", "A-2-1"]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("YINZHENG_DATA", str(tmp_path))
    monkeypatch.setenv(
        "YINZHENG_RULES",
        str(Path(__file__).resolve().parents[1] / "data/standards/element_rules.yaml"),
    )
    monkeypatch.setenv("YINZHENG_API_TOKEN", "test-admin-token")
    with TestClient(create_app()) as value:
        yield value


@pytest.mark.parametrize("endpoint", ["/api/v1/cases", "/api/v1/sessions"])
def test_api_mixed_upload(client, tmp_path, endpoint):
    doc = Document()
    doc.add_paragraph("合成 Word 材料")
    buffer = io.BytesIO()
    doc.save(buffer)
    response = client.post(
        endpoint,
        data={"case_id": "A"},
        headers={"Authorization": "Bearer test-admin-token"},
        files=[
            ("files", ("02.PDF", text_pdf(["PDF case material"]), "application/pdf")),
            ("files", ("01.docx", buffer.getvalue(), "application/octet-stream")),
        ],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    folder = (
        tmp_path / "cases/BLIND/sessions" / body["session_id"]
        if "session_id" in body
        else tmp_path / "cases/A"
    )
    materials = json.loads((folder / "materials.json").read_text(encoding="utf-8"))
    assert [m["page"] for m in materials] == [0, 1]
    assert (folder / "02.PDF").exists()
    assert body["materials"][1]["text_origin"] == "pdf_text"


def test_failed_scan_keeps_old_case_and_cleans_session(client, tmp_path, monkeypatch):
    folder = tmp_path / "cases/A"
    folder.mkdir(parents=True)
    (folder / "materials.json").write_text("[]", encoding="utf-8")
    monkeypatch.setattr(pdf, "_ocr_page", lambda *args: ocr_result(""))
    for endpoint in ["/api/v1/cases", "/api/v1/sessions"]:
        response = client.post(
            endpoint,
            data={"case_id": "A"},
            headers={"Authorization": "Bearer test-admin-token"},
            files={"files": ("scan.pdf", scan_pdf(), "application/pdf")},
        )
        assert response.status_code == 422
        assert "未识别到文字" in response.json()["detail"]
    assert (folder / "materials.json").read_text() == "[]"
    assert list(folder.iterdir()) == [folder / "materials.json"]
    assert list((tmp_path / "cases/BLIND/sessions").iterdir()) == []


def test_real_chinese_scan_ocr(tmp_path, client):
    if not importlib.util.find_spec("rapidocr") or not importlib.util.find_spec(
        "rapid_orientation"
    ):
        pytest.skip("RapidOCR dependencies are not installed")
    if not all((model_directory() / name).is_file() for name in MODEL_HASHES):
        pytest.skip("RapidOCR models are not installed")
    if not Path("C:/Windows/Fonts/msyh.ttc").exists():
        pytest.skip("Chinese fixture font is not installed")
    materials = pdf.parse_pdf(save(tmp_path, scan_pdf("合成卷宗 收到86000元")), "A", 1)
    text = "".join(m.text for m in materials).replace(" ", "")
    assert "合成卷宗" in text and "86000" in text, text
    assert all(m.page == 1 and m.meta["text_origin"] == "ocr" for m in materials)
    response = client.post(
        "/api/v1/sessions",
        headers={"Authorization": "Bearer test-admin-token"},
        files={"files": ("中文扫描卷宗.pdf", scan_pdf("合成卷宗 收到86000元"), "application/pdf")},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    preview = body["materials"][0]
    assert preview["page"] == 1 and preview["text_origin"] == "ocr"
    result = client.get(
        f"/api/v1/materials/{preview['material_id']}",
        headers={
            "Authorization": "Bearer test-admin-token",
            "X-Session-Token": body["session_token"],
        },
    )
    assert result.status_code == 200
    assert result.json()["meta"]["requires_original_check"] is True


@pytest.mark.parametrize(
    "quote,state",
    [
        ("Unique quoted fact", "verified"),
        ("Unique quoted, fact", "claim"),
        ("Unique quoted fast", "claim"),
    ],
)
def test_pdf_citation_uses_extracted_page(tmp_path, quote, state):
    from app.evidence.locator import Locator

    materials = pdf.parse_pdf(
        save(tmp_path, text_pdf(["First page", "Unique quoted fact"])), "A", 1
    )
    locator = Locator([m.model_dump(mode="json") for m in materials], run_id="pdf-test")
    citation = locator.locate(quote, prefer_material=materials[1].material_id)
    assert citation is not None and citation.state == state
    assert citation.locator["page"] == 2
