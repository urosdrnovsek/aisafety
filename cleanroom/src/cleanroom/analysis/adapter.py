"""Unseen's ScanResult -> cleanroom's FileAnalysis. Runs inside a worker process.

The adapter decides the context of every piece of text, because that decides
how much a rule match there is worth:

  visible    on the page, readable by a person
  offpage    not on the page: comments, alt text, metadata, annotations
  concealed  hidden from a person at Unseen severity SUSPICIOUS (or NOTICE CSS hiding)
  hidden     hidden from a person at Unseen severity HIDDEN
  decoded    decoded from invisible Unicode tags or variation selectors

Unseen's base_severity is used, not its final severity: Unseen raises a
finding when its words look like an instruction, and cleanroom weighs the
words itself, so they must not count twice.
"""

from __future__ import annotations

import io
import zipfile
from pathlib import PurePosixPath
from typing import Any

from unseen import ScanResult, Severity, scan_bytes
from unseen.core.models import OFF_PAGE_KINDS
from unseen.core.text import is_invisible
from unseen.report.json_out import finding_to_dict

from cleanroom.analysis.injection.engine import Engine, TextUnit
from cleanroom.models import FileAnalysis

MAX_FINDING_TEXT = 2000

# Stricter than Unseen's own limits: a scanner of whole drives meets more hostile zips.
ZIP_MAX_ENTRIES = 500
ZIP_MAX_TOTAL = 200 * 1024 * 1024
ZIP_MAX_RATIO = 100

TEXT_EXTENSIONS = {".txt", ".md", ".markdown", ".html", ".htm", ".csv", ".json"}


def check_container(data: bytes) -> str | None:
    """Why a zip container is refused, or None. Checked before any parser sees it."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError, OSError):
        return None  # not a readable zip: Unseen reports that as a parse error
    infos = zf.infolist()
    if len(infos) > ZIP_MAX_ENTRIES:
        return f"zip container has {len(infos)} entries (limit {ZIP_MAX_ENTRIES})"
    total = 0
    for info in infos:
        name = info.filename
        if "\\" in name or name.startswith("/") or ".." in PurePosixPath(name).parts:
            return f"zip entry has an unsafe name: {name!r}"
        if len(name) > 1 and name[1] == ":":
            return f"zip entry has an absolute name: {name!r}"
        total += info.file_size
        if total > ZIP_MAX_TOTAL:
            return "zip container expands to more than 200 MB"
        if (
            info.file_size > 1024 * 1024
            and info.compress_size
            and info.file_size / info.compress_size > ZIP_MAX_RATIO
        ):
            return f"zip entry {name!r} is compressed more than {ZIP_MAX_RATIO}:1 (a zip bomb?)"
    return None


def format_mismatch(name: str, data: bytes) -> str | None:
    """A file whose content contradicts its extension, e.g. a .txt that is a zip."""
    ext = PurePosixPath(name).suffix.lower()
    head = data[:1024]
    is_zip = head.startswith(b"PK\x03\x04")
    is_pdf = b"%PDF-" in head
    if ext in TEXT_EXTENSIONS:
        if is_zip:
            return f"named {ext} but is a zip archive"
        if is_pdf:
            return f"named {ext} but is a PDF"
        if b"\x00" in head and not head.startswith((b"\xff\xfe", b"\xfe\xff")):
            return f"named {ext} but contains binary data"
    elif ext in (".docx", ".docm") and not is_zip:
        return f"named {ext} but is not a zip container"
    elif ext == ".pdf" and not is_pdf:
        return "named .pdf but has no PDF header"
    return None


def units(result: ScanResult) -> list[TextUnit]:
    kind: dict[int, str] = {}
    level: dict[int, Severity] = {}
    mechanism: dict[int, str] = {}
    locator: dict[int, str] = {}
    for f in result.findings:
        order = f.span.order
        kind.setdefault(order, f.span.kind)
        locator.setdefault(order, f.span.locator)
        if f.conceals and (order not in level or f.base_severity > level[order]):
            level[order] = f.base_severity
            mechanism[order] = f.mechanism

    def context_of(order: int) -> str:
        if kind.get(order) in OFF_PAGE_KINDS:
            return "offpage"
        sev = level.get(order)
        if sev is None:
            return "visible"
        return "hidden" if sev >= Severity.HIDDEN else "concealed"

    out: list[TextUnit] = []
    for block in result.blocks:
        runs: list[tuple[str, int, list[str]]] = []  # (context, first span order, texts)
        for seg in block.segments:
            if seg.visible or all(is_invisible(c) for c in seg.text):
                # Invisible characters inside visible text stay with it: the
                # normaliser removes them and notes where they broke up a word.
                ctx = "visible"
            else:
                ctx = context_of(seg.order)
            if runs and runs[-1][0] == ctx:
                runs[-1][2].append(seg.text)
            else:
                runs.append((ctx, seg.order, [seg.text]))
        for ctx, order, texts in runs:
            where = block.label if ctx == "visible" else locator.get(order, block.label)
            out.append(TextUnit("".join(texts), ctx, where, mechanism.get(order)))

    for f in result.findings:
        decoded = f.evidence.get("decoded")
        if isinstance(decoded, str) and decoded.strip():
            out.append(TextUnit(decoded, "decoded", f.span.locator, f.mechanism))
    return out


def _finding_dict(f: Any) -> dict[str, Any]:
    return finding_to_dict(f, max_excerpt=MAX_FINDING_TEXT)


def analyse(data: bytes, name: str, engine: Engine) -> FileAnalysis:
    """The worker's whole job for one file. Never raises for a bad file."""
    mismatch = format_mismatch(name, data)
    if data[:2] == b"PK":
        refused = check_container(data)
        if refused:
            return FileAnalysis(
                format="zip",
                findings=[],
                hits=[],
                errors=[f"refused: {refused}"],
                failed=True,
                refused=refused,
                format_mismatch=mismatch,
            )
    return analyse_result(scan_bytes(data, name), engine, mismatch)


def analyse_result(result: ScanResult, engine: Engine, mismatch: str | None = None) -> FileAnalysis:
    """Scoreable analysis for callers that also need the original text blocks."""
    hits = engine.scan(units(result)) if not result.failed else []
    refused = None
    if result.unsafe:
        refused = result.errors[0] if result.errors else "refused as unsafe by the parser"
    return FileAnalysis(
        format=result.format,
        findings=[_finding_dict(f) for f in result.findings],
        hits=hits,
        errors=list(result.errors),
        notes=list(result.notes),
        failed=result.failed,
        visible_chars=result.visible_chars,
        machine_chars=result.machine_chars,
        duration_ms=result.duration_ms,
        refused=refused,
        format_mismatch=mismatch,
    )
