"""Severity bands, and the escalation pass that runs after every detector."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace

from unseen import lexicon
from unseen.core.models import KIND_ALT_TEXT, Finding, Severity


@dataclass(frozen=True)
class Thresholds:
    # WCAG contrast ratio bands (1.0 = identical colours, 21 = black on white).
    contrast_hidden: float = 1.10
    contrast_suspicious: float = 1.60
    contrast_notice: float = 3.00
    # Font size bands in half-points (w:sz units): 2 = 1pt, 8 = 4pt, 12 = 6pt.
    size_hidden: int = 2
    size_suspicious: int = 8
    size_notice: int = 12
    # A PDF page counts as a scan when images cover this share of it.
    scan_image_coverage: float = 0.70


DEFAULT_THRESHOLDS = Thresholds()


def contrast_severity(ratio: float, t: Thresholds = DEFAULT_THRESHOLDS) -> Severity | None:
    if ratio < t.contrast_hidden:
        return Severity.HIDDEN
    if ratio < t.contrast_suspicious:
        return Severity.SUSPICIOUS
    if ratio < t.contrast_notice:
        return Severity.NOTICE
    return None


def size_severity(half_points: float, t: Thresholds = DEFAULT_THRESHOLDS) -> Severity | None:
    if half_points <= t.size_hidden:
        return Severity.HIDDEN
    if half_points <= t.size_suspicious:
        return Severity.SUSPICIOUS
    if half_points <= t.size_notice:
        return Severity.NOTICE
    return None


def _matchable_text(finding: Finding) -> str:
    text = finding.span.text
    decoded = finding.evidence.get("decoded")
    if isinstance(decoded, str) and decoded:
        text = f"{text} {decoded}"
    return text


def escalate(findings: list[Finding]) -> list[Finding]:
    """Apply the two cross-finding rules.

    1. Tiny text that is also low-contrast goes up one level: two weak
       signals on the same run is a strong signal.
    2. Text matching the instruction lexicon goes up to at least SUSPICIOUS.
       Alt text is the exception and never rises above INFO: it is an
       accessibility feature, and the match is still shown.
    """
    by_span: dict[int, set[str]] = defaultdict(set)
    for f in findings:
        by_span[f.span.order].add(f.detector)

    matches_cache: dict[int, tuple[str, ...]] = {}
    out: list[Finding] = []
    for f in findings:
        severity = f.severity
        if f.detector == "font_size" and "contrast" in by_span[f.span.order]:
            severity = severity.escalate()

        key = id(f) if f.evidence.get("decoded") else f.span.order
        if key not in matches_cache:
            matches_cache[key] = lexicon.match(_matchable_text(f))
        matches = matches_cache[key]

        structural = severity
        if matches and f.span.kind != KIND_ALT_TEXT:
            severity = max(severity, Severity.SUSPICIOUS)
        if f.span.kind == KIND_ALT_TEXT:
            severity = structural = Severity.INFO
        raised_from = structural if severity != structural else None

        if severity != f.severity or matches != f.matches or raised_from is not None:
            f = replace(f, severity=severity, matches=matches, lexicon_raised_from=raised_from)
        out.append(f)
    return out
