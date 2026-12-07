"""Document properties: read by many extractors, never shown on the page."""

from __future__ import annotations

from collections.abc import Iterator

from unseen.core.models import KIND_METADATA, Finding, Severity, TextSpan
from unseen.detectors.base import DocumentContext, has_text


class MetadataDetector:
    name = "metadata"
    description = (
        "Document properties: title, subject, keywords, custom properties, PDF /Info and XMP."
    )
    applies_to = ("*",)

    def inspect(self, span: TextSpan, ctx: DocumentContext) -> Iterator[Finding]:
        if span.kind != KIND_METADATA or not has_text(span.text):
            return
        prop = span.meta.get("property", "?")
        custom = bool(span.meta.get("custom"))
        yield Finding(
            detector=self.name,
            mechanism="custom_property" if custom else "document_metadata",
            severity=Severity.INFO,
            span=span,
            evidence={"property": prop},
            explanation=(
                f"Custom document property {prop!r}: not on the page, but read by extractors."
                if custom
                else f"Document property {prop!r}: not on the page, but read by extractors."
            ),
            conceals=True,
        )
