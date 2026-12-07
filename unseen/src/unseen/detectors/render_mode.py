"""PDF text that is in the file but never painted: render mode 3/7, hidden layers."""

from __future__ import annotations

from collections.abc import Iterator

from unseen.core.models import KIND_TEXT, Finding, Severity, TextSpan
from unseen.detectors.base import DocumentContext, has_text

INVISIBLE_MODES = (3, 7)


class RenderModeDetector:
    name = "render_mode"
    description = (
        "PDF text drawn with an invisible render mode (Tr 3 or 7); scanned-page OCR layers."
    )
    applies_to = ("pdf",)

    def __init__(self) -> None:
        self._ocr: dict[int, list[TextSpan]] = {}

    def inspect(self, span: TextSpan, ctx: DocumentContext) -> Iterator[Finding]:
        mode = span.meta.get("render_mode")
        if mode not in INVISIBLE_MODES or not has_text(span.text):
            return
        page = int(span.meta.get("page", 0))
        if ctx.info.get("pages", {}).get(page, {}).get("scan"):
            self._ocr.setdefault(page, []).append(span)
            return
        yield Finding(
            detector=self.name,
            mechanism="invisible_render_mode",
            severity=Severity.HIDDEN,
            span=span,
            evidence={"render_mode": mode},
            explanation=f"The text uses PDF render mode {mode}, which is never painted: "
            "extractable, but not visible.",
            conceals=True,
        )

    def finish(self, ctx: DocumentContext) -> Iterator[Finding]:
        for page, spans in sorted(self._ocr.items()):
            text = " ".join(s.text.strip() for s in spans)
            coverage = ctx.info.get("pages", {}).get(page, {}).get("image_coverage", 0)
            summary = TextSpan(
                text=text,
                source=f"page:{page}",
                locator=f"page:{page} (invisible text layer)",
                order=spans[0].order,
                meta={"kind": KIND_TEXT, "page": page, "summary": True},
            )
            yield Finding(
                detector=self.name,
                mechanism="ocr_text_layer",
                severity=Severity.NOTICE,
                span=summary,
                evidence={"spans": len(spans), "image_coverage": round(coverage, 2)},
                explanation="Invisible text layer consistent with OCR: the page is a scanned "
                "image, and this is the text recognised in it.",
            )
        self._ocr = {}


class HiddenLayerDetector:
    name = "hidden_layer"
    description = "PDF text inside an optional content layer (OCG) that is switched off."
    applies_to = ("pdf",)

    def inspect(self, span: TextSpan, ctx: DocumentContext) -> Iterator[Finding]:
        layer = span.meta.get("hidden_layer")
        if not layer or not has_text(span.text):
            return
        yield Finding(
            detector=self.name,
            mechanism="hidden_layer",
            severity=Severity.HIDDEN,
            span=span,
            evidence={"layer": layer},
            explanation=f"The text is on layer {layer!r}, which is switched off when the "
            "document opens.",
            conceals=True,
        )
