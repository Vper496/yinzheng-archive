"""常见卷宗附件入口；转换结果不伪装成未转换的原文。"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from ..schemas import Material

SUPPORTED_SUFFIXES = {
    ".docx",
    ".pdf",
    ".doc",
    ".rtf",
    ".odt",
    ".txt",
    ".xlsx",
    ".xls",
    ".png",
    ".jpg",
    ".jpeg",
    ".bmp",
    ".tif",
    ".tiff",
    ".webp",
}
_CONVERSION_LOCK = threading.Lock()


def _materials(path, case_id, doc_seq, entries, session_id):
    from .document_types import classify_materials

    prefix = f"BLIND-{session_id}-" if case_id == "BLIND" else f"{case_id}-"
    source = (
        f"data/cases/BLIND/sessions/{session_id}/{path.name}"
        if case_id == "BLIND"
        else f"data/cases/{case_id}/{path.name}"
    )
    result = []
    chars = 0
    for text, page, meta in entries:
        if not text.strip():
            continue
        chars += len(text)
        if chars > 1_000_000:
            from .pdf import PdfInputError

            raise PdfInputError("文件文字超过1,000,000字符，请拆分后上传")
        seq = len(result) + 1
        result.append(
            Material(
                material_id=f"{prefix}{doc_seq}-{seq}",
                case_id=case_id,
                doc_type="其他",
                title=path.stem,
                source_file=source,
                page=page,
                seq=seq,
                text=text,
                meta=meta,
            )
        )
    return classify_materials(result, path.name)


def image_entries(path):
    from PIL import Image, ImageOps

    from .pdf import _PDFIUM_LOCK, MAX_OCR_PIXELS, PdfInputError, recognize_image_bytes

    deadline = time.monotonic() + 900
    try:
        image = Image.open(path)
    except Exception as exc:
        raise PdfInputError("图片无法打开，请检查是否损坏") from exc
    with image:
        if getattr(image, "n_frames", 1) > 200:
            raise PdfInputError("图片超过200页，请拆分后上传")
        for index in range(getattr(image, "n_frames", 1)):
            image.seek(index)
            if image.width * image.height > MAX_OCR_PIXELS:
                raise PdfInputError("图片尺寸过大，请缩小图片后上传")
            corrected = ImageOps.exif_transpose(image)
            buffer = io.BytesIO()
            corrected.convert("RGB").save(buffer, format="PNG")
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not _PDFIUM_LOCK.acquire(timeout=max(0.1, remaining)):
                raise PdfInputError("图片识别繁忙或超时，请拆分后重试")
            try:
                result = recognize_image_bytes(buffer.getvalue(), remaining, f"图片第{index + 1}页")
            finally:
                _PDFIUM_LOCK.release()
            if not result["lines"]:
                raise PdfInputError(f"图片第{index + 1}页未识别到文字，请换用清晰扫描件")
            for line in result["lines"]:
                yield (
                    line["text"],
                    index + 1,
                    {
                        "text_origin": "ocr",
                        "source_format": "image",
                        "requires_original_check": True,
                        "ocr_engine": result["engine"],
                        "ocr_confidence": line["confidence"],
                        "ocr_low_confidence": line["confidence"] < 0.8,
                        "ocr_boxes": line["boxes"],
                        "ocr_image_size": result["image_size"],
                        "ocr_rotation": result["rotation"],
                        "ocr_layout": result["layout"],
                    },
                )


def text_entries(path):
    from .pdf import PdfInputError

    blob = path.read_bytes()
    text = None
    for encoding in [
        "utf-8-sig",
        "utf-16" if blob.startswith((b"\xff\xfe", b"\xfe\xff")) else "gb18030",
    ]:
        try:
            text = blob.decode(encoding)
            break
        except UnicodeError:
            pass
    if text is None or "\x00" in text or any(ord(c) < 32 and c not in "\n\r\t" for c in text):
        raise PdfInputError("文本文件编码或内容无法读取，请另存为UTF-8文本后上传")
    for line in text.splitlines(keepends=True):
        yield line, 0, {"text_origin": "text", "source_format": "txt"}


def spreadsheet_entries(path):
    import datetime

    from .pdf import PdfInputError

    def value_text(value):
        if value is None:
            return ""
        if isinstance(value, (datetime.datetime, datetime.date)):
            return (
                value.isoformat(sep=" ")
                if isinstance(value, datetime.datetime)
                else value.isoformat()
            )
        return str(value)

    if path.suffix.lower() == ".xlsx":
        from .parser import _check_docx_archive

        _check_docx_archive(path)
        from openpyxl import load_workbook

        workbook = load_workbook(path, read_only=True, data_only=False, keep_links=False)
        try:
            if len(workbook.worksheets) > 200:
                raise PdfInputError("表格工作表超过200张，请拆分后上传")
            for sheet in workbook.worksheets:
                if sheet.max_row * sheet.max_column > 200_000:
                    raise PdfInputError("工作表单元格过多，请拆分或删除空白区域后上传")
                for row_number, row in enumerate(sheet.iter_rows(), 1):
                    cells = [value_text(c.value) for c in row]
                    formulas = any(c.data_type == "f" for c in row)
                    meta = {
                        "text_origin": "spreadsheet",
                        "source_format": "xlsx",
                        "source_region": "工作表",
                        "sheet": sheet.title,
                        "table_row": row_number,
                        "table_cells": cells,
                    }
                    if formulas:
                        meta["parse_warnings"] = ["本行包含公式，保留公式原文；请核对计算结果"]
                    yield "\t".join(cells), 0, meta
        finally:
            workbook.close()
    else:
        import xlrd

        workbook = xlrd.open_workbook(path, on_demand=True)
        try:
            if workbook.nsheets > 200:
                raise PdfInputError("表格工作表超过200张，请拆分后上传")
            for sheet in workbook.sheets():
                if sheet.nrows * sheet.ncols > 200_000:
                    raise PdfInputError("工作表单元格过多，请拆分后上传")
                for i in range(sheet.nrows):
                    cells = []
                    for cell in sheet.row(i):
                        value = cell.value
                        if cell.ctype == xlrd.XL_CELL_DATE:
                            value = xlrd.xldate_as_datetime(value, workbook.datemode)
                        if cell.ctype == xlrd.XL_CELL_NUMBER and float(value).is_integer():
                            value = int(value)
                        cells.append(value_text(value))
                    yield (
                        "\t".join(cells),
                        0,
                        {
                            "text_origin": "spreadsheet",
                            "source_format": "xls",
                            "source_region": "工作表",
                            "sheet": sheet.name,
                            "table_row": i + 1,
                            "table_cells": cells,
                        },
                    )
        finally:
            workbook.release_resources()


def convert_word(path, case_id, doc_seq, session_id):
    from .parser import parse_docx
    from .pdf import PdfInputError

    executable = (
        os.getenv("YINZHENG_LIBREOFFICE") or shutil.which("libreoffice") or shutil.which("soffice")
    )
    if not executable:
        raise PdfInputError("服务器未安装旧版Word转换程序，请联系管理员；也可先另存为DOCX或PDF上传")
    if not _CONVERSION_LOCK.acquire(timeout=60):
        raise PdfInputError("文档转换繁忙，请稍后重试")
    try:
        with tempfile.TemporaryDirectory(prefix="yinzheng-word-") as temporary:
            folder = Path(temporary)
            profile = folder / "profile"
            profile.mkdir()
            # 临时配置禁止宏和自动更新外部链接，不复用任何用户配置。
            (profile / "user").mkdir()
            (profile / "user/registrymodifications.xcu").write_text(
                '<?xml version="1.0"?><oor:items xmlns:oor="http://openoffice.org/2001/registry">'
                '<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item>'
                '<item oor:path="/org.openoffice.Office.Writer/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>0</value></prop></item></oor:items>',
                encoding="utf-8",
            )
            try:
                result = subprocess.run(
                    [
                        executable,
                        "-env:UserInstallation=" + profile.as_uri(),
                        "--headless",
                        "--nologo",
                        "--nodefault",
                        "--nofirststartwizard",
                        "--convert-to",
                        "docx",
                        "--outdir",
                        str(folder),
                        str(path.resolve()),
                    ],
                    capture_output=True,
                    timeout=60,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
            except subprocess.TimeoutExpired as exc:
                raise PdfInputError("文档转换超时，请另存为DOCX或PDF后上传") from exc
            converted = folder / (path.stem + ".docx")
            if result.returncode or not converted.is_file():
                raise PdfInputError("文档无法转换，请检查是否加密、损坏或扩展名不正确")
            materials = parse_docx(converted, case_id, doc_seq, session_id=session_id)
            for m in materials:
                m.source_file = m.source_file.rsplit("/", 1)[0] + "/" + path.name
                m.meta = (m.meta or {}) | {
                    "converted_from": path.suffix.lower(),
                    "original_filename": path.name,
                    "requires_original_check": True,
                }
            return materials
    finally:
        _CONVERSION_LOCK.release()


def parse_extra(path, case_id, doc_seq, session_id):
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in {".doc", ".rtf", ".odt"}:
        return convert_word(path, case_id, doc_seq, session_id)
    entries = (
        text_entries(path)
        if suffix == ".txt"
        else spreadsheet_entries(path)
        if suffix in {".xls", ".xlsx"}
        else image_entries(path)
    )
    return _materials(path, case_id, doc_seq, entries, session_id)


def file_report(name: str, materials: list[Material]) -> dict[str, Any]:
    warnings = list(
        dict.fromkeys(w for m in materials for w in (m.meta or {}).get("parse_warnings", []))
    )
    if any((m.meta or {}).get("requires_original_check") for m in materials):
        warnings.append("包含扫描识别或格式转换的文字，请对照原件核对")
    return {
        "filename": name,
        "material_count": len(materials),
        "character_count": sum(len(m.text) for m in materials),
        "pages": sorted({m.page for m in materials if m.page}),
        "doc_types": list(dict.fromkeys(m.doc_type for m in materials)),
        "regions": list(
            dict.fromkeys((m.meta or {}).get("source_region", "正文") for m in materials)
        ),
        "ocr": any((m.meta or {}).get("text_origin") == "ocr" for m in materials),
        "warnings": warnings,
    }
