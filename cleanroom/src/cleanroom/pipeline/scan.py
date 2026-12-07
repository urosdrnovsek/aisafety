"""The pipeline: walker -> cache check -> dispatcher -> scoring -> FileReports, streamed.

    walker  ->  read + hash  ->  cache hit?  ->  dispatcher (unseen + rules)
                                                      |
                                    scoring + allowlist (always fresh)
                                                      |
                                          cache write -> reporters

Nothing here collects all FileReports. scan() yields them one at a time and
the reporters consume the stream, so memory stays flat whatever the corpus size.
"""

from __future__ import annotations

import os
import time
from collections import OrderedDict
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import unseen

from cleanroom import __version__
from cleanroom.analysis.injection.engine import RuleSet
from cleanroom.analysis.scoring import score_file
from cleanroom.config import Config
from cleanroom.models import (
    STATUS_ALLOWED,
    STATUS_ERROR,
    STATUS_SCANNED,
    STATUS_SKIPPED,
    STATUS_TIMEOUT,
    FileAnalysis,
    FileReport,
    ScanHeader,
    ScanSummary,
)
from cleanroom.pipeline.cache import Cache
from cleanroom.pipeline.dispatcher import Dispatcher, Job, Outcome
from cleanroom.pipeline.walker import Candidate, Skipped, Walker, read_and_hash

MEMO_SIZE = 2048  # recent analyses kept in memory, for duplicates within one run


def started_at() -> str:
    """Now, or SOURCE_DATE_EPOCH when set, for byte-identical reports."""
    epoch = os.environ.get("SOURCE_DATE_EPOCH")
    when = (
        datetime.fromtimestamp(int(epoch), tz=timezone.utc)
        if epoch and epoch.isdigit()
        else datetime.now(timezone.utc)
    )
    return when.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def reproducible() -> bool:
    return bool(os.environ.get("SOURCE_DATE_EPOCH"))


@dataclass
class ScanOptions:
    jobs: int = 1
    use_cache: bool = True
    cache_path: Path | None = None
    extra_excludes: list[Path] = field(default_factory=list)


@dataclass
class _Read:
    """A candidate read and hashed, waiting for its analysis."""

    candidate: Candidate
    sha256: str
    analysis: FileAnalysis | None = None  # set on a cache or memo hit
    cached: bool = False


@dataclass
class _Failed:
    candidate: Candidate | Skipped
    status: str
    error: str
    sha256: str = ""


