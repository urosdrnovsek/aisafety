"""The data model shared by readers, detectors and reports.

Readers turn a file into TextSpans. Detectors turn TextSpans into Findings.
Reports present a ScanResult. Nothing else crosses those boundaries.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum


class Severity(IntEnum):
    INFO = 0  # present but legitimate (alt text, footer)
    NOTICE = 1  # unusual but explainable (light grey watermark)
    SUSPICIOUS = 2  # hard to explain innocently (2pt font)
    HIDDEN = 3  # unambiguously invisible (white on white, Tr 3)

    @classmethod
    def parse(cls, value: str) -> Severity:
        try:
            return cls[value.strip().upper()]
        except KeyError:
            names = ", ".join(s.name.lower() for s in cls)
            raise ValueError(f"unknown severity {value!r} (expected one of: {names})") from None

    def escalate(self, levels: int = 1) -> Severity:
        return Severity(min(int(self) + levels, int(Severity.HIDDEN)))


# Span kinds. A reader tags every span with one of these in meta["kind"].
KIND_TEXT = "text"  # ordinary page content
KIND_HEADER_FOOTER = "header_footer"
KIND_NOTE = "note"  # footnotes and endnotes: on the page, just small
KIND_COMMENT = "comment"
KIND_ALT_TEXT = "alt_text"
KIND_METADATA = "metadata"
KIND_DELETED = "deleted"  # tracked deletion, not in the final document
KIND_ANNOTATION = "annotation"  # PDF annotation contents, form field values
KIND_ATTACHMENT = "attachment"


@dataclass(frozen=True)
class EffectiveStyle:
    colour: str | None  # resolved 6-digit hex, no '#'
    background: str | None  # resolved 6-digit hex
    size_half_points: int | None
    vanish: bool
    contrast_ratio: float | None


@dataclass(frozen=True)
class TextSpan:
    text: str
    source: str  # "body" | "header1" | "comments" | "docProps" | "page:3"
    locator: str  # human-readable path, or "page:3 bbox:(x0,y0,x1,y1)"
    order: int  # document or painting order, for stable sorting
    style: EffectiveStyle | None = None
    meta: dict = field(default_factory=dict, hash=False, compare=False)

    @property
    def kind(self) -> str:
        return str(self.meta.get("kind", KIND_TEXT))


@dataclass(frozen=True)
class Finding:
    detector: str  # "contrast"
    mechanism: str  # "white_on_white"
    severity: Severity
    span: TextSpan
    evidence: dict = field(hash=False, compare=False)  # {"colour": "FFFFFF", ...}
    explanation: str = ""  # one human sentence, shown verbatim in reports
    # True when this finding means the whole span is not shown to a human.
    conceals: bool = False
    # Instruction-lexicon categories the span's text matched ("override", ...).
    matches: tuple[str, ...] = ()
    # The severity the detector itself assigned, before the instruction lexicon
    # raised it. None when nothing raised it. Callers that weigh words
    # themselves (cleanroom) use this so the same words do not count twice.
    lexicon_raised_from: Severity | None = None

    @property
    def base_severity(self) -> Severity:
        return self.severity if self.lexicon_raised_from is None else self.lexicon_raised_from

    @property
    def likely_injection(self) -> bool:
        return self.severity >= Severity.HIDDEN and bool(self.matches)

    @property
    def off_page(self) -> bool:
        """Read by extractors but not part of the page at all (alt text, metadata)."""
        return self.span.kind in OFF_PAGE_KINDS


OFF_PAGE_KINDS = frozenset(
    {KIND_COMMENT, KIND_ALT_TEXT, KIND_METADATA, KIND_DELETED, KIND_ANNOTATION, KIND_ATTACHMENT}
)


@dataclass
class ScanResult:
    path: str
    format: str
    findings: list[Finding]
    visible_chars: int
    machine_chars: int
    errors: list[str]
    duration_ms: int
    # True when the file could not be read at all (unsupported, corrupt, refused).
    failed: bool = False
    # True when reading stopped because the file is built to attack parsers
    # (a DTD in an Office part, a zip bomb, path tricks in a zip).
    unsafe: bool = False
    # Things the user should know that are not findings ("theme missing", ...).
    notes: list[str] = field(default_factory=list)
    # The two streams, kept for the --show-visible view and the HTML report.
    blocks: list[Block] = field(default_factory=list, repr=False)

    # Readers indicate images whose pixels were not examined for text.
    has_images: bool = False
    image_pages: tuple[int, ...] = ()  # one-based PDF pages with rendered images

    @property
    def max_severity(self) -> Severity | None:
        if not self.findings:
            return None
        return max(f.severity for f in self.findings)

    @property
    def hidden_chars(self) -> int:
        return max(self.machine_chars - self.visible_chars, 0)

    @property
    def hidden_text(self) -> str:
        """Every concealed span's text, in document order, for the diff view."""
        seen: set[int] = set()
        parts: list[str] = []
        for finding in sorted(self.findings, key=lambda f: f.span.order):
            if finding.conceals and finding.span.order not in seen:
                seen.add(finding.span.order)
                parts.append(finding.span.text)
        return "\n".join(parts)


@dataclass(frozen=True)
class Segment:
    """A piece of a block: its text and whether a human sees it."""

    text: str
    visible: bool
    order: int = -1  # the TextSpan.order it came from
    kind: str = KIND_TEXT


@dataclass
class Block:
    """One paragraph-like unit of the document, as both streams see it."""

    source: str
    label: str
    segments: list[Segment]

    @property
    def machine_text(self) -> str:
        return "".join(s.text for s in self.segments)

    @property
    def visible_text(self) -> str:
        return "".join(s.text for s in self.segments if s.visible)
