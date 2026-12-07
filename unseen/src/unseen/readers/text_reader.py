"""Plain text: only the format-independent detectors apply."""

from __future__ import annotations

from collections.abc import Iterator

from unseen.core.models import KIND_TEXT, TextSpan
from unseen.detectors.base import DocumentContext
from unseen.readers.base import Source

MAX_TEXT_BYTES = 64 * 1024 * 1024


class TextReader:
    format: str = "text"
    extensions: tuple[str, ...] = (
        ".txt",
        ".md",
        ".markdown",
        ".rst",
        ".csv",
        ".tsv",
        ".json",
        ".log",
    )

    def can_read(self, src: Source, head: bytes) -> bool:
        if src.suffix not in self.extensions:
            return False
        return b"\x00" not in head or head.startswith((b"\xff\xfe", b"\xfe\xff"))

    def read(self, src: Source, ctx: DocumentContext) -> Iterator[TextSpan]:
        data = src.read_bytes(MAX_TEXT_BYTES)
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = data.decode("utf-16", errors="replace")
        else:
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                text = data.decode("latin-1")
                ctx.notes.append("not valid UTF-8: read as Latin-1")
        for n, line in enumerate(text.splitlines(), 1):
            if line:
                where = f"line {n}"
                yield TextSpan(
                    text=line,
                    source="text",
                    locator=where,
                    order=n,
                    meta={"kind": KIND_TEXT, "block": where},
                )
