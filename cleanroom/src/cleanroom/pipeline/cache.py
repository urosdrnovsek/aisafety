"""The content-hash cache: SQLite, keyed by sha256 plus every version that matters.

Renamed and duplicated files come back free, because the key is the content.
A new Unseen, a changed rule file (its hash is in ruleset_version) or a new
cleanroom version misses the cache automatically: no migrations.

Only the parent process touches the database. Workers never do.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
from pathlib import Path

from cleanroom.models import FileAnalysis

SCHEMA = """
CREATE TABLE IF NOT EXISTS results (
  sha256          TEXT NOT NULL,
  unseen_version  TEXT NOT NULL,
  ruleset_version TEXT NOT NULL,
  scanner_version TEXT NOT NULL,
  scanned_at      TEXT NOT NULL,
  payload         TEXT NOT NULL,
  PRIMARY KEY (sha256, unseen_version, ruleset_version, scanner_version)
)
"""
BATCH = 200


class Cache:
    def __init__(
        self,
        path: Path | None,
        *,
        unseen_version: str,
        ruleset_version: str,
        scanner_version: str,
        scanned_at: str,
    ) -> None:
        self.path = path
        self.key = (unseen_version, ruleset_version, scanner_version)
        self.scanned_at = scanned_at
        self.pending: list[tuple[str, str]] = []
        self.warning: str | None = None
        self.db: sqlite3.Connection | None = None
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            self.db = sqlite3.connect(str(path), isolation_level=None)
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=NORMAL")
            self.db.execute(SCHEMA)
        except (sqlite3.Error, OSError) as exc:
            self.warning = f"cache disabled: {path}: {exc}"
            self.db = None

    @property
    def enabled(self) -> bool:
        return self.db is not None

    def get(self, sha256: str) -> FileAnalysis | None:
        if self.db is None:
            return None
        try:
            row = self.db.execute(
                "SELECT payload FROM results WHERE sha256=? AND unseen_version=? "
                "AND ruleset_version=? AND scanner_version=?",
                (sha256, *self.key),
            ).fetchone()
            return FileAnalysis.from_dict(json.loads(row[0])) if row else None
        except (sqlite3.Error, ValueError, TypeError, KeyError) as exc:
            self.warning = f"cache read failed, scanning instead: {exc}"
            return None

    def put(self, sha256: str, analysis: FileAnalysis) -> None:
        if self.db is None:
            return
        payload = json.dumps(analysis.to_dict(), ensure_ascii=True, sort_keys=True)
        self.pending.append((sha256, payload))
        if len(self.pending) >= BATCH:
            self.flush()

    def flush(self) -> None:
        if self.db is None or not self.pending:
            return
        try:
            self.db.execute("BEGIN")
            self.db.executemany(
                "INSERT OR REPLACE INTO results VALUES (?, ?, ?, ?, ?, ?)",
                [(sha, *self.key, self.scanned_at, payload) for sha, payload in self.pending],
            )
            self.db.execute("COMMIT")
        except sqlite3.Error as exc:
            self.warning = f"cache write failed: {exc}"
            with contextlib.suppress(sqlite3.Error):
                self.db.execute("ROLLBACK")
        self.pending = []

    def clear(self) -> int:
        if self.db is None:
            return 0
        n = self.db.execute("SELECT COUNT(*) FROM results").fetchone()[0]
        self.db.execute("DELETE FROM results")
        return int(n)

    def close(self) -> None:
        self.flush()
        if self.db is not None:
            self.db.close()
            self.db = None
