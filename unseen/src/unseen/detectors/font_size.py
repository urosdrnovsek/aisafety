"""Text too small to read, or squeezed or condensed until it disappears."""

from __future__ import annotations

from collections.abc import Iterator

from unseen.core.models import Finding, Severity, TextSpan
from unseen.core.severity import size_severity
from unseen.detectors.base import DocumentContext, has_text


class FontSizeDetector:
    name = "font_size"
    description = "Text below a readable size, or horizontally squeezed or condensed to nothing."
    applies_to = ("docx", "pdf", "html")

    def inspect(self, span: TextSpan, ctx: DocumentContext) -> Iterator[Finding]:
        if not has_text(span.text) or span.style is None:
            return
        half_points = span.style.size_half_points
        if half_points is not None:
            severity = size_severity(half_points, ctx.thresholds)
            if severity is not None:
                pt = half_points / 2
                yield Finding(
                    detector=self.name,
                    mechanism="tiny_font",
                    severity=severity,
                    span=span,
                    evidence={"size_pt": pt},
                    explanation=f"Font size {pt:g}pt"
                    + (
                        " is too small for anyone to read."
                        if severity >= Severity.SUSPICIOUS
                        else " is fine print: readable, but easy to overlook."
                    ),
                    conceals=severity >= Severity.SUSPICIOUS,
                )

        scale = span.meta.get("scale_pct")
        if isinstance(scale, (int, float)) and scale <= 10:
            severity = Severity.HIDDEN if scale <= 5 else Severity.SUSPICIOUS
            yield Finding(
                detector=self.name,
                mechanism="squeezed_text",
                severity=severity,
                span=span,
                evidence={"scale_pct": scale},
                explanation=f"Characters are squeezed to {scale}% of their width: a thin line.",
                conceals=True,
            )

        spacing = span.meta.get("spacing_twips")
        if isinstance(spacing, (int, float)) and half_points:
            # Condensing by most of a character's width piles the letters on top of each other.
            char_twips = half_points * 10 * 0.5  # a typical glyph is about half an em wide
            if spacing <= -0.8 * char_twips:
                yield Finding(
                    detector=self.name,
                    mechanism="condensed_text",
                    severity=Severity.SUSPICIOUS,
                    span=span,
                    evidence={"spacing_pt": spacing / 20},
                    explanation=f"Character spacing is {spacing / 20:g}pt: the letters overlap "
                    "into an unreadable smudge.",
                    conceals=True,
                )
