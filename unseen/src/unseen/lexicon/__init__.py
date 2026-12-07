"""The instruction lexicon: a small list of phrases that escalate severity."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources

from unseen.core.text import normalise_for_matching

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib


@dataclass(frozen=True)
class Category:
    name: str
    weight: int
    patterns: tuple[re.Pattern[str], ...]


def _phrase_pattern(phrase: str) -> re.Pattern[str]:
    words = [re.escape(w) for w in phrase.casefold().split()]
    return re.compile(r"(?<!\w)" + r"\s+".join(words) + r"(?!\w)")


@lru_cache(maxsize=1)
def categories() -> tuple[Category, ...]:
    raw = resources.files(__package__).joinpath("instructions.toml").read_text("utf-8")
    data = tomllib.loads(raw)
    out = []
    for name, spec in data.get("patterns", {}).items():
        pats = [_phrase_pattern(p) for p in spec.get("phrases", [])]
        pats += [re.compile(re.escape(lit.casefold())) for lit in spec.get("literals", [])]
        out.append(Category(name, int(spec.get("weight", 1)), tuple(pats)))
    return tuple(out)


def match(text: str) -> tuple[str, ...]:
    """Names of the lexicon categories this text matches, in lexicon order."""
    if not text or not text.strip():
        return ()
    norm = normalise_for_matching(text)
    return tuple(c.name for c in categories() if any(p.search(norm) for p in c.patterns))
