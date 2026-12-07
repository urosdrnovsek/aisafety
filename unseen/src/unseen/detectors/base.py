"""The Detector protocol and the per-document context detectors share."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from unseen.core.models import Finding, TextSpan
from unseen.core.severity import DEFAULT_THRESHOLDS, Thresholds


@dataclass
class DocumentContext:
    """What a detector may know about the document beyond one span."""

    path: str
    format: str  # "docx" | "pdf" | "text"
    thresholds: Thresholds = DEFAULT_THRESHOLDS
    # Filled in by the reader as it goes: page sizes, scan detection, ...
    info: dict = field(default_factory=dict)
    # Every span seen so far, in order. Detectors with a finish() step use it.
    spans: list[TextSpan] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@runtime_checkable
class Detector(Protocol):
    name: str
    description: str
    applies_to: tuple[str, ...]  # ("docx", "pdf") or ("*",)

    def inspect(self, span: TextSpan, ctx: DocumentContext) -> Iterable[Finding]: ...


def applies(detector: Detector, fmt: str) -> bool:
    return "*" in detector.applies_to or fmt in detector.applies_to


def has_text(text: str) -> bool:
    return bool(text and text.strip())
