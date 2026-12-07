"""unseen: reveal the text in a document that a language model reads but a human never sees.

from unseen import scan_file
result = scan_file("essay.docx")
for finding in result.findings:
    print(finding.severity.name, finding.explanation)
"""

from __future__ import annotations

__version__ = "0.1.0"

from unseen.core.models import (
    Block,
    EffectiveStyle,
    Finding,
    ScanResult,
    Segment,
    Severity,
    TextSpan,
)
from unseen.core.scanner import scan_file
from unseen.core.severity import Thresholds


def scan_bytes(data: bytes, suffix: str = "") -> ScanResult:
    """Scan a document held in memory. It is written to a private temp file first."""
    import os
    import tempfile

    fd, name = tempfile.mkstemp(prefix="unseen-", suffix=suffix)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        result = scan_file(name)
        result.path = "<bytes>"
        return result
    finally:
        os.unlink(name)


__all__ = [
    "Block",
    "EffectiveStyle",
    "Finding",
    "ScanResult",
    "Segment",
    "Severity",
    "TextSpan",
    "Thresholds",
    "__version__",
    "scan_bytes",
    "scan_file",
]
