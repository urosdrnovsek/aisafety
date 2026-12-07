"""The data that flows from the pipeline to the reports.

A FileAnalysis is what a worker produces from the bytes of one file: Unseen's
findings and the injection rules' hits. It depends on nothing but content, so
it is what the cache stores, keyed by sha256.

A FileReport adds where the file is, and the score. Scoring and allowlisting
run in the parent on every scan. A change to points, thresholds or the
allowlist therefore never needs a rescan.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

SCHEMA_VERSION = 1

BANDS = ("CLEAN", "NOTICE", "REVIEW", "QUARANTINE")

STATUS_SCANNED = "scanned"
STATUS_SKIPPED = "skipped"
STATUS_ERROR = "error"
STATUS_TIMEOUT = "timeout"
STATUS_ALLOWED = "allowed"  # matched a sha256 allowlist entry: scanned, then suppressed


def band_index(band: str) -> int:
    return BANDS.index(band.upper())


@dataclass
class SignatureHit:
    """One injection rule matching one piece of text."""

    rule_id: str
    category: str
    severity: str  # the rule's own severity: low | medium | high | critical
    points: int
    context: str  # visible | offpage | concealed | hidden | decoded
    where: str  # Unseen's locator for the text
    excerpt: str  # the original text around the match, unmasked; masking happens at output
    match_start: int  # offsets of the match inside excerpt
    match_end: int
    part: str = "text"  # which normalised field matched: text | tags | base64
    obfuscation: list[str] = field(default_factory=list)  # homoglyph | invisible | base64
    mechanism: str | None = None  # the Unseen mechanism that hid the text, if any

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> SignatureHit:
        return cls(**d)


@dataclass
class FileAnalysis:
    """Everything derived from one file's bytes. Cached by content hash."""

    format: str
    findings: list[dict[str, Any]]  # Unseen findings, serialised as in its JSON schema 1
    hits: list[SignatureHit]
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    failed: bool = False
    visible_chars: int = 0
    machine_chars: int = 0
    duration_ms: int = 0
    refused: str | None = None  # a container refused before parsing (zip bomb, path tricks)
    format_mismatch: str | None = None  # "named .txt but is a zip archive"

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["hits"] = [h.to_dict() for h in self.hits]
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> FileAnalysis:
        d = dict(d)
        d["hits"] = [SignatureHit.from_dict(h) for h in d.get("hits", [])]
        return cls(**d)


@dataclass
class ScoreContribution:
    source: str  # "hidden:white_on_white" | "sig:override.ignore_previous" | "file:timeout"
    points: int
    detail: str  # one human sentence for the report
    suppressed_by: str | None = None  # the allowlist reason, when an entry silenced it

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class FileReport:
    path: str
    rel_path: str
    sha256: str
    size_bytes: int
    format: str
    status: str  # scanned | skipped | error | timeout | allowed
    risk_score: int  # 0-100
    band: str  # CLEAN | NOTICE | REVIEW | QUARANTINE
    contributions: list[ScoreContribution]
    findings: list[dict[str, Any]]
    signatures: list[str]  # matched injection rule ids, sorted
    error: str | None
    duration_ms: int
    hits: list[SignatureHit] = field(default_factory=list)
    suppressed: list[ScoreContribution] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    uncapped_score: int = 0

    @property
    def suppressed_count(self) -> int:
        return len(self.suppressed)

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "rel_path": self.rel_path,
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
            "format": self.format,
            "status": self.status,
            "risk_score": self.risk_score,
            "uncapped_score": self.uncapped_score,
            "band": self.band,
            "contributions": [c.to_dict() for c in self.contributions],
            "suppressed": [c.to_dict() for c in self.suppressed],
            "signatures": self.signatures,
            "hits": [h.to_dict() for h in self.hits],
            "findings": self.findings,
            "notes": self.notes,
            "error": self.error,
            "duration_ms": self.duration_ms,
        }


@dataclass
class ScanSummary:
    """The counters of a ScanReport, known only once the last file is done."""

    files_seen: int = 0
    files_scanned: int = 0
    files_cached: int = 0
    files_errored: int = 0
    files_timed_out: int = 0
    files_skipped: int = 0
    files_allowed: int = 0
    skipped_reasons: dict[str, int] = field(default_factory=dict)
    band_counts: dict[str, int] = field(default_factory=lambda: dict.fromkeys(BANDS, 0))
    suppressed_findings: int = 0
    duration_ms: int = 0

    def skip(self, reason: str) -> None:
        self.files_seen += 1
        self.files_skipped += 1
        self.skipped_reasons[reason] = self.skipped_reasons.get(reason, 0) + 1

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["skipped_reasons"] = dict(sorted(self.skipped_reasons.items()))
        return d


@dataclass
class ScanHeader:
    """The parts of a ScanReport known before the first file is read."""

    started_at: str
    root: str
    cleanroom_version: str
    unseen_version: str
    ruleset_version: str
    schema: int = SCHEMA_VERSION
    config: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
