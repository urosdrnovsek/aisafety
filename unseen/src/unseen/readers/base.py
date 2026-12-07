"""The Reader protocol, plus hardened zip and XML access for untrusted files."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path, PurePath, PurePosixPath
from typing import BinaryIO, Protocol

from lxml import etree

from unseen.core.errors import ParseError, UnsafeDocument
from unseen.core.models import TextSpan
from unseen.detectors.base import DocumentContext

MAX_ZIP_ENTRIES = 1000
MAX_ZIP_TOTAL = 200 * 1024 * 1024  # uncompressed bytes, whole archive
MAX_PART_SIZE = 64 * 1024 * 1024  # uncompressed bytes, one part
MAX_RATIO = 200  # compression ratio above which a large entry counts as a bomb


@dataclass(frozen=True)
class Source:
    """The document a reader reads: a file on disk, or bytes already in memory.

    Scanning bytes in memory lets a caller hash exactly the bytes it scans.
    """

    name: str
    path: Path | None = None
    data: bytes | None = None

    @property
    def suffix(self) -> str:
        return PurePath(self.name).suffix.lower()

    def open(self) -> BinaryIO:
        if self.data is not None:
            return io.BytesIO(self.data)
        assert self.path is not None
        return self.path.open("rb")

    def read_bytes(self, limit: int | None = None) -> bytes:
        if self.data is not None:
            return self.data if limit is None else self.data[:limit]
        with self.open() as fh:
            return fh.read() if limit is None else fh.read(limit)

    def size(self) -> int:
        if self.data is not None:
            return len(self.data)
        assert self.path is not None
        return self.path.stat().st_size


class Reader(Protocol):
    format: str
    extensions: tuple[str, ...]

    def can_read(self, src: Source, head: bytes) -> bool: ...

    def read(self, src: Source, ctx: DocumentContext) -> Iterator[TextSpan]: ...


class SafeZip:
    """A zip archive that refuses bombs, path tricks and oversized parts up front."""

    def __init__(self, fh: BinaryIO) -> None:
        try:
            self._zf = zipfile.ZipFile(fh)
        except (zipfile.BadZipFile, OSError) as exc:
            raise ParseError(f"not a valid zip container: {exc}") from exc
        infos = self._zf.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise UnsafeDocument(f"archive has {len(infos)} entries (limit {MAX_ZIP_ENTRIES})")
        total = 0
        self._names: dict[str, zipfile.ZipInfo] = {}
        for info in infos:
            name = info.filename
            parts = PurePosixPath(name.replace("\\", "/")).parts
            if name.startswith(("/", "\\")) or ".." in parts or (parts and ":" in parts[0]):
                raise UnsafeDocument(f"archive entry has an unsafe name: {name!r}")
            total += info.file_size
            if total > MAX_ZIP_TOTAL:
                raise UnsafeDocument("archive expands to more than 200 MB")
            if (
                info.file_size > 10 * 1024 * 1024
                and info.compress_size
                and info.file_size / info.compress_size > MAX_RATIO
            ):
                raise UnsafeDocument(f"entry {name!r} looks like a zip bomb")
            self._names[name] = info

    def __enter__(self) -> SafeZip:
        return self

    def __exit__(self, *exc: object) -> None:
        self._zf.close()

    def names(self) -> list[str]:
        return list(self._names)

    def has(self, name: str) -> bool:
        return name in self._names

    def read(self, name: str) -> bytes | None:
        info = self._names.get(name)
        if info is None:
            return None
        if info.file_size > MAX_PART_SIZE:
            raise UnsafeDocument(f"part {name!r} is larger than 64 MB")
        with self._zf.open(info) as fh:
            data = fh.read(MAX_PART_SIZE + 1)
        if len(data) > MAX_PART_SIZE:  # the header lied about the size
            raise UnsafeDocument(f"part {name!r} is larger than 64 MB")
        return data


def _parser() -> etree.XMLParser:
    return etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        huge_tree=False,
        load_dtd=False,
        dtd_validation=False,
        remove_comments=True,
        remove_pis=True,
    )


def parse_xml(data: bytes, name: str) -> etree._Element:
    """Parse one untrusted XML part. Office parts never carry a DTD, so refuse any."""
    head = data[:2048].lstrip()
    if b"<!DOCTYPE" in head or b"<!ENTITY" in head:
        raise UnsafeDocument(f"part {name!r} declares a DTD, which Office files never do")
    try:
        root = etree.fromstring(data, _parser())
    except etree.XMLSyntaxError as exc:
        raise ParseError(f"part {name!r} is not well-formed XML: {exc}") from exc
    if getattr(root.getroottree().docinfo, "doctype", ""):
        raise UnsafeDocument(f"part {name!r} declares a DTD, which Office files never do")
    return root
