"""Text positioned outside the visible page."""

from __future__ import annotations

from collections.abc import Iterator

from unseen.core.models import Finding, Severity, TextSpan
from unseen.detectors.base import DocumentContext, has_text


class OffPageDetector:
    name = "offpage"
    description = "Text placed outside the page: negative frame offsets, or beyond the PDF CropBox."
    applies_to = ("docx", "pdf")

    def inspect(self, span: TextSpan, ctx: DocumentContext) -> Iterator[Finding]:
        info = span.meta.get("offpage")
        if not info or not has_text(span.text):
            return
        how = info.get("how", "position")
        if how == "cropbox":
            explanation = "The text sits outside the page's visible area (CropBox)."
        elif how == "frame":
            explanation = "The text is in a frame positioned off the page."
        else:
            explanation = "The text is in a text box anchored off the page."
        yield Finding(
            detector=self.name,
            mechanism="off_page",
            severity=Severity.HIDDEN,
            span=span,
            evidence=dict(info),
            explanation=explanation,
            conceals=True,
        )