class Scan:
    def __init__(
        self,
        root: Path,
        targets: list[Path],
        cfg: Config,
        ruleset: RuleSet,
        options: ScanOptions,
    ) -> None:
        self.root = root
        self.targets = targets
        self.cfg = cfg
        self.ruleset = ruleset
        self.options = options
        self.header = ScanHeader(
            started_at=started_at(),
            root=root.name or str(root),
            cleanroom_version=__version__,
            unseen_version=unseen.__version__,
            ruleset_version=ruleset.version,
            config=cfg.summary(),
        )
        self.summary = ScanSummary()
        self.cache = Cache(
            options.cache_path if options.use_cache else None,
            unseen_version=unseen.__version__,
            ruleset_version=ruleset.version,
            scanner_version=__version__,
            scanned_at=self.header.started_at,
        )
        self._memo: OrderedDict[str, FileAnalysis] = OrderedDict()
        self.warnings: list[str] = []

    # -- stage 1: walk, read, check the cache --------------------------------

    def _items(self) -> Iterator[object]:
        walker = Walker(self.root, self.cfg.scan, self.options.extra_excludes)
        root_real = os.path.realpath(self.root)
        max_bytes = int(self.cfg.scan.max_file_size_mb * 1024 * 1024)
        for found in walker.walk(self.targets):
            if isinstance(found, Skipped):
                if found.report:
                    yield _Failed(found, STATUS_SKIPPED, found.reason)
                else:
                    self.summary.skip(found.reason)
                continue
            try:
                data, sha = read_and_hash(
                    found.path,
                    root_real,
                    follow_symlinks=self.cfg.scan.follow_symlinks,
                    max_bytes=max_bytes,
                    expect=found.identity,
                )
            except (OSError, ValueError) as exc:
                yield _Failed(found, STATUS_ERROR, f"could not read: {exc}")
                continue
            hit = self._memo.get(sha)
            cached = False
            if hit is None:
                hit = self.cache.get(sha)
                cached = hit is not None
            if hit is not None:
                yield _Read(found, sha, hit, cached=cached)
            else:
                yield Job(found.path.name, data, tag=_Read(found, sha))

    # -- stage 2: analysis results become reports ----------------------------

    def run(self) -> Iterator[FileReport]:
        started = time.monotonic()
        dispatcher = Dispatcher(
            jobs=self.options.jobs,
            timeout=self.cfg.scan.timeout_seconds,
            user_rules=self.cfg.rules,
            memory_limit_mb=self.cfg.scan.memory_limit_mb,
        )
        try:
            for item, outcome in dispatcher.run(self._items()):
                report = self._report(item, outcome)
                self._count(report)
                yield report
        finally:
            self.cache.close()
            if self.cache.warning:
                self.warnings.append(self.cache.warning)
            self.summary.duration_ms = (
                0 if reproducible() else round((time.monotonic() - started) * 1000)
            )

    def _report(self, item: object, outcome: Outcome | None) -> FileReport:
        if isinstance(item, _Failed):
            return self._failed_report(item)
        if isinstance(item, Job):
            read: _Read = item.tag
            assert outcome is not None
            if outcome.status == "ok" and outcome.analysis is not None:
                read.analysis = outcome.analysis
                self.cache.put(read.sha256, outcome.analysis)
                self._remember(read.sha256, outcome.analysis)
                return self._scored(read, outcome.analysis, outcome.duration_ms)
            status = STATUS_TIMEOUT if outcome.status == "timeout" else STATUS_ERROR
            return self._scored(
                read,
                None,
                outcome.duration_ms,
                status=status,
                error=outcome.error,
                crashed=outcome.status == "crash",
            )
        assert isinstance(item, _Read) and item.analysis is not None
        if item.cached:
            self.summary.files_cached += 1
        return self._scored(item, item.analysis, item.analysis.duration_ms)

    def _remember(self, sha: str, analysis: FileAnalysis) -> None:
        self._memo[sha] = analysis
        if len(self._memo) > MEMO_SIZE:
            self._memo.popitem(last=False)

    def _scored(
        self,
        read: _Read,
        analysis: FileAnalysis | None,
        duration_ms: int,
        *,
        status: str | None = None,
        error: str | None = None,
        crashed: bool = False,
    ) -> FileReport:
        c = read.candidate
        if status is None:
            assert analysis is not None
            status = STATUS_ERROR if analysis.failed else STATUS_SCANNED
            if analysis.failed:
                error = "; ".join(analysis.errors) or "could not read the file"
        score = score_file(
            analysis,
            status=status,
            rel_path=c.rel_path,
            sha256=read.sha256,
            cfg=self.cfg,
            ruleset=self.ruleset,
            crashed=crashed,
        )
        if score.file_allowed:
            self.summary.files_allowed += 1
            if status == STATUS_SCANNED:
                status = STATUS_ALLOWED  # scanned, then silenced by a sha256 entry
        return FileReport(
            path=str(c.path),
            rel_path=c.rel_path,
            sha256=read.sha256,
            size_bytes=c.size,
            format=analysis.format if analysis else c.format,
            status=status,
            risk_score=score.score,
            band=score.band,
            contributions=score.contributions,
            findings=analysis.findings if analysis else [],
            signatures=score.signatures,
            error=error,
            duration_ms=0 if reproducible() else duration_ms,
            hits=analysis.hits if analysis else [],
            suppressed=score.suppressed,
            notes=analysis.notes if analysis else [],
            uncapped_score=score.uncapped,
        )

    def _failed_report(self, item: _Failed) -> FileReport:
        c = item.candidate
        return FileReport(
            path=str(c.path),
            rel_path=c.rel_path,
            sha256=item.sha256,
            size_bytes=c.size,
            format=getattr(c, "format", "unknown"),
            status=item.status,
            risk_score=0,
            band="CLEAN",
            contributions=[],
            findings=[],
            signatures=[],
            error=item.error,
            duration_ms=0,
        )

    def _count(self, r: FileReport) -> None:
        s = self.summary
        s.files_seen += 1
        if r.status == STATUS_SKIPPED:
            s.files_skipped += 1
            s.skipped_reasons[r.error or "skipped"] = (
                s.skipped_reasons.get(r.error or "skipped", 0) + 1
            )
        elif r.status == STATUS_ERROR:
            s.files_errored += 1
        elif r.status == STATUS_TIMEOUT:
            s.files_timed_out += 1
        if r.status in (STATUS_SCANNED, STATUS_TIMEOUT) or (r.status == STATUS_ERROR and r.sha256):
            s.files_scanned += 1
        s.band_counts[r.band] = s.band_counts.get(r.band, 0) + 1
        s.suppressed_findings += r.suppressed_count
