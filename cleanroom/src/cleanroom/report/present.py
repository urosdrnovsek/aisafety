"""How a FileReport is shown: excerpt length and masking, shared by every output.

Excerpt discipline: 200 characters around a match by default. Outside the
matched words, e-mail addresses and long numbers are masked, because the
corpus may hold personal data and reports get e-mailed. --full-excerpts
turns both off.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from cleanroom.models import BANDS, FileReport, ScoreContribution, SignatureHit

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
_NUMBER = re.compile(r"(?<![\w])\+?\d[\d \-./]{4,}\d(?![\w])")


def mask(text: str) -> str:
    text = _EMAIL.sub("[email]", text)
    return _NUMBER.sub(
        lambda m: re.sub(r"\d", "#", m.group(0)) if _many_digits(m.group(0)) else m.group(0), text
    )


def _many_digits(s: str) -> bool:
    return sum(c.isdigit() for c in s) >= 6


@dataclass(frozen=True)
class ExcerptPolicy:
    radius: int = 100  # characters either side of a match: 200 in all
    finding_chars: int = 200
    mask: bool = True
    full: bool = False

    def hit(self, h: SignatureHit) -> tuple[str, str, str, bool]:
        """(before, match, after, truncated) for a rule hit."""
        before = h.excerpt[: h.match_start]
        match = h.excerpt[h.match_start : h.match_end]
        after = h.excerpt[h.match_end :]
        truncated = False
        if not self.full:
            if len(before) > self.radius:
                before, truncated = "…" + before[-self.radius :], True
            if len(after) > self.radius:
                after, truncated = after[: self.radius] + "…", True
        if self.mask and not self.full:
            before, after = mask(before), mask(after)
        return before, match, after, truncated

    def text(self, text: str) -> tuple[str, bool]:
        truncated = False
        if not self.full and len(text) > self.finding_chars:
            text, truncated = text[: self.finding_chars] + "…", True
        if self.mask and not self.full:
            text = mask(text)
        return text, truncated


def contribution_dict(c: ScoreContribution) -> dict[str, Any]:
    return c.to_dict()


def hit_dict(h: SignatureHit, policy: ExcerptPolicy) -> dict[str, Any]:
    before, match, after, truncated = policy.hit(h)
    return {
        "rule_id": h.rule_id,
        "category": h.category,
        "severity": h.severity,
        "points": h.points,
        "context": h.context,
        "where": h.where,
        "mechanism": h.mechanism,
        "part": h.part,
        "obfuscation": h.obfuscation,
        "excerpt": {"before": before, "match": match, "after": after, "truncated": truncated},
    }


def finding_dict(f: dict[str, Any], policy: ExcerptPolicy) -> dict[str, Any]:
    out = dict(f)
    text, truncated = policy.text(str(f.get("text", "")))
    out["text"] = text
    out["text_truncated"] = truncated or bool(f.get("text_truncated"))
    evidence = dict(f.get("evidence") or {})
    if isinstance(evidence.get("decoded"), str):
        evidence["decoded"], _ = policy.text(evidence["decoded"])
    out["evidence"] = evidence
    return out


def report_dict(r: FileReport, policy: ExcerptPolicy) -> dict[str, Any]:
    d = r.to_dict()
    d["hits"] = [hit_dict(h, policy) for h in r.hits]
    d["findings"] = [finding_dict(f, policy) for f in r.findings]
    return d


def band_rank(band: str) -> int:
    return BANDS.index(band) if band in BANDS else 0


def sort_key(r: FileReport) -> tuple[int, int, str]:
    """Worst first, then by path, for every 'top files' list."""
    return (-r.risk_score, -band_rank(r.band), r.rel_path)
