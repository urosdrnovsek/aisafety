"""JSON output, schema 1. Consumed by cleanroom and CI: changing it is a breaking change.

See docs/json-schema.md for the documented contract.
"""

from __future__ import annotations

import json
from collections.abc import Sequence

from unseen import __version__
from unseen.core.models import Finding, ScanResult
from unseen.report.labels import counts, title

SCHEMA_VERSION = 1


def finding_to_dict(f: Finding, max_excerpt: int = 0) -> dict:
    text = f.span.text
    truncated = bool(max_excerpt) and len(text) > max_excerpt
    return {
        "detector": f.detector,
        "mechanism": f.mechanism,
        "title": title(f),
        "severity": f.severity.name,
        "severity_level": int(f.severity),
        "conceals": f.conceals,
        "off_page": f.off_page,
        "likely_injection": f.likely_injection,
        "matches": list(f.matches),
        "base_severity": f.base_severity.name,
        "explanation": f.explanation,
        "evidence": _jsonable(f.evidence),
        "location": {
            "source": f.span.source,
            "locator": f.span.locator,
            "kind": f.span.kind,
            "order": f.span.order,
        },
        "text": text[:max_excerpt] if truncated else text,
        "text_truncated": truncated,
    }


def result_to_dict(result: ScanResult, max_excerpt: int = 0) -> dict:
    worst = result.max_severity
    return {
        "path": result.path,
        "format": result.format,
        "failed": result.failed,
        "unsafe": result.unsafe,
        "errors": list(result.errors),
        "notes": list(result.notes),
        "max_severity": worst.name if worst is not None else None,
        "counts": counts(result),
        "visible_chars": result.visible_chars,
        "machine_chars": result.machine_chars,
        "hidden_chars": result.hidden_chars,
        "duration_ms": result.duration_ms,
        "findings": [finding_to_dict(f, max_excerpt) for f in result.findings],
    }


def to_document(results: Sequence[ScanResult], max_excerpt: int = 0) -> dict:
    return {
        "schema": SCHEMA_VERSION,
        "tool": "unseen",
        "version": __version__,
        "files": [result_to_dict(r, max_excerpt) for r in results],
    }


def render(results: Sequence[ScanResult], max_excerpt: int = 0) -> str:
    # ensure_ascii keeps every invisible character visible as a \\u escape.
    return json.dumps(to_document(results, max_excerpt), ensure_ascii=True, indent=2) + "\n"


def _jsonable(value: object) -> object:
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)
