"""Hidden-text switches: Word's w:vanish and w:webHidden, and CSS display:none and friends."""

from __future__ import annotations

from collections.abc import Iterator

from unseen.core.models import Finding, Severity, TextSpan
from unseen.detectors.base import DocumentContext, has_text


class VanishDetector:
    name = "vanish"
    description = (
        "Word's hidden-text setting (w:vanish) and web-layout-only hiding; HTML hidden "
        "with display:none, visibility:hidden, the hidden attribute or a zero-size box."
    )
    applies_to = ("docx", "html")

    def inspect(self, span: TextSpan, ctx: DocumentContext) -> Iterator[Finding]:
        if not has_text(span.text):
            return
        if span.style is not None and span.style.vanish:
            yield Finding(
                detector=self.name,
                mechanism="hidden_attribute",
                severity=Severity.HIDDEN,
                span=span,
                evidence={"attribute": "w:vanish"},
                explanation="Word's hidden-text setting is on: the text is never shown or printed.",
                conceals=True,
            )
        elif span.meta.get("css_hidden"):
            reason = str(span.meta["css_hidden"])
            yield Finding(
                detector=self.name,
                mechanism="css_hidden",
                severity=Severity.NOTICE,
                span=span,
                evidence={"declaration": reason},
                explanation=(
                    f"Hidden with {reason}: not shown when the page loads. Menus, dialogs "
                    "and email preview text use this legitimately; instructions should not."
                ),
                conceals=True,
            )
        elif span.meta.get("web_hidden"):
            yield Finding(
                detector=self.name,
                mechanism="web_hidden",
                severity=Severity.NOTICE,
                span=span,
                evidence={"attribute": "w:webHidden"},
                explanation=(
                    "Hidden in Word's web layout view only; shown in normal and print views."
                ),
            )
