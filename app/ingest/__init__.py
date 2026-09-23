"""app/ingest · 卷宗解析（P0-3）：docx → 契约 §1 段落级 Material。"""
from .parser import guess_doc_type, ingest_dir, materials_to_json, parse_docx

__all__ = ["parse_docx", "ingest_dir", "materials_to_json", "guess_doc_type"]
