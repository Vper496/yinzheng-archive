"""PDF 原文提取及本地扫描页 OCR；页码使用文件中的物理页序。"""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
from pypdf import PdfReader

from ..schemas import Material
from .parser import _extract_meta, guess_doc_type

MAX_PDF_PAGES = 200
MAX_PDF_TEXT_CHARS = 1_000_000
MAX_PDF_PAGE_STREAM_BYTES = 16 * 1024 * 1024
MAX_OCR_PIXELS = 20_000_000
PDF_PARSE_TIMEOUT_S = 900
_PDFIUM_LOCK = threading.Lock()  # PDFium 不支持同时从多个线程调用。


class PdfInputError(ValueError):
    """可直接向上传者展示的 PDF 错误，不包含文件正文或系统路径。"""


def _has_images(resources: Any, seen: set[int] | None = None) -> bool:
    seen = seen if seen is not None else set()
    if not resources:
        return False
    resources = resources.get_object()
    if id(resources) in seen:
        return False
    seen.add(id(resources))
    for reference in (
        resources.get("/XObject", {}).get_object().values() if resources.get("/XObject") else []
    ):
        obj = reference.get_object()
        if obj.get("/Subtype") == "/Image":
            return True
        if obj.get("/Subtype") == "/Form" and _has_images(obj.get("/Resources"), seen):
            return True
    return False


def _ocr_page(document: pdfium.PdfDocument, index: int, timeout: float) -> dict[str, Any]:
    page = document[index]
    try:
        width, height = page.get_size()
        scale = 2.5
        if width <= 0 or height <= 0 or width * height * scale**2 > MAX_OCR_PIXELS:
            raise PdfInputError(f"PDF 第 {index + 1} 页尺寸过大，无法识别；请缩小页面后重试")
        bitmap = page.render(scale=scale)
        try:
            with bitmap.to_pil() as image:
                buffer = io.BytesIO()
                image.save(buffer, format="PNG")
        finally:
            bitmap.close()
    finally:
        page.close()
    return recognize_image_bytes(buffer.getvalue(), timeout, f"PDF 第 {index + 1} 页")


