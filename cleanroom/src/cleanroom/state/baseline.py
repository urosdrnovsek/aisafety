"""Baselines: what changed since the last scan.

A baseline is simply an earlier JSON report. The diff compares, file by file,
the set of causes behind each score (score contribution sources), and the band.
A weekly job that reports only the change is one a team keeps running.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from cleanroom.models import SCHEMA_VERSION, FileReport


class BaselineError(ValueError):
    pass


@dataclass(frozen=True)
class Entry:
    band: str
    sources: frozenset[str]
    sha256: str
    score: int


def _sources(contributions: list[dict[str, Any]]) -> frozenset[str]:
    return frozenset(
        str(c["source"])
        for c in contributions
        if int(c.get("points", 0)) > 0 and not str(c.get("source", "")).startswith("cap:")
    )


def entry_of(report: FileReport) -> Entry:
    return Entry(
        band=report.band,
        sources=_sources([c.to_dict() for c in report.contributions]),
        sha256=report.sha256,
        score=report.risk_score,
    )


def load_report(path: Path) -> tuple[str, dict[str, Entry]]:
    """(started_at, {rel_path: Entry}) from a cleanroom JSON report."""
    try:
        doc = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise BaselineError(f"{path}: cannot read a cleanroom JSON report: {exc}") from None
    if not isinstance(doc, dict) or doc.get("tool") != "cleanroom":
        raise BaselineError(f"{path}: not a cleanroom JSON report")
    if doc.get("schema") != SCHEMA_VERSION:
        raise BaselineError(f"{path}: report schema {doc.get('schema')}, expected {SCHEMA_VERSION}")
    entries = {}
    for r in doc.get("reports", []):
        entries[str(r["rel_path"])] = Entry(
            band=str(r.get("band", "CLEAN")),
            sources=_sources(r.get("contributions", [])),
            sha256=str(r.get("sha256", "")),
            score=int(r.get("risk_score", 0)),
        )
    return str(doc.get("started_at", "?")), entries


@dataclass
class BaselineDiff:
    old: dict[str, Entry]
    old_started_at: str
    new_findings: int = 0
    files_with_new: int = 0
    resolved: int = 0
    unchanged: int = 0
    new_files: int = 0
    band_changes: list[tuple[str, str, str]] = field(default_factory=list)
    new_in: list[str] = field(default_factory=list)
    resolved_in: list[str] = field(default_factory=list)
    _seen: set[str] = field(default_factory=set)

    def add(self, rel_path: str, new: Entry) -> None:
        self._seen.add(rel_path)
        old = self.old.get(rel_path)
        if old is None:
            self.new_files += 1
            if new.sources:
                self.new_findings += len(new.sources)
                self.files_with_new += 1
                self.new_in.append(rel_path)
            return
        added = new.sources - old.sources
        if added:
            self.new_findings += len(added)
            self.files_with_new += 1
            self.new_in.append(rel_path)
        gone = old.sources - new.sources
        if gone:
            self.resolved += len(gone)
            self.resolved_in.append(rel_path)
        if old.band != new.band:
            self.band_changes.append((rel_path, old.band, new.band))
        elif not added and old.sources == new.sources:
            self.unchanged += 1

    def add_report(self, report: FileReport) -> None:
        self.add(report.rel_path, entry_of(report))

    @property
    def missing(self) -> list[str]:
        return sorted(set(self.old) - self._seen)

    def finish(self) -> None:
        for rel in self.missing:
            if self.old[rel].sources:
                self.resolved += len(self.old[rel].sources)
                self.resolved_in.append(rel)

    def lines(self, limit: int = 10) -> list[str]:
        date = self.old_started_at[:10]
        s = "s" if self.new_findings != 1 else ""
        fs = "s" if self.files_with_new != 1 else ""
        out = [
            f"vs baseline of {date}:",
            f"  + {self.new_findings:,} new finding{s} in {self.files_with_new:,} file{fs}",
            f"  - {self.resolved:,} finding{'s' if self.resolved != 1 else ''} resolved",
        ]
        n = len(self.band_changes)
        if n:
            out.append(f"  ~ {n:,} file{'s' if n != 1 else ''} changed band")
            for rel, a, b in sorted(self.band_changes)[:limit]:
                out.append(f"      {rel}  ({a} -> {b})")
            if n > limit:
                out.append(f"      … and {n - limit:,} more")
        out.append(f"  {self.unchanged:,} file{'s' if self.unchanged != 1 else ''} unchanged")
        if self.new_files:
            out.append(
                f"  {self.new_files:,} file{'s' if self.new_files != 1 else ''} not in the baseline"
            )
        if self.missing:
            m = len(self.missing)
            out.append(f"  {m:,} file{'s' if m != 1 else ''} from the baseline not in this scan")
        return out

    def to_dict(self) -> dict[str, Any]:
        return {
            "baseline_started_at": self.old_started_at,
            "new_findings": self.new_findings,
            "files_with_new_findings": self.files_with_new,
            "resolved_findings": self.resolved,
            "band_changes": [
                {"rel_path": rel, "from": a, "to": b} for rel, a, b in sorted(self.band_changes)
            ],
            "unchanged_files": self.unchanged,
            "new_files": self.new_files,
            "missing_files": len(self.missing),
            "files": {
                "new_findings": sorted(self.new_in),
                "resolved": sorted(self.resolved_in),
                "missing": self.missing,
            },
        }


def diff_reports(old_path: Path, new_path: Path) -> BaselineDiff:
    old_at, old = load_report(old_path)
    _, new = load_report(new_path)
    diff = BaselineDiff(old=old, old_started_at=old_at)
    for rel in sorted(new):
        diff.add(rel, new[rel])
    diff.finish()
    return diff
