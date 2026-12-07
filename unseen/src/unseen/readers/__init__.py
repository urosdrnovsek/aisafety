"""Readers, tried in order. Each sniffs the file's bytes, not just its name."""

from __future__ import annotations

from unseen.readers.base import Reader
from unseen.readers.docx_reader import DocxReader
from unseen.readers.html_reader import HtmlReader
from unseen.readers.pdf_reader import PdfReader
from unseen.readers.text_reader import TextReader

READERS: tuple[Reader, ...] = (DocxReader(), PdfReader(), HtmlReader(), TextReader())

__all__ = ["READERS", "Reader"]
