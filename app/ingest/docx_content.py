"""读取 Word 的可见文字与图片，保留内容所在区域。"""

from __future__ import annotations

import io
import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from docx.oxml.ns import qn as word_qn
from PIL import Image


def qn(value: str) -> str:
    prefix, name = value.split(":")
    extra = {
        "mc": "http://schemas.openxmlformats.org/markup-compatibility/2006",
        "v": "urn:schemas-microsoft-com:vml",
    }
    return "{" + extra[prefix] + "}" + name if prefix in extra else word_qn(value)


@dataclass
class WordEntry:
    text: str
    meta: dict[str, Any]


def visible_children(element: Any) -> Iterator[Any]:
    for child in element:
        if child.tag == qn("mc:AlternateContent"):
            choices = [c for c in child if c.tag == qn("mc:Choice")]
            fallback = [c for c in child if c.tag == qn("mc:Fallback")]
            if choices or fallback:
                yield from visible_children((choices or fallback)[0])
        elif child.tag not in {qn("w:del"), qn("w:moveFrom")}:
            yield child


def paragraph_text(element: Any) -> str:
    def visit(node: Any) -> str:
        if node.tag == qn("w:txbxContent"):
            return ""
        if node.tag in {qn("w:t"), "{http://schemas.openxmlformats.org/officeDocument/2006/math}t"}:
            return node.text or ""
        if node.tag == qn("w:tab"):
            return "\t"
        if node.tag in {qn("w:br"), qn("w:cr")}:
            return "\n"
        if node.tag == qn("w:noBreakHyphen"):
            return "\u2011"
        if node.tag == qn("w:softHyphen"):
            return "\u00ad"
        return "".join(visit(c) for c in visible_children(node))

    return visit(element)


def visible_descendants(element: Any) -> Iterator[Any]:
    for child in visible_children(element):
        yield child
        yield from visible_descendants(child)


def structural_children(node: Any, tag: str) -> Iterator[Any]:
    for child in visible_children(node):
        if child.tag == qn(tag):
            yield child
        elif child.tag in {qn("w:sdt"), qn("w:sdtContent"), qn("w:customXml"), qn("w:ins")}:
            yield from structural_children(child, tag)


