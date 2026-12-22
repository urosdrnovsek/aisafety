"""One analysis at a time in the browser. Keep only the engine between calls."""

import gc
import io
import json
import zipfile
from dataclasses import asdict

from cleanroom.analysis.adapter import analyse_result, check_container, format_mismatch
from cleanroom.analysis.injection.engine import Engine, TextUnit, load_ruleset
from cleanroom.analysis.scoring import score_file
from cleanroom.config import Config
from cleanroom.models import STATUS_SCANNED
from pdfminer.psparser import PSKeywordTable, PSLiteralTable
from unseen.core.models import KIND_NOTE, KIND_TEXT, OFF_PAGE_KINDS
from unseen.core.scanner import scan_bytes

rules = load_ruleset()
engine = Engine(rules)
# PDF names are interned globally. Preserve the parser's identity-sensitive
# constants without carrying document-specific names to the next scan.
symbols = [(table, table.dict.copy()) for table in (PSKeywordTable, PSLiteralTable)]
MAX_PREVIEW = 6000
MAX_RUNS = 200


def compare_text(blocks):
    """Show a bounded preview, centred near the first concealed span if present."""
    readable = False
    anchor = None
    size = runs = 0
    for block in blocks:
        for seg in block.segments:
            if seg.kind in OFF_PAGE_KINDS:
                continue
            if seg.visible and seg.kind in (KIND_TEXT, KIND_NOTE) and not readable:
                readable = any(ch.isalnum() for ch in seg.text)
            if not seg.visible and anchor is None:
                anchor = (size, runs)
            size += len(seg.text)
            runs += 1

    # Limit both text and DOM nodes. Keep context before a late hidden span.
    offset, index = anchor or (0, 0)
    skip = max(0, offset - MAX_PREVIEW // 3) if size > MAX_PREVIEW else 0
    skip_runs = max(0, index - MAX_RUNS // 3) if runs > MAX_RUNS else 0
    rows = []
    remaining = MAX_PREVIEW
    count = 0
    for block in blocks:
        row = []
        for seg in block.segments:
            if seg.kind in OFF_PAGE_KINDS:
                continue
            if skip_runs > 0 or skip >= len(seg.text):
                skip_runs = max(0, skip_runs - 1)
                skip = max(0, skip - len(seg.text))
                continue
            text = seg.text[skip : skip + remaining]
            skip = 0
            remaining -= len(text)
            count += 1
            row.append([seg.visible, text])
            if not remaining or count >= MAX_RUNS:
                break
        if row:
            rows.append(row)
        if not remaining or count >= MAX_RUNS:
            break
    return (
        readable,
        anchor is not None,
        {"rows": rows, "truncated": size > MAX_PREVIEW or runs > MAX_RUNS},
    )


MAX_IMAGES = 12
MAX_PIXELS = 20_000_000


def dimensions(data):
    """Bound PNG/JPEG decoding before passing embedded Word media to the browser."""
    if data.startswith(b"\x89PNG\r\n\x1a\n") and data[12:16] == b"IHDR":
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    if data.startswith(b"\xff\xd8"):
        i = 2
        while i + 9 <= len(data) and data[i] == 255:
            marker = data[i + 1]
            if marker == 255:
                i += 1
                continue
            if marker in (0xC0, 0xC1, 0xC2):
                return int.from_bytes(data[i + 7 : i + 9], "big"), int.from_bytes(
                    data[i + 5 : i + 7], "big"
                )
            size = int.from_bytes(data[i + 2 : i + 4], "big")
            if size < 2 or marker == 0xDA:
                break
            i += 2 + size
    return 0, 0


async def recognise(data, raw, read, language):
    """Preserve native signals even when OCR skips an image or cannot initialise."""
    info = {"language": language, "total": 0, "items": [], "status": "unavailable"}
    if language == "off":
        info["status"] = "off"
        return info
    if not read:
        return info
    from pyodide.ffi import JsException, to_js

    archive = None
    try:
        if raw.format == "pdf":
            targets = raw.image_pages
        else:
            archive = zipfile.ZipFile(io.BytesIO(data))
            targets = [
                m
                for m in archive.infolist()
                if m.filename.startswith("word/media/") and not m.is_dir()
            ]
        info["total"] = len(targets)
        for pos, target in enumerate(targets[:MAX_IMAGES], 1):
            number = pos if archive else target
            label = f"Word image {pos}" if archive else f"PDF page {number}"
            item = {"where": label, "text": "", "confidence": 0}
            info["items"].append(item)
            image = None
            if archive:
                if target.file_size > 10_000_000:
                    continue
                content = archive.read(target)
                w, h = dimensions(content)
                if min(w, h) < 8 or max(w, h) > 16000 or w * h > MAX_PIXELS:
                    continue
                image = to_js(content)
            try:
                output = json.loads(
                    await read(number, pos, min(len(targets), MAX_IMAGES), image)
                )
            except (JsException, ValueError):
                item["failed"] = True
                continue
            text = output["text"]
            if any(ch.isalnum() for ch in text):
                item.update(
                    text=text[:12000],
                    confidence=output["confidence"],
                    truncated=len(text) > 12000,
                )
    except (OSError, ValueError, zipfile.BadZipFile, RuntimeError, NotImplementedError):
        return info
    finally:
        if archive:
            archive.close()
    if not any(item["text"] for item in info["items"]):
        info["status"] = "empty"
    elif len(targets) > MAX_IMAGES or any(
        item["confidence"] < 60 or not item["text"] or item.get("truncated")
        for item in info["items"]
    ):
        info["status"] = "partial"
    else:
        info["status"] = "read"
    return info


async def analyse_document(data, extension, read=None, language="off"):
    name = "document." + extension
    if format_mismatch(name, data) or (
        data.startswith(b"PK") and check_container(data)
    ):
        return {"rejected": "Scan failed. Check the file type or export a new copy."}
    raw = scan_bytes(data, name)
    if raw.failed or raw.errors or raw.unsafe:
        return {"rejected": "Scan failed. Check the format and remove any password."}
    result = analyse_result(raw, engine)
    readable, hidden, comparison = compare_text(raw.blocks)
    ocr = None
    if raw.has_images and raw.format in ("pdf", "docx"):
        ocr = await recognise(data, raw, read, language)
        # OCR is an estimate of visible text. Do not mark it as concealed just
        # because it was printed on a bitmap. Score each signature only once.
        result.hits.extend(
            engine.scan(
                [
                    TextUnit(i["text"], "visible", "OCR · " + i["where"])
                    for i in ocr["items"]
                    if i["text"]
                ]
            )
        )
    if ocr and ocr["status"] == "read" and not raw.notes:
        coverage = "ocr"
    elif ocr and any(i["text"] for i in ocr["items"]):
        coverage = "partial"
    elif not readable:
        coverage = "unreadable"
    elif raw.has_images or raw.notes:
        coverage = "partial"
    else:
        coverage = "complete"
    score = score_file(
        result,
        status=STATUS_SCANNED,
        rel_path=name,
        sha256="",
        cfg=Config(),
        ruleset=rules,
    )
    band = score.band
    # A missing body must never become a low-risk verdict. Keep real alerts,
    # including instructions present only in metadata or hidden text.
    if band == "CLEAN":
        if hidden or result.hits:
            band = "NOTICE"
        elif coverage == "ocr":
            band = "OCR"
        elif coverage == "unreadable":
            band = "UNREADABLE"
        elif coverage == "partial":
            band = "PARTIAL"
    findings = sorted(result.findings, key=lambda x: -x["severity_level"])
    return {
        "version": "1.2.0",
        "ocr": ocr,
        "coverage": coverage,
        "images": raw.has_images,
        "comparison": comparison,
        "concealed": hidden,
        "band": band,
        "score": None if band in ("UNREADABLE", "PARTIAL", "OCR") else score.score,
        "rules": rules.version,
        "format": result.format,
        "characters": result.machine_chars,
        "notes": [n[:500] for n in result.notes[:20]],
        "reasons": [asdict(c) for c in score.contributions],
        "hits": [asdict(h) for h in result.hits],
        "count": len(findings),
        "findings": [
            {
                "title": f["title"],
                "where": f["location"]["locator"],
                "description": f["explanation"][:500],
                "excerpt": f["text"][:350],
                "mechanism": f["mechanism"],
                "offPage": f["off_page"],
                "conceals": f["conceals"],
                "severity": f["severity"],
            }
            for f in findings[:100]
        ],
    }


async def scan(buffer, extension, read, language):
    try:
        return json.dumps(
            await analyse_document(bytes(buffer.to_py()), extension, read, language)
        )
    finally:
        for table, baseline in symbols:
            table.dict = baseline.copy()
        gc.collect()
