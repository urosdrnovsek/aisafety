"""Content that is not part of the page: comments, alt text, deletions, attachments.

None of this is hidden in the adversarial sense, and most of it is good
practice (alt text above all). It is reported because extractors read it and
people do not, under its own heading, at INFO unless its words escalate it.
"""

from __future__ import annotations

from collections.abc import Iterator

from unseen.core.models import (
    KIND_ALT_TEXT,
    KIND_ANNOTATION,
    KIND_ATTACHMENT,
    KIND_COMMENT,
    KIND_DELETED,
    KIND_HEADER_FOOTER,
    Finding,
    Severity,
    TextSpan,
)
from unseen.detectors.base import DocumentContext, has_text

_RULES = {
    KIND_COMMENT: (
        "comment",
        Severity.INFO,
        "A reviewer comment: not printed, but read by extractors.",
    ),
    KIND_ALT_TEXT: (
        "alt_text",
        Severity.INFO,
        "Image alt text: an accessibility feature, not shown on the page, read by extractors.",
    ),
    KIND_DELETED: (
        "tracked_deletion",
        Severity.INFO,
        "Text deleted with track changes on: gone from the final document, still in the file.",
    ),
    KIND_ANNOTATION: (
        "annotation",
        Severity.INFO,
        "Annotation or form field text: shown only if you open it, read by extractors.",
    ),
    KIND_ATTACHMENT: (
        "embedded_file",
        Severity.NOTICE,
        "A file is attached inside this document. Its contents were not scanned.",
    ),
}


class AnnotationsDetector:
    name = "annotations"
    description = (
        "Comments, image alt text, tracked deletions, headers and footers, PDF annotations."
    )
    applies_to = ("*",)

    def __init__(self) -> None:
        self._header_footer: dict[str, list[TextSpan]] = {}

    def inspect(self, span: TextSpan, ctx: DocumentContext) -> Iterator[Finding]:
        if not has_text(span.text):
            return
        if span.kind == KIND_HEADER_FOOTER:
            if not span.meta.get("orphan_part"):  # the structure detector reports those
                self._header_footer.setdefault(span.source, []).append(span)
            return
        rule = _RULES.get(span.kind)
        if rule is None:
            return
        mechanism, severity, explanation = rule
        if span.kind == KIND_COMMENT and ctx.format == "html":
            explanation = "An HTML comment: not shown in the browser, read by some extractors."
        if span.meta.get("screen_reader"):
            mechanism = "screen_reader_text"
            explanation = (
                "Screen-reader-only text: an accessibility feature, clipped out of sight on "
                "screen, read by extractors."
            )
        evidence = {k: span.meta[k] for k in ("author", "subtype", "size") if span.meta.get(k)}
        yield Finding(
            detector=self.name,
            mechanism=mechanism,
            severity=severity,
            span=span,
            evidence=evidence,
            explanation=explanation,
            conceals=True,
        )

    def finish(self, ctx: DocumentContext) -> Iterator[Finding]:
        """One INFO finding per header or footer part, not one per run."""
        for source, spans in self._header_footer.items():
            text = " ".join(s.text.strip() for s in spans if s.text.strip())
            first = spans[0]
            summary = TextSpan(
                text=text,
                source=source,
                locator=source,
                order=first.order,
                meta={"kind": KIND_HEADER_FOOTER, "summary": True},
            )
            yield Finding(
                detector=self.name,
                mechanism="header_footer",
                severity=Severity.INFO,
                span=summary,
                evidence={"part": source, "runs": len(spans)},
                explanation="Header or footer text: on every page, easy to stop reading.",
            )
        self._header_footer = {}
