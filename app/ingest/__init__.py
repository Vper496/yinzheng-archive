"""app/ingest · 卷宗解析（P0-3）：docx → 契约 §1 段落级 Material。"""

from .parser import guess_doc_type, ingest_dir, materials_to_json, parse_document, parse_docx
from .pdf import parse_pdf

__all__ = [
    "parse_docx",
    "parse_pdf",
    "parse_document",
    "ingest_dir",
    "materials_to_json",
    "guess_doc_type",
]
