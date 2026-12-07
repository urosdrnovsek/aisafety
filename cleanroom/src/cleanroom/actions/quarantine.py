"""Quarantine: move flagged files aside, reversibly. Never edit them.

- A file moves with one rename, never copy-then-delete. If the quarantine
  folder is on another filesystem, the whole operation is refused up front.
- Relative paths are preserved inside the quarantine folder.
- manifest.json records the original path, hash, score, band, reasons and time.
- Before moving, each file is hashed again. A file that changed since the
  scan is left where it is.
- More than max_files moves need an explicit yes. A runaway rule that
  relocates four thousand files is an incident.
- restore puts everything back, using the manifest.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cleanroom.models import FileReport, band_index

MANIFEST = "manifest.json"


class QuarantineError(RuntimeError):
    pass


@dataclass
class Planned:
    rel_path: str
    path: str
    sha256: str
    score: int
    band: str
    reasons: list[str]

    @classmethod
    def from_report(cls, r: FileReport) -> Planned:
        return cls(
            rel_path=r.rel_path,
            path=r.path,
            sha256=r.sha256,
            score=r.risk_score,
            band=r.band,
            reasons=[f"+{c.points} {c.detail}" for c in r.contributions if c.points > 0],
        )


@dataclass
class Outcome:
    moved: list[str] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (rel_path, why)
    manifest: Path | None = None


def qualifies(report: FileReport, band: str) -> bool:
    return report.status == "scanned" and band_index(report.band) >= band_index(band)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _read_manifest(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"tool": "cleanroom", "entries": []}
    try:
        doc = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError) as exc:
        raise QuarantineError(f"{path}: unreadable manifest: {exc}") from None
    if not isinstance(doc, dict) or not isinstance(doc.get("entries"), list):
        raise QuarantineError(f"{path}: not a cleanroom quarantine manifest")
    return doc


def _write_manifest(path: Path, doc: dict[str, Any]) -> None:
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=True) + "\n", "utf-8")
    os.replace(tmp, path)


def _device(path: Path) -> int:
    probe = path
    while not probe.exists():
        probe = probe.parent
    return probe.stat().st_dev


def quarantine(
    planned: list[Planned], qdir: Path, root: Path, *, max_files: int, yes: bool
) -> Outcome:
    if not planned:
        return Outcome()
    if len(planned) > max_files and not yes:
        raise QuarantineError(
            f"{len(planned)} files would move, more than the limit of {max_files}. "
            "Check the report first, then rerun with --yes (or raise --quarantine-max)."
        )
    qdir = qdir.resolve()
    root = root.resolve()
    devices = {_device(Path(p.path)) for p in planned}
    if devices != {_device(qdir)}:
        raise QuarantineError(
            f"{qdir} is on a different filesystem from the files: a move there would be a "
            "copy and a delete. Choose a quarantine folder on the same filesystem."
        )
    qdir.mkdir(parents=True, exist_ok=True)
    manifest_path = qdir / MANIFEST
    doc = _read_manifest(manifest_path)
    doc["root"] = str(root)
    out = Outcome(manifest=manifest_path)
    for p in planned:
        src = Path(p.path)
        dst = qdir / p.rel_path
        try:
            if not src.is_file() or src.is_symlink():
                out.skipped.append((p.rel_path, "no longer a regular file"))
                continue
            if _sha256(src) != p.sha256:
                out.skipped.append((p.rel_path, "changed since it was scanned"))
                continue
            if dst.exists():
                out.skipped.append((p.rel_path, "already in the quarantine folder"))
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.rename(src, dst)
        except OSError as exc:
            out.skipped.append((p.rel_path, f"could not move: {exc.strerror or exc}"))
            continue
        out.moved.append(p.rel_path)
        doc["entries"].append(
            {
                "original": p.rel_path,
                "quarantined": p.rel_path,
                **{k: v for k, v in asdict(p).items() if k not in ("rel_path", "path")},
                "moved_at": _now(),
            }
        )
    _write_manifest(manifest_path, doc)
    return out


def restore(manifest_path: Path) -> Outcome:
    doc = _read_manifest(manifest_path)
    root = Path(str(doc.get("root", "")))
    if not root.is_dir():
        raise QuarantineError(f"the original folder {root} no longer exists")
    qdir = manifest_path.parent
    out = Outcome(manifest=manifest_path)
    remaining = []
    for e in doc["entries"]:
        src = qdir / e["quarantined"]
        dst = root / e["original"]
        rel = str(e["original"])
        try:
            if not src.is_file():
                out.skipped.append((rel, "missing from the quarantine folder"))
                remaining.append(e)
                continue
            if dst.exists():
                out.skipped.append((rel, "a file already exists at the original path"))
                remaining.append(e)
                continue
            if e.get("sha256") and _sha256(src) != e["sha256"]:
                out.skipped.append((rel, "changed while in quarantine"))
                remaining.append(e)
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.rename(src, dst)
            out.moved.append(rel)
        except OSError as exc:
            out.skipped.append((rel, f"could not move back: {exc.strerror or exc}"))
            remaining.append(e)
    doc["entries"] = remaining
    _write_manifest(manifest_path, doc)
    return out
