"""Package structure tricks: parts Word never displays, fallbacks that disagree."""

from __future__ import annotations

from collections.abc import Iterator

from unseen.core.models import Finding, Severity, TextSpan
from unseen.detectors.base import DocumentContext, has_text


class StructureDetector:
    name = "structure"
    description = (
        "Header parts nothing references; fallback content or PDF ActualText that says "
        "something other than what is displayed."
    )
    applies_to = ("docx", "pdf")

    def __init__(self) -> None:
        self._reported_parts: set[str] = set()

    def inspect(self, span: TextSpan, ctx: DocumentContext) -> Iterator[Finding]:
        if not has_text(span.text):
            return
        part = span.meta.get("orphan_part")
        if part:
            yield Finding(
                detector=self.name,
                mechanism="unreferenced_part",
                severity=Severity.SUSPICIOUS,
                span=span,
                evidence={"part": part},
                explanation=f"{part} is not used by any page, so Word never shows it, but tools "
                "that read every header file do.",
                conceals=True,
            )
        if span.meta.get("actual_text_mismatch"):
            yield Finding(
                detector=self.name,
                mechanism="actual_text_mismatch",
                severity=Severity.SUSPICIOUS,
                span=span,
                evidence={"drawn": span.meta.get("drawn", "")},
                explanation="The PDF draws one thing but tells text extractors (via /ActualText) "
                "that it says something else.",
                conceals=True,
            )
        if span.meta.get("alternate_fallback"):
            yield Finding(
                detector=self.name,
                mechanism="alternate_content_mismatch",
                severity=Severity.SUSPICIOUS,
                span=span,
                evidence={},
                explanation="Fallback content for older readers says something different from "
                "what Word displays.",
                conceals=True,
            )
