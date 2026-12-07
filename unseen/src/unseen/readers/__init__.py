"""Readers, tried in order. Each sniffs the file's bytes, not just its name."""

from __future__ import annotations

from unseen.readers.base import Reader
from unseen.readers.docx_reader import DocxReader
from unseen.readers.pdf_reader import PdfReader
from unseen.readers.text_reader import TextReader

READERS: tuple[Reader, ...] = (DocxReader(), PdfReader(), TextReader())

__all__ = ["READERS", "Reader"]
