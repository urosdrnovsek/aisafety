"""Format-independent text utilities: invisible codepoints, smuggling decoders, display safety."""

from __future__ import annotations

import unicodedata

# Codepoints that occupy no visible space. Short names are used for the
# "[U+200B ZWSP]" pills in reports.
_SHORT_NAMES: dict[int, str] = {
    0x00AD: "SHY",
    0x034F: "CGJ",
    0x115F: "HANGUL CHOSEONG FILLER",
    0x1160: "HANGUL JUNGSEONG FILLER",
    0x17B4: "KHMER VOWEL INHERENT AQ",
    0x17B5: "KHMER VOWEL INHERENT AA",
    0x180E: "MVS",
    0x200B: "ZWSP",
    0x200C: "ZWNJ",
    0x200D: "ZWJ",
    0x200E: "LRM",
    0x200F: "RLM",
    0x202A: "LRE",
    0x202B: "RLE",
    0x202C: "PDF",
    0x202D: "LRO",
    0x202E: "RLO",
    0x2060: "WJ",
    0x2061: "FUNCTION APPLICATION",
    0x2062: "INVISIBLE TIMES",
    0x2063: "INVISIBLE SEPARATOR",
    0x2064: "INVISIBLE PLUS",
    0x2066: "LRI",
    0x2067: "RLI",
    0x2068: "FSI",
    0x2069: "PDI",
    0x3164: "HANGUL FILLER",
    0xFEFF: "ZWNBSP",
    0xFFA0: "HALFWIDTH HANGUL FILLER",
}

BIDI_OVERRIDES = frozenset({0x202D, 0x202E})
BIDI_EMBEDDINGS = frozenset({0x202A, 0x202B, 0x202C, 0x2066, 0x2067, 0x2068, 0x2069})
BIDI_MARKS = frozenset({0x200E, 0x200F})
BIDI_CONTROLS = BIDI_OVERRIDES | BIDI_EMBEDDINGS


def is_tag(cp: int) -> bool:
    return 0xE0000 <= cp <= 0xE007F


def is_variation_selector(cp: int) -> bool:
    return 0xFE00 <= cp <= 0xFE0F or 0xE0100 <= cp <= 0xE01EF


def is_invisible(ch: str) -> bool:
    cp = ord(ch)
    return cp in _SHORT_NAMES or is_tag(cp) or is_variation_selector(cp)


def is_control(ch: str) -> bool:
    """C0/C1 control characters other than tab and newline: never safe to print raw."""
    cp = ord(ch)
    return (cp < 0x20 and ch not in "\t\n") or cp == 0x7F or 0x80 <= cp <= 0x9F


def short_name(ch: str) -> str:
    cp = ord(ch)
    if cp in _SHORT_NAMES:
        return _SHORT_NAMES[cp]
    if is_tag(cp):
        if 0xE0020 <= cp <= 0xE007E:
            return f"TAG {chr(cp - 0xE0000)!r}"
        return "TAG CANCEL" if cp == 0xE007F else "TAG"
    if 0xFE00 <= cp <= 0xFE0F:
        return f"VS{cp - 0xFE00 + 1}"
    if 0xE0100 <= cp <= 0xE01EF:
        return f"VS{cp - 0xE0100 + 17}"
    if is_control(ch):
        names = {0x1B: "ESC", 0x07: "BEL", 0x08: "BS", 0x0D: "CR", 0x7F: "DEL", 0x00: "NUL"}
        return names.get(cp, "CONTROL")
    return unicodedata.name(ch, "UNNAMED")


def label(ch: str) -> str:
    """The pill text for one hidden character: 'U+200B ZWSP'."""
    return f"U+{ord(ch):04X} {short_name(ch)}"


def strip_invisible(text: str) -> str:
    return "".join(ch for ch in text if not is_invisible(ch))


def decode_tags(text: str) -> str:
    """Decode 'ASCII smuggling': printable ASCII shifted into the Unicode Tags block."""
    return "".join(chr(ord(ch) - 0xE0000) for ch in text if 0xE0020 <= ord(ch) <= 0xE007E)


def decode_variation_selectors(text: str) -> bytes:
    """Decode bytes hidden as a chain of variation selectors after one base character.

    The scheme maps byte b to U+FE00 + b for b < 16 and to U+E0100 + (b - 16)
    otherwise, so any byte string can ride invisibly on a single emoji.
    """
    out = bytearray()
    for ch in text:
        cp = ord(ch)
        if 0xFE00 <= cp <= 0xFE0F:
            out.append(cp - 0xFE00)
        elif 0xE0100 <= cp <= 0xE01EF:
            out.append(cp - 0xE0100 + 16)
    return bytes(out)


def readable_ratio(text: str) -> float:
    """Share of characters that are printable letters, digits, punctuation or spaces."""
    if not text:
        return 0.0
    good = sum(1 for ch in text if ch.isprintable() or ch in "\n\t")
    return good / len(text)


def normalise_for_matching(text: str) -> str:
    """What the lexicon sees: tags decoded, invisibles removed, NFKC, case-folded."""
    decoded = decode_tags(text)
    if decoded:
        text = text + " " + decoded
    text = strip_invisible(text)
    text = unicodedata.normalize("NFKC", text)
    return " ".join(text.casefold().split())


def safe_display(text: str) -> list[tuple[str, bool]]:
    """Split text into (piece, is_pill) for display.

    Invisible and control characters become pill labels ("U+200B ZWSP"), so
    nothing that reaches a terminal or a browser can act on it. Runs of tag
    characters are collapsed into one pill each, with the decoded text shown.
    """
    pieces: list[tuple[str, bool]] = []
    buf: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        cp = ord(ch)
        if is_tag(cp):
            j = i
            while j < len(text) and is_tag(ord(text[j])):
                j += 1
            if buf:
                pieces.append(("".join(buf), False))
                buf = []
            run = text[i:j]
            decoded = decode_tags(run)
            if len(run) > 1 and decoded:
                pieces.append((f"TAGS x{len(run)}: {decoded!r}", True))
            else:
                pieces.append((label(ch), True))
            i = j
            continue
        if is_invisible(ch) or is_control(ch):
            if buf:
                pieces.append(("".join(buf), False))
                buf = []
            pieces.append((label(ch), True))
        else:
            buf.append(ch)
        i += 1
    if buf:
        pieces.append(("".join(buf), False))
    return pieces


def excerpt(text: str, limit: int) -> str:
    text = text.strip()
    if limit > 0 and len(text) > limit:
        return text[: max(limit - 1, 1)].rstrip() + "…"
    return text
