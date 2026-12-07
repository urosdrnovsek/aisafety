"""Human titles for mechanisms, shared by every report."""

from __future__ import annotations

from collections import defaultdict

from unseen.core.models import Finding, ScanResult, Severity

_TITLES = {
    "hidden_attribute": "hidden text (Word's hidden-text setting)",
    "web_hidden": "hidden in web layout view only",
    "css_hidden": "hidden with CSS ({declaration})",
    "screen_reader_text": "screen-reader-only text",
    "white_on_white": "white text on a white background",
    "same_colour_as_background": "text the same colour as its background",
    "low_contrast": "text too faint to read",
    "faint_text": "faint text",
    "transparent_text": "fully transparent text",
    "tiny_font": "font size {size_pt:g}pt",
    "squeezed_text": "text squeezed to {scale_pct}% width",
    "condensed_text": "letters condensed on top of each other",
    "off_page": "text positioned off the page",
    "tag_smuggling": "hidden message in invisible Unicode tags",
    "variation_selector_smuggling": "hidden data in variation selectors",
    "text_reordering": "bidirectional text reordering",
    "invisible_characters": "invisible characters",
    "invisible_render_mode": "invisible PDF text (render mode {render_mode})",
    "ocr_text_layer": "OCR text layer on a scanned page",
    "hidden_layer": "text on a hidden PDF layer",
    "unreferenced_part": "header or footer part that no page uses",
    "alternate_content_mismatch": "fallback content that differs from the page",
    "actual_text_mismatch": "PDF ActualText that differs from the drawn text",
    "document_metadata": "document property: {property}",
    "custom_property": "custom document property: {property}",
    "comment": "comment",
    "alt_text": "image alt text",
    "tracked_deletion": "tracked deletion",
    "annotation": "PDF annotation or form field",
    "embedded_file": "embedded file",
    "header_footer": "header or footer",
}

SEVERITY_ORDER = (Severity.HIDDEN, Severity.SUSPICIOUS, Severity.NOTICE, Severity.INFO)


def title(finding: Finding) -> str:
    template = _TITLES.get(finding.mechanism, finding.mechanism.replace("_", " "))
    values: defaultdict[str, object] = defaultdict(lambda: "?")
    values.update(finding.evidence)
    try:
        return template.format_map(values)
    except (ValueError, IndexError):
        return template


def split_sections(result: ScanResult) -> tuple[list[Finding], list[Finding]]:
    """(hidden from the reader, read by extractors but not on the page), most severe first."""

    def key(f: Finding) -> tuple[int, int]:
        return (-int(f.severity), f.span.order)

    on_page = sorted((f for f in result.findings if not f.off_page), key=key)
    off_page = sorted((f for f in result.findings if f.off_page), key=key)
    return on_page, off_page


def counts(result: ScanResult) -> dict[str, int]:
    out = {s.name: 0 for s in SEVERITY_ORDER}
    for f in result.findings:
        out[f.severity.name] += 1
    return out
