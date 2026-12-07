"""Text whose colour is too close to its background to be seen."""

from __future__ import annotations

from collections.abc import Iterator

from unseen.core.models import Finding, Severity, TextSpan
from unseen.core.severity import contrast_severity
from unseen.detectors.base import DocumentContext, has_text
from unseen.style.colour import relative_luminance


class ContrastDetector:
    name = "contrast"
    description = "Text colour too close to the background colour (WCAG contrast ratio)."
    applies_to = ("docx", "pdf", "html")

    def inspect(self, span: TextSpan, ctx: DocumentContext) -> Iterator[Finding]:
        if not has_text(span.text):
            return
        alpha = span.meta.get("alpha")
        if isinstance(alpha, (int, float)) and alpha < 0.05:
            yield Finding(
                detector=self.name,
                mechanism="transparent_text",
                severity=Severity.HIDDEN,
                span=span,
                evidence={"opacity": alpha},
                explanation=f"The text is painted at {alpha:.0%} opacity, so nothing shows.",
                conceals=True,
            )
            return
        style = span.style
        if style is None or style.contrast_ratio is None:
            return
        ratio = style.contrast_ratio
        severity = contrast_severity(ratio, ctx.thresholds)
        if severity is None:
            return
        fg, bg = style.colour or "?", style.background or "?"
        if severity is Severity.HIDDEN:
            if bg != "?" and relative_luminance(bg) > 0.85:
                mechanism, what = "white_on_white", "light text on a light background"
            else:
                mechanism, what = (
                    "same_colour_as_background",
                    "text the same colour as its background",
                )
        elif severity is Severity.SUSPICIOUS:
            mechanism, what = "low_contrast", "text too faint for a person to read"
        else:
            mechanism, what = "faint_text", "faint text (watermarks often look like this)"
        explanation = f"{what[0].upper()}{what[1:]}: colour {fg} on {bg}, contrast {ratio:.2f}:1."
        conceals = severity >= Severity.SUSPICIOUS
        if span.meta.get("behind_picture") and severity > Severity.NOTICE:
            severity = Severity.NOTICE
            explanation += " A picture placed behind the text nearby may make it readable."
        if alpha is not None:
            explanation += f" Opacity {alpha:.0%}."
        yield Finding(
            detector=self.name,
            mechanism=mechanism,
            severity=severity,
            span=span,
            evidence={
                "colour": fg,
                "background": bg,
                "ratio": round(ratio, 2),
                **({"opacity": alpha} if alpha is not None else {}),
            },
            explanation=explanation,
            conceals=conceals and severity >= Severity.SUSPICIOUS,
        )
