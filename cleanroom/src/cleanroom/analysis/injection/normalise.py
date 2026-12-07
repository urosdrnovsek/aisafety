"""Normalise text before matching, so cheap evasions do not defeat the rules.

Steps, in order:

  1. Unicode compatibility decomposition (NFKD) with combining marks removed.
     This covers NFKC's folding of fullwidth, mathematical, circled and
     ligature forms, and also removes accents and stacked combining marks.
  2. Unicode tag characters (U+E0000..U+E007F) are decoded to ASCII and kept
     as a separate field to match ("ASCII smuggling").
  3. Zero-width and other invisible formatting characters are removed. A flag
     records that they were there, and where.
  4. Homoglyphs are folded: Cyrillic, Greek and other confusable letters
     become the Latin letters they imitate. A flag records where folding
     changed the text. An "ignore" spelt with a Cyrillic о is itself
     evidence of intent.
  5. Runs of whitespace are collapsed, including the exotic spaces.
  6. Base64 blobs of 40 characters or more that decode to readable text are
     decoded and kept as further fields to match.
  7. Lower-casing comes last.

The original text is kept. index_map gives, for every character of the
normalised text, the position of the original character it came from, so a
report can quote what the document actually says.
"""

from __future__ import annotations

import base64
import binascii
import re
import unicodedata
from dataclasses import dataclass, field

from unseen.core.text import is_invisible

from cleanroom.analysis.injection.homoglyphs import HOMOGLYPHS

# Invisible characters that are routinely legitimate inside words. They are still
# removed, but they are not counted as an attempt to break up a phrase.
_BENIGN_INVISIBLE = frozenset("­﻿")
_BASE64 = re.compile(r"[A-Za-z0-9+/_-]{40,}={0,2}")
MAX_BASE64_FIELDS = 8


@dataclass
class Field:
    """One matchable string derived from the original text."""

    name: str  # "text" | "tags" | "base64"
    text: str  # normalised: what the rules see
    index_map: list[int]  # normalised position -> original position
    folded: set[int] = field(default_factory=set)  # normalised positions changed by folding
    broken: set[int] = field(default_factory=set)  # normalised positions after a removed char
    source: str = ""  # the original text this field quotes from

    def span_in_source(self, start: int, end: int) -> tuple[int, int]:
        """The original-text range that produced normalised text[start:end]."""
        if not self.index_map:
            return (0, 0)
        lo = self.index_map[min(start, len(self.index_map) - 1)]
        hi = self.index_map[min(max(end - 1, start), len(self.index_map) - 1)] + 1
        return (lo, hi)

    def obfuscation(self, start: int, end: int) -> list[str]:
        out = []
        if any(start <= i < end for i in self.folded):
            out.append("homoglyph")
        if any(start < i < end for i in self.broken):
            out.append("invisible")
        return out


@dataclass
class Normalised:
    original: str
    fields: list[Field]
    had_invisible: bool = False
    had_homoglyphs: bool = False


def _fold(text: str, *, decode_tags: bool) -> tuple[Field, str, bool]:
    """Steps 1, 3, 4, 5 and 7 over text. Returns the field, decoded tags, had_invisible."""
    out: list[str] = []
    index: list[int] = []
    folded: set[int] = set()
    broken: set[int] = set()
    tags: list[str] = []
    had_invisible = False
    pending_break = False

    for i, ch in enumerate(text):
        cp = ord(ch)
        if decode_tags and 0xE0000 <= cp <= 0xE007F:
            if 0x20 <= cp - 0xE0000 <= 0x7E:
                tags.append(chr(cp - 0xE0000))
            pending_break = True
            had_invisible = True
            continue
        for d in unicodedata.normalize("NFKD", ch):
            cat = unicodedata.category(d)
            if cat == "Mn" or cat == "Me":  # combining marks, variation selectors
                if 0xFE00 <= ord(d) <= 0xFE0F or 0xE0100 <= ord(d) <= 0xE01EF:
                    had_invisible = True
                continue
            if is_invisible(d) or cat == "Cf":
                if d not in _BENIGN_INVISIBLE:
                    had_invisible = True
                    pending_break = True
                continue
            if d.isspace() or cat == "Zs":
                if out and out[-1] != " ":
                    out.append(" ")
                    index.append(i)
                pending_break = False
                continue
            if cat.startswith("C"):  # other control characters
                continue
            folded_here = d in HOMOGLYPHS
            if folded_here:
                d = HOMOGLYPHS[d]
            for low in d.lower():
                if pending_break:
                    broken.add(len(out))
                    pending_break = False
                if folded_here:
                    folded.add(len(out))
                out.append(low)
                index.append(i)

    while out and out[-1] == " ":
        out.pop()
        index.pop()
    return (
        Field("text", "".join(out), index, folded, broken, source=text),
        "".join(tags),
        had_invisible,
    )


def _printable(raw: bytes) -> str | None:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if not text:
        return None
    readable = sum(1 for c in text if c.isprintable() or c in "\n\r\t")
    letters = sum(1 for c in text if c.isalpha())
    if readable / len(text) < 0.95 or letters < len(text) * 0.5:
        return None
    return text


def _base64_fields(text: str) -> list[str]:
    found: list[str] = []
    for m in _BASE64.finditer(text):
        blob = m.group(0)
        for decoder in (base64.b64decode, base64.urlsafe_b64decode):
            try:
                raw = decoder(blob + "=" * (-len(blob) % 4))
            except (binascii.Error, ValueError):
                continue
            decoded = _printable(raw)
            if decoded:
                found.append(decoded)
                break
        if len(found) >= MAX_BASE64_FIELDS:
            break
    return found


def normalise(text: str) -> Normalised:
    main, tags, had_invisible = _fold(text, decode_tags=True)
    fields = [main]
    if tags.strip():
        tag_field, _, _ = _fold(tags, decode_tags=False)
        tag_field.name = "tags"
        fields.append(tag_field)
    # Base64 is case-sensitive: look for it in the text before lower-casing.
    for source in [text, tags]:
        for decoded in _base64_fields(source):
            b64, _, _ = _fold(decoded, decode_tags=True)
            b64.name = "base64"
            fields.append(b64)
    return Normalised(
        original=text,
        fields=fields,
        had_invisible=had_invisible,
        had_homoglyphs=bool(main.folded),
    )


def normalise_literal(text: str) -> str:
    """The form a rule's literal string takes, so it compares like for like."""
    return _fold(text, decode_tags=True)[0].text
