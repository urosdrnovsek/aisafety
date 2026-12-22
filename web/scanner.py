"""One analysis at a time in the browser. Keep only the engine between calls."""

import gc
import json
from dataclasses import asdict

from cleanroom.analysis.adapter import analyse_result, check_container, format_mismatch
from cleanroom.analysis.injection.engine import Engine, load_ruleset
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


def analyse_document(data, extension):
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
    if not readable:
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
        elif not readable:
            band = "UNREADABLE"
        elif coverage == "partial":
            band = "PARTIAL"
    findings = sorted(result.findings, key=lambda x: -x["severity_level"])
    return {
        "version": "1.1.0",
        "coverage": coverage,
        "images": raw.has_images,
        "comparison": comparison,
        "concealed": hidden,
        "band": band,
        "score": None if band in ("UNREADABLE", "PARTIAL") else score.score,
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


def scan(buffer, extension):
    try:
        return json.dumps(analyse_document(bytes(buffer.to_py()), extension))
    finally:
        for table, baseline in symbols:
            table.dict = baseline.copy()
        gc.collect()