def recognize_image_bytes(image_bytes: bytes, timeout: float, label: str) -> dict[str, Any]:
    try:
        environment = os.environ.copy()
        environment.update(OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1")
        result = subprocess.run(
            [sys.executable, "-m", "app.ingest.rapid_worker"],
            input=image_bytes,
            capture_output=True,
            timeout=min(45, timeout),
            cwd=Path(__file__).resolve().parents[2],
            env=environment,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            check=False,
        )
    except FileNotFoundError as exc:
        raise PdfInputError("扫描件识别程序无法启动，请联系管理员检查运行环境") from exc
    except subprocess.TimeoutExpired as exc:
        raise PdfInputError(f"{label}识别超时，请拆分文件后重试") from exc
    try:
        output = json.loads(result.stdout)
    except (ValueError, UnicodeDecodeError) as exc:
        raise PdfInputError("扫描件识别失败，请联系管理员检查 RapidOCR 运行环境") from exc
    if output.get("error") == "dependency_missing":
        raise PdfInputError("服务器未安装完整 RapidOCR 依赖，请联系管理员安装")
    if output.get("error") == "models_missing":
        raise PdfInputError("RapidOCR 模型未安装或校验失败，请联系管理员重新安装模型")
    if result.returncode or "error" in output or not isinstance(output.get("lines"), list):
        raise PdfInputError(f"{label}扫描识别失败，请检查扫描内容或联系管理员")
    return output


def parse_pdf(
    path: str | Path,
    case_id: str,
    doc_seq: int,
    doc_type: str | None = None,
    *,
    session_id: str | None = None,
) -> list[Material]:
    path = Path(path)
    if isinstance(doc_seq, bool) or not isinstance(doc_seq, int) or doc_seq < 1:
        raise ValueError("doc_seq 必须为从 1 开始的正整数")
    if case_id == "BLIND" and (
        not session_id or not re.fullmatch(r"[A-Za-z0-9]{6,32}", session_id)
    ):
        raise ValueError("BLIND 卷宗解析必须提供 6–32 位字母数字 session_id")
    deadline = time.monotonic() + PDF_PARSE_TIMEOUT_S
    try:
        reader = PdfReader(path)
    except Exception as exc:
        raise PdfInputError("PDF 无法打开，请检查文件是否损坏或是否误改了扩展名") from exc
    if reader.is_encrypted:
        raise PdfInputError("PDF 已加密，请解除密码保护后上传")
    if len(reader.pages) > MAX_PDF_PAGES:
        raise PdfInputError(f"PDF 超过 {MAX_PDF_PAGES} 页，请拆分后上传")
    explicit_type = doc_type
    doc_type = doc_type or guess_doc_type(path.name)
    prefix = f"BLIND-{session_id}-" if case_id == "BLIND" else f"{case_id}-"
    source = (
        f"data/cases/BLIND/sessions/{session_id}/{path.name}"
        if case_id == "BLIND"
        else f"data/cases/{case_id}/{path.name}"
    )
    materials: list[Material] = []
    text_chars = 0
    renderer = None
    renderer_locked = False
    try:
        for index, page in enumerate(reader.pages):
            if time.monotonic() >= deadline:
                raise PdfInputError("PDF 解析超时，请拆分文件后重试")
            contents = page.get_contents()
            if contents and len(contents.get_data()) > MAX_PDF_PAGE_STREAM_BYTES:
                raise PdfInputError(f"PDF 第 {index + 1} 页内容过大，请拆分或压缩后重试")
            text = page.extract_text() or ""
            has_images = _has_images(page.get("/Resources"))
            ocr = has_images or (not text.strip() and contents is not None)
            entries = [(paragraph, {}) for paragraph in text.splitlines(keepends=True)]
            if ocr:
                if renderer is None:
                    renderer_locked = _PDFIUM_LOCK.acquire(
                        timeout=max(0.1, deadline - time.monotonic())
                    )
                    if not renderer_locked:
                        raise PdfInputError("扫描件识别繁忙，请稍后重试或拆分文件")
                    renderer = pdfium.PdfDocument(path)
                result = _ocr_page(renderer, index, max(0.1, deadline - time.monotonic()))
                entries = [
                    (
                        line["text"],
                        {
                            "ocr_engine": result["engine"],
                            "ocr_confidence": line["confidence"],
                            "ocr_low_confidence": line["confidence"] < 0.8,
                            "ocr_boxes": line["boxes"],
                            "ocr_image_size": result["image_size"],
                            "ocr_rotation": result["rotation"],
                            "ocr_layout": result["layout"],
                        },
                    )
                    for line in result["lines"]
                    if line["text"].strip()
                ]
                if not entries:
                    raise PdfInputError(
                        f"PDF 第 {index + 1} 页未识别到文字，请确认扫描清晰或移除空白扫描页"
                    )
            text_chars += sum(len(paragraph) for paragraph, _ in entries)
            if text_chars > MAX_PDF_TEXT_CHARS:
                raise PdfInputError("PDF 文本超过 1,000,000 字符，请拆分后上传")
            # 保留提取器/OCR 返回的文字，不用模型补写或改写证据。
            for paragraph, ocr_meta in entries:
                if not paragraph.strip():
                    continue
                seq = len(materials) + 1
                meta = _extract_meta(paragraph, doc_type) or {}
                meta["text_origin"] = "ocr" if ocr else "pdf_text"
                if ocr:
                    meta["requires_original_check"] = True
                    meta.update(ocr_meta)
                materials.append(
                    Material(
                        material_id=f"{prefix}{doc_seq}-{seq}",
                        case_id=case_id,
                        doc_type=doc_type,
                        title=path.stem,
                        source_file=source,
                        page=index + 1,
                        seq=seq,
                        text=paragraph,
                        meta=meta,
                    )
                )
    finally:
        if renderer is not None:
            renderer.close()
        if renderer_locked:
            _PDFIUM_LOCK.release()
    if not materials:
        raise PdfInputError("PDF 没有可读取的文字，请检查文件内容")
    from .document_types import classify_materials

    return classify_materials(materials, path.name, explicit_type)
