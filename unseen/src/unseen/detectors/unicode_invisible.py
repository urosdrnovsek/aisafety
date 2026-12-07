"""Invisible Unicode: zero-width characters, bidi tricks, and smuggled payloads.

Format-independent and cheap. Legitimate uses are common, so each invisible
character is first checked against the contexts where it does real work
(emoji sequences, joining scripts, right-to-left text, flags) and only the
unexplained ones count.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterator

from unseen.core.models import Finding, Severity, TextSpan
from unseen.core.text import (
    BIDI_EMBEDDINGS,
    BIDI_MARKS,
    BIDI_OVERRIDES,
    decode_tags,
    decode_variation_selectors,
    is_invisible,
    is_tag,
    is_variation_selector,
    label,
    readable_ratio,
)
from unseen.detectors.base import DocumentContext

_BLACK_FLAG = 0x1F3F4
_TAG_CANCEL = 0xE007F


def _is_emoji_like(ch: str) -> bool:
    cp = ord(ch)
    return (
        unicodedata.category(ch) == "So"
        or 0x1F000 <= cp <= 0x1FAFF
        or 0x2600 <= cp <= 0x27BF
        or 0x1F1E6 <= cp <= 0x1F1FF
    )


def _is_rtl(ch: str) -> bool:
    return unicodedata.bidirectional(ch) in ("R", "AL", "AN")


def _needs_joiners(ch: str) -> bool:
    """Scripts where ZWJ/ZWNJ shape the text: Arabic, Persian, Indic, Sinhala, ..."""
    if not ch or (not ch.isalpha() and unicodedata.category(ch) not in ("Mn", "Mc")):
        return False
    try:
        name = unicodedata.name(ch)
    except ValueError:
        return False
    scripts = (
        "ARABIC",
        "SYRIAC",
        "NKO",
        "MONGOLIAN",
        "DEVANAGARI",
        "BENGALI",
        "GURMUKHI",
        "GUJARATI",
        "ORIYA",
        "TAMIL",
        "TELUGU",
        "KANNADA",
        "MALAYALAM",
        "SINHALA",
        "HEBREW",
        "THAI",
        "LAO",
        "KHMER",
        "MYANMAR",
        "TIBETAN",
    )
    return name.startswith(scripts)


def _space_free_script(ch: str) -> bool:
    """Scripts written without spaces, where ZWSP marks word breaks."""
    try:
        name = unicodedata.name(ch)
    except ValueError:
        return False
    return name.startswith(("THAI", "LAO", "KHMER", "MYANMAR", "CJK", "HIRAGANA", "KATAKANA"))


def _prev_visible(text: str, i: int) -> str:
    j = i - 1
    while j >= 0 and is_invisible(text[j]):
        j -= 1
    return text[j] if j >= 0 else ""


def _next_visible(text: str, i: int) -> str:
    j = i + 1
    while j < len(text) and is_invisible(text[j]):
        j += 1
    return text[j] if j < len(text) else ""


def _flag_tag_spans(text: str) -> set[int]:
    """Indices of tag characters that form subdivision flags (England, Scotland, Wales)."""
    ok: set[int] = set()
    i = 0
    while i < len(text):
        if ord(text[i]) == _BLACK_FLAG:
            j = i + 1
            while j < len(text) and 0xE0020 <= ord(text[j]) <= 0xE007E and j - i <= 7:
                j += 1
            if j < len(text) and ord(text[j]) == _TAG_CANCEL and j > i + 1:
                letters = "".join(chr(ord(c) - 0xE0000) for c in text[i + 1 : j])
                if letters.isalnum() and letters == letters.lower():
                    ok.update(range(i + 1, j + 1))
                    i = j
        i += 1
    return ok


def _explained(text: str, i: int, has_rtl: bool) -> bool:
    ch = text[i]
    cp = ord(ch)
    prev = text[i - 1] if i > 0 else ""
    nxt = text[i + 1] if i + 1 < len(text) else ""
    if cp == 0xFEFF and i == 0:
        return True  # byte order mark
    if cp == 0x200D:  # ZWJ: emoji sequences and joining scripts
        return (
            _is_emoji_like(_prev_visible(text, i)) and _is_emoji_like(_next_visible(text, i))
        ) or (_needs_joiners(prev) or _needs_joiners(nxt))
    if cp == 0x200C:  # ZWNJ: Persian, Indic and others
        return _needs_joiners(prev) or _needs_joiners(nxt)
    if cp in BIDI_MARKS:
        return has_rtl
    if cp == 0x200B:
        return _space_free_script(prev) or _space_free_script(nxt)
    if cp == 0x00AD:  # soft hyphen inside a word
        return prev.isalpha() and nxt.isalpha()
    if 0xFE00 <= cp <= 0xFE0F:  # one variation selector right after a real character
        return bool(prev) and not is_invisible(prev)
    return False


class UnicodeInvisibleDetector:
    name = "unicode_invisible"
    description = (
        "Zero-width and other invisible characters, bidi reordering, Tags-block smuggling."
    )
    applies_to = ("*",)

    def inspect(self, span: TextSpan, ctx: DocumentContext) -> Iterator[Finding]:
        text = span.text
        if not any(is_invisible(ch) for ch in text):
            return

        flag_ok = _flag_tag_spans(text)
        tag_chars = "".join(ch for i, ch in enumerate(text) if is_tag(ord(ch)) and i not in flag_ok)
        decoded = decode_tags(tag_chars)
        if decoded.strip():
            yield Finding(
                detector=self.name,
                mechanism="tag_smuggling",
                severity=Severity.HIDDEN,
                span=span,
                evidence={"decoded": decoded, "tag_chars": len(tag_chars)},
                explanation=f"{len(tag_chars)} invisible Unicode tag characters spell out hidden "
                "text (ASCII smuggling).",
            )

        vs_finding = self._variation_selectors(span)
        if vs_finding is not None:
            yield vs_finding

        overrides = [ch for ch in text if ord(ch) in BIDI_OVERRIDES]
        embeddings = [
            ch for ch in text if ord(ch) in BIDI_EMBEDDINGS and ord(ch) not in (0x202C, 0x2069)
        ]
        if overrides or embeddings:
            severity = Severity.SUSPICIOUS if overrides else Severity.NOTICE
            yield Finding(
                detector=self.name,
                mechanism="text_reordering",
                severity=severity,
                span=span,
                evidence={"controls": sorted({label(ch) for ch in overrides + embeddings})},
                explanation="Bidirectional control characters change the order the text is "
                "displayed in, so what you read differs from what a machine reads.",
            )

        has_rtl = any(_is_rtl(ch) for ch in text)
        unexplained: list[str] = []
        longest = run = 0
        for i, ch in enumerate(text):
            cp = ord(ch)
            if not is_invisible(ch) or is_tag(cp) or cp in BIDI_OVERRIDES or cp in BIDI_EMBEDDINGS:
                run = 0
                continue
            if 0xE0100 <= cp <= 0xE01EF or (is_variation_selector(cp) and vs_finding is not None):
                run = 0
                continue  # handled as variation-selector smuggling
            if _explained(text, i, has_rtl):
                run = 0
                continue
            unexplained.append(ch)
            run += 1
            longest = max(longest, run)
        if unexplained:
            count = len(unexplained)
            if count >= 16 or longest >= 8:
                severity = Severity.HIDDEN
            elif count >= 3:
                severity = Severity.SUSPICIOUS
            else:
                severity = Severity.NOTICE
            kinds = sorted({label(ch) for ch in unexplained})
            yield Finding(
                detector=self.name,
                mechanism="invisible_characters",
                severity=severity,
                span=span,
                evidence={"count": count, "longest_run": longest, "characters": kinds},
                explanation=f"{count} invisible character{'s' if count != 1 else ''} with no "
                "typographic reason to be here"
                + (" - a run this long can encode a hidden message." if longest >= 8 else "."),
            )

    def _variation_selectors(self, span: TextSpan) -> Finding | None:
        """Chains of variation selectors can carry arbitrary bytes on one visible character."""
        text = span.text
        best = ""
        run: list[str] = []
        for ch in [*text, "\0"]:
            if is_variation_selector(ord(ch)):
                run.append(ch)
                continue
            if len(run) > len(best):
                best = "".join(run)
            run = []
        if len(best) < 4:
            return None
        payload = decode_variation_selectors(best)
        try:
            decoded = payload.decode("utf-8")
        except UnicodeDecodeError:
            decoded = ""
        readable = bool(decoded.strip()) and readable_ratio(decoded) > 0.9
        evidence: dict = {"selectors": len(best), "bytes": len(payload)}
        if readable:
            evidence["decoded"] = decoded
        return Finding(
            detector=self.name,
            mechanism="variation_selector_smuggling",
            severity=Severity.HIDDEN if readable or len(best) >= 8 else Severity.SUSPICIOUS,
            span=span,
            evidence=evidence,
            explanation=f"A chain of {len(best)} variation selectors hides "
            f"{len(payload)} bytes of data behind one visible character.",
        )
