"""Compressed upload size must not bypass the DOCX expansion budget."""

from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from app.ingest import parser


def test_oversized_compressed_part_rejected_before_document_loading(tmp_path, monkeypatch):
    path = tmp_path / "材料.docx"
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", "x" * 200)
    monkeypatch.setattr(parser, "_MAX_DOCX_ENTRY_UNCOMPRESSED_BYTES", 100)

    def document_should_not_load(*args, **kwargs):
        raise AssertionError("archive budget must be checked before XML parsing")

    monkeypatch.setattr(parser, "Document", document_should_not_load)
    with pytest.raises(ValueError, match="docx_archive_part_budget_exceeded"):
        parser.parse_docx(path, "A", 1)


def test_total_expansion_budget_includes_all_parts(tmp_path, monkeypatch):
    path = tmp_path / "材料.docx"
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", "x" * 80)
        archive.writestr("word/media/image.bin", b"y" * 80)
    monkeypatch.setattr(parser, "_MAX_DOCX_UNCOMPRESSED_BYTES", 150)
    with pytest.raises(ValueError, match="docx_archive_total_budget_exceeded"):
        parser._check_docx_archive(path)
