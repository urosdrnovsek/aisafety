"""unseen: reveal the text in a document that a language model reads but a human never sees.

from unseen import scan_file
result = scan_file("essay.docx")
for finding in result.findings:
    print(finding.severity.name, finding.explanation)
"""

from __future__ import annotations

__version__ = "0.2.0"

from unseen.core.models import (
    Block,
    EffectiveStyle,
    Finding,
    ScanResult,
    Segment,
    Severity,
    TextSpan,
)
from unseen.core.scanner import scan_bytes, scan_file
from unseen.core.severity import Thresholds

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