class WordReader:
    def __init__(self, document: Any):
        self.document = document
        self.deadline = time.monotonic() + 900
        self.images: dict[bytes, dict] = {}
        self.notes_seen: set[tuple[str, str]] = set()
        self.table_number = 0
        self.image_number = 0
        self.warnings: list[str] = []
        if any(
            node.tag == qn("w:object")
            or node.tag == "{http://schemas.openxmlformats.org/drawingml/2006/chart}chart"
            for node in document.element.iter()
        ):
            self.warnings.append("文档含嵌入附件或图表，已读取可见文字；请将附件单独上传并核对图表")

    def image_entries(self, node: Any, part: Any, region: str) -> Iterator[WordEntry]:
        import hashlib

        from .pdf import _PDFIUM_LOCK, MAX_OCR_PIXELS, PdfInputError, recognize_image_bytes

        # AlternateContent 的备用图形不能和主图重复读取。
        def images(element):
            if element.tag == qn("w:txbxContent"):
                return
            if element.tag == qn("a:blip"):
                reference = element.get(qn("r:embed"))
                if reference:
                    yield reference
            if element.tag == qn("v:imagedata"):
                reference = element.get(qn("r:id"))
                if reference:
                    yield reference
            for child in visible_children(element):
                yield from images(child)

        for reference in dict.fromkeys(images(node)):
            related = part.related_parts.get(reference)
            if related is None:
                raise PdfInputError("Word 中有无法读取的图片，请重新保存文件后上传")
            self.image_number += 1
            if self.image_number > 200:
                raise PdfInputError("Word 图片超过200张，请拆分文件后上传")
            blob = related.blob
            key = hashlib.sha256(blob).digest()
            if key not in self.images:
                try:
                    with Image.open(io.BytesIO(blob)) as image:
                        if image.width * image.height > MAX_OCR_PIXELS:
                            raise PdfInputError("Word 图片尺寸过大，请缩小图片后上传")
                        buffer = io.BytesIO()
                        image.convert("RGB").save(buffer, format="PNG")
                except PdfInputError:
                    raise
                except Exception as exc:
                    raise PdfInputError(
                        "Word 中的图片格式无法识别，请将文档另存为PDF后上传"
                    ) from exc
                remaining = self.deadline - time.monotonic()
                if remaining <= 0 or not _PDFIUM_LOCK.acquire(timeout=max(0.1, remaining)):
                    raise PdfInputError("Word 图片识别超时或繁忙，请拆分文件后重试")
                try:
                    self.images[key] = recognize_image_bytes(
                        buffer.getvalue(), remaining, "Word 图片"
                    )
                finally:
                    _PDFIUM_LOCK.release()
            result = self.images[key]
            for line in result["lines"]:
                if line["text"].strip():
                    yield WordEntry(
                        line["text"],
                        {
                            "source_region": region,
                            "word_image": self.image_number,
                            "text_origin": "ocr",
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

    def paragraph(self, node: Any, part: Any, region: str) -> Iterator[WordEntry]:
        text = paragraph_text(node)
        yield WordEntry(text, {"text_origin": "docx_text", "source_region": region})
        for textbox in (n for n in visible_descendants(node) if n.tag == qn("w:txbxContent")):
            # 只处理最外层文本框，嵌套部分由 walk 读取。
            if not any(a.tag == qn("w:txbxContent") for a in textbox.iterancestors()):
                yield from self.walk(textbox, part, "文本框")
        yield from self.image_entries(node, part, region)
        for tag, kind in [("footnoteReference", "脚注"), ("endnoteReference", "尾注")]:
            for reference in (n for n in visible_descendants(node) if n.tag == qn("w:" + tag)):
                note_id = reference.get(qn("w:id"))
                key = (kind, note_id)
                if key in self.notes_seen:
                    continue
                self.notes_seen.add(key)
                from lxml import etree

                for relation in self.document.part.rels.values():
                    if not relation.is_external and relation.reltype.endswith(
                        "/" + ("footnotes" if kind == "脚注" else "endnotes")
                    ):
                        notes = etree.fromstring(
                            relation.target_part.blob,
                            parser=etree.XMLParser(resolve_entities=False, no_network=True),
                        )
                        for note in notes:
                            if note.get(qn("w:id")) == note_id:
                                yield from self.walk(note, relation.target_part, kind)

    def table(self, node: Any, part: Any, region: str) -> Iterator[WordEntry]:
        self.table_number += 1
        table_id = self.table_number
        for row_number, row in enumerate(structural_children(node, "w:tr"), 1):
            cells = []
            extras = []
            for cell in structural_children(row, "w:tc"):
                values = list(self.walk(cell, part, region))
                cells.append(
                    "\n".join(
                        v.text
                        for v in values
                        if v.meta.get("source_region") == region
                        and "table_id" not in v.meta
                        and v.meta["text_origin"] == "docx_text"
                    )
                )
                extras.extend(
                    v
                    for v in values
                    if v.meta.get("source_region") != region
                    or "table_id" in v.meta
                    or v.meta["text_origin"] == "ocr"
                )
            if any(c.strip() for c in cells):
                yield WordEntry(
                    "\t".join(cells),
                    {
                        "text_origin": "docx_text",
                        "source_region": region,
                        "table_id": table_id,
                        "table_row": row_number,
                        "table_cells": cells,
                    },
                )
            yield from extras

    def walk(self, node: Any, part: Any, region: str) -> Iterator[WordEntry]:
        from .pdf import PdfInputError

        if time.monotonic() > self.deadline:
            raise PdfInputError("Word 解析超时，请拆分文件后上传")
        for child in visible_children(node):
            if child.tag == qn("w:p"):
                yield from self.paragraph(child, part, region)
            elif child.tag == qn("w:tbl"):
                yield from self.table(child, part, region)
            elif child.tag in {qn("w:sdt"), qn("w:sdtContent"), qn("w:customXml"), qn("w:ins")}:
                yield from self.walk(child, part, region)
            elif child.tag == qn("w:altChunk"):
                raise PdfInputError("Word含有未展开的导入内容，请在Word中重新保存为DOCX或PDF后上传")

    def entries(self) -> Iterator[WordEntry]:
        for entry in self.walk(self.document.element.body, self.document.part, "正文"):
            if self.warnings:
                entry.meta["parse_warnings"] = self.warnings.copy()
            yield entry
        seen = set()
        # 同一个页眉/页脚只读取一次；DOCX没有稳定分页，区域不能伪装成页码。
        for section in self.document.sections:
            for region in [
                "header",
                "first_page_header",
                "even_page_header",
                "footer",
                "first_page_footer",
                "even_page_footer",
            ]:
                container = getattr(section, region)
                if container.is_linked_to_previous:
                    continue
                part = container.part
                if part.partname in seen:
                    continue
                seen.add(part.partname)
                yield from self.walk(
                    container._element, part, "页眉" if "header" in region else "页脚"
                )
