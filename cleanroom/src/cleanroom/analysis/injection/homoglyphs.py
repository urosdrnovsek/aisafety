"""Letters that look like Latin letters, mapped to the Latin letter they imitate.

This is a curated subset of the Unicode confusables data: Cyrillic, Greek,
Armenian and Latin-extended letters that are indistinguishable from ASCII
letters in common fonts. Fullwidth, mathematical and other compatibility
forms are left out: compatibility decomposition (NFKD) already folds those.
"""

from __future__ import annotations

_PAIRS = {
    # Cyrillic, lower case
    "а": "a", "в": "b", "г": "r", "е": "e", "ё": "e", "з": "3", "к": "k", "м": "m",
    "н": "h", "о": "o", "п": "n", "р": "p", "с": "c", "т": "t", "у": "y", "х": "x",
    "ь": "b", "ѕ": "s", "і": "i", "ї": "i", "ј": "j", "ԁ": "d", "ԛ": "q", "ԝ": "w",
    "ӏ": "l", "һ": "h", "ү": "y", "ɡ": "g", "ԍ": "g", "ҽ": "e", "ո": "n", "ս": "u",
    # Cyrillic, upper case
    "А": "A", "В": "B", "Е": "E", "Ё": "E", "К": "K", "М": "M", "Н": "H", "О": "O",
    "Р": "P", "С": "C", "Т": "T", "У": "Y", "Х": "X", "Ѕ": "S", "І": "I", "Ї": "I",
    "Ј": "J", "Ԁ": "D", "Ԛ": "Q", "Ԝ": "W", "Ӏ": "I", "Һ": "H", "Ү": "Y", "Ζ": "Z",
    # Greek
    "α": "a", "β": "b", "γ": "y", "ε": "e", "ι": "i", "κ": "k", "ν": "v", "ο": "o",
    "ρ": "p", "τ": "t", "υ": "u", "χ": "x", "ω": "w", "ϲ": "c", "ϳ": "j",
    "Α": "A", "Β": "B", "Ε": "E", "Η": "H", "Ι": "I", "Κ": "K", "Μ": "M", "Ν": "N",
    "Ο": "O", "Ρ": "P", "Τ": "T", "Υ": "Y", "Χ": "X", "Ϲ": "C",
    # Armenian
    "օ": "o", "ց": "g", "զ": "q", "հ": "h", "ա": "w",
    # Latin lookalikes that NFKD leaves alone
    "ı": "i", "ȷ": "j", "ɑ": "a", "ɩ": "i", "ʋ": "u", "ℓ": "l", "ꓲ": "I", "ꓳ": "O",
    "ꮪ": "s", "ꭰ": "D",
}  # fmt: skip

HOMOGLYPHS: dict[str, str] = dict(_PAIRS)
