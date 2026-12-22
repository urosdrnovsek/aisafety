"""scan_file(): one file in, one ScanResult out, never an exception."""

from __future__ import annotations

import os
import time
from collections.abc import Iterable
from pathlib import Path

from unseen.core import registry
from unseen.core.errors import UnsafeDocument, UnseenError, UnsupportedFormat
from unseen.core.models import Block, Finding, ScanResult, Segment, TextSpan
from unseen.core.severity import DEFAULT_THRESHOLDS, Thresholds, escalate
from unseen.core.text import is_invisible
from unseen.detectors.base import DocumentContext
from unseen.readers import READERS
from unseen.readers.base import Reader, Source

MAX_FILE_SIZE = 512 * 1024 * 1024


def _pick_reader(src: Source) -> Reader:
    head = src.read_bytes(4096)
    for reader in READERS:
        if reader.can_read(src, head):
            return reader
    raise UnsupportedFormat(f"not a supported document type ({src.suffix or 'no extension'})")


def scan_file(
    path: str | os.PathLike[str],
    *,
    disable: Iterable[str] = (),
    thresholds: Thresholds = DEFAULT_THRESHOLDS,
) -> ScanResult:
    """Scan one document. Parse failures become result.errors; this never raises for a bad file.

    It does raise ValueError for a bad argument (an unknown detector name in
    disable), because that is a programming error, not a property of the file.
    """
    p = Path(path)
    return _scan(Source(name=str(path), path=p), str(path), disable, thresholds)


def scan_bytes(
    data: bytes,
    name: str = "<bytes>",
    *,
    suffix: str | None = None,
    disable: Iterable[str] = (),
    thresholds: Thresholds = DEFAULT_THRESHOLDS,
) -> ScanResult:
    """Scan a document held in memory, without writing it anywhere.

    The format is sniffed from the content; name (or suffix) only matters for
    plain-text files, which are recognised by extension.
    """
    sniff_name = name + suffix if suffix else name
    return _scan(Source(name=sniff_name, data=bytes(data)), name, disable, thresholds)


def _scan(src: Source, display: str, disable: Iterable[str], thresholds: Thresholds) -> ScanResult:
    started = time.perf_counter()
    disabled = list(disable)
    registry.build("*", disabled)  # validate names before touching the file

    result = ScanResult(
        path=display,
        format="unknown",
        findings=[],
        visible_chars=0,
        machine_chars=0,
        errors=[],
        duration_ms=0,
    )
    try:
        if src.path is not None and not src.path.is_file():
            raise UnseenError("no such file" if not src.path.exists() else "not a regular file")
        if src.size() > MAX_FILE_SIZE:
            raise UnseenError("file is larger than 512 MB")
        reader = _pick_reader(src)
    except (UnseenError, OSError) as exc:
        result.errors.append(str(exc))
        result.failed = True
        result.duration_ms = _ms(started)
        return result

    result.format = reader.format
    ctx = DocumentContext(path=display, format=reader.format, thresholds=thresholds)
    detectors = registry.build(reader.format, disabled)
    findings: list[Finding] = []

    def run(detector_name: str, produce: Iterable[Finding]) -> None:
        try:
            findings.extend(produce)
        except Exception as exc:  # a detector bug must not lose the rest of the scan
            result.errors.append(f"detector {detector_name} failed: {type(exc).__name__}: {exc}")

    try:
        for span in reader.read(src, ctx):
            ctx.spans.append(span)
            for det in detectors:
                run(det.name, det.inspect(span, ctx))
    except UnsafeDocument as exc:
        result.errors.append(str(exc))
        result.unsafe = True
    except UnseenError as exc:
        result.errors.append(str(exc))
    except RecursionError:
        result.errors.append("document structure is nested too deeply to read")
    except Exception as exc:  # malformed input must never crash a batch run
        result.errors.append(f"could not read the file: {type(exc).__name__}: {exc}")

    for det in detectors:
        finish = getattr(det, "finish", None)
        if finish is not None:
            run(det.name, finish(ctx))

    if result.errors and not ctx.spans:
        result.failed = True

    result.findings = sorted(escalate(findings), key=lambda f: (f.span.order, -f.severity))
    result.notes = ctx.notes
    result.has_images = bool(ctx.info.get("has_images"))
    if reader.format == "pdf":
        result.image_pages = tuple(
            n for n, page in ctx.info.get("pages", {}).items() if page["image_coverage"] > 0
        )
    result.blocks = build_blocks(ctx.spans, result.findings)
    result.machine_chars = sum(len(s.text) for s in ctx.spans)
    result.visible_chars = sum(len(b.visible_text) for b in result.blocks)
    result.duration_ms = _ms(started)
    return result


def build_blocks(spans: list[TextSpan], findings: list[Finding]) -> list[Block]:
    """Derive both streams by filtering: concealed spans and invisible characters drop out."""
    concealed = {f.span.order for f in findings if f.conceals}
    # Invisible characters count as hidden only where the Unicode detector objected.
    # Emoji joiners, flag tags and RTL marks do real typographic work.
    flagged_unicode = {f.span.order for f in findings if f.detector == "unicode_invisible"}
    blocks: list[Block] = []
    index: dict[str, Block] = {}
    for span in spans:
        key = str(span.meta.get("block", span.locator))
        block = index.get(key)
        if block is None:
            block = Block(source=span.source, label=key, segments=[])
            index[key] = block
            blocks.append(block)
        if span.order in concealed:
            block.segments.append(Segment(span.text, False, span.order, span.kind))
            continue
        if span.order not in flagged_unicode:
            block.segments.append(Segment(span.text, True, span.order, span.kind))
            continue
        # Split into runs of visible and invisible characters.
        buf: list[str] = []
        buf_visible = True
        for ch in span.text:
            visible = not is_invisible(ch)
            if buf and visible != buf_visible:
                block.segments.append(Segment("".join(buf), buf_visible, span.order, span.kind))
                buf = []
            buf.append(ch)
            buf_visible = visible
        if buf:
            block.segments.append(Segment("".join(buf), buf_visible, span.order, span.kind))
    return blocks


def _ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)
