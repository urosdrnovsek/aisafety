"""Detector registration. An explicit, ordered list: no import-time magic."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from unseen.detectors.annotations import AnnotationsDetector
from unseen.detectors.base import Detector, applies
from unseen.detectors.contrast import ContrastDetector
from unseen.detectors.font_size import FontSizeDetector
from unseen.detectors.metadata import MetadataDetector
from unseen.detectors.offpage import OffPageDetector
from unseen.detectors.render_mode import HiddenLayerDetector, RenderModeDetector
from unseen.detectors.structure import StructureDetector
from unseen.detectors.unicode_invisible import UnicodeInvisibleDetector
from unseen.detectors.vanish import VanishDetector

DETECTORS: tuple[Any, ...] = (
    VanishDetector,
    ContrastDetector,
    FontSizeDetector,
    OffPageDetector,
    UnicodeInvisibleDetector,
    RenderModeDetector,
    HiddenLayerDetector,
    StructureDetector,
    MetadataDetector,
    AnnotationsDetector,
)


def names() -> list[str]:
    return [cls.name for cls in DETECTORS]


def describe() -> list[tuple[str, str, tuple[str, ...]]]:
    return [(cls.name, cls.description, cls.applies_to) for cls in DETECTORS]


def build(fmt: str, disabled: Iterable[str] = ()) -> list[Detector]:
    """Fresh detector instances for one document (some keep per-document state)."""
    off = set(disabled)
    unknown = off - set(names())
    if unknown:
        raise ValueError(f"unknown detector(s): {', '.join(sorted(unknown))}")
    detectors: list[Detector] = [cls() for cls in DETECTORS if cls.name not in off]
    return [d for d in detectors if applies(d, fmt)]
