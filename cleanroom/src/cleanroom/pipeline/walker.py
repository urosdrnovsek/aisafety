"""Discovery: which files to scan, in a stable order, and an account of the rest.

Each trap here has a test:
  - ignore rules: .gitignore syntax (nested files too), .cleanroomignore,
    a built-in list, and [scan] exclude;
  - symlinks: not followed by default. With follow_symlinks, every directory
    is tracked by (device, inode) so a loop cannot hang the scan, and targets
    outside the scan root are refused;
  - size caps: oversized files are reported as skipped, with the reason;
  - determinism: directory entries are sorted;
  - counting: every file seen is either scanned or counted under a reason.
"""

from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pathspec

from cleanroom.config import ScanSettings

BUILTIN_IGNORES = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        "__pycache__",
        "venv",
        ".venv",
        ".tox",
        ".nox",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".cleanroom",
        ".DS_Store",
    }
)
IGNORE_FILES = (".gitignore", ".cleanroomignore")


@dataclass(frozen=True)
class Candidate:
    path: Path
    rel_path: str
    size: int
    format: str
    # (st_dev, st_ino) when walked: the reader refuses a file that is no longer this one.
    identity: tuple[int, int] | None = None


@dataclass(frozen=True)
class Skipped:
    path: Path
    rel_path: str
    reason: str
    size: int = 0
    # True: worth a line of its own in reports (too large, unreadable).
    # False: only counted under its reason (wrong extension, symlink, ignored).
    report: bool = False


def _rel(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _under(real: str, root_real: str) -> bool:
    return real == root_real or real.startswith(root_real.rstrip(os.sep) + os.sep)


class _Ignores:
    """Ignore specs in force for one directory, deepest last."""

    def __init__(self, specs: list[tuple[str, pathspec.GitIgnoreSpec]]) -> None:
        self.specs = specs

    def child(self, dir_rel: str, dir_path: Path) -> _Ignores:
        added = []
        for name in IGNORE_FILES:
            f = dir_path / name
            try:
                if f.is_file() and not f.is_symlink():
                    lines = f.read_text("utf-8", errors="replace").splitlines()
                    added.append((dir_rel, pathspec.GitIgnoreSpec.from_lines(lines)))
            except OSError:
                continue
        return _Ignores(self.specs + added) if added else self

    def ignored(self, rel: str, is_dir: bool) -> bool:
        for base, spec in reversed(self.specs):  # the deepest decisive rule wins
            if base and not (rel == base or rel.startswith(base + "/")):
                continue
            local = rel[len(base) + 1 :] if base else rel
            result = spec.check_file(local + "/" if is_dir else local)
            if result.include is not None:
                return bool(result.include)
        return False


class Walker:
    def __init__(
        self,
        root: Path,
        settings: ScanSettings,
        extra_excludes: list[Path] | None = None,
    ) -> None:
        self.root = root
        self.root_real = os.path.realpath(root)
        self.settings = settings
        self.extensions = settings.extensions()
        self.max_bytes = int(settings.max_file_size_mb * 1024 * 1024)
        self.exclude = pathspec.GitIgnoreSpec.from_lines(settings.exclude)
        self.extra_excludes = [os.path.realpath(p) for p in (extra_excludes or [])]
        self._visited: set[tuple[int, int]] = set()

    def walk(self, targets: list[Path]) -> Iterator[Candidate | Skipped]:
        base = _Ignores([]).child("", self.root)
        for target in sorted(targets, key=lambda p: _rel(p, self.root)):
            rel = _rel(target, self.root)
            if target.is_dir() and not target.is_symlink():
                yield from self._dir(
                    target, rel if rel != "." else "", base, os.path.realpath(target)
                )
            else:
                yield from self._entry(target, rel, base, None)

    def _excluded(self, rel: str, real: str, is_dir: bool, ignores: _Ignores) -> bool:
        if any(_under(real, ex) for ex in self.extra_excludes):
            return True
        if self.exclude.match_file(rel + "/" if is_dir else rel):
            return True
        return ignores.ignored(rel, is_dir)

    def _dir(
        self, path: Path, rel: str, ignores: _Ignores, real: str
    ) -> Iterator[Candidate | Skipped]:
        try:
            st = path.stat()
        except OSError as exc:
            yield Skipped(path, rel or ".", f"unreadable folder: {exc.strerror}", report=True)
            return
        key = (st.st_dev, st.st_ino)
        if key in self._visited:
            return  # a symlink loop, or the same folder reached twice
        self._visited.add(key)
        ignores = ignores.child(rel, path) if rel else ignores
        try:
            with os.scandir(path) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError as exc:
            yield Skipped(path, rel or ".", f"unreadable folder: {exc.strerror}", report=True)
            return
        for entry in entries:
            if entry.name in BUILTIN_IGNORES:
                continue
            child_rel = f"{rel}/{entry.name}" if rel else entry.name
            yield from self._entry(Path(entry.path), child_rel, ignores, real)

    def _entry(
        self, path: Path, rel: str, ignores: _Ignores, parent_real: str | None
    ) -> Iterator[Candidate | Skipped]:
        try:
            lst = path.lstat()
        except OSError as exc:
            yield Skipped(path, rel, f"unreadable: {exc.strerror}", report=True)
            return
        is_link = stat.S_ISLNK(lst.st_mode)
        if is_link and not self.settings.follow_symlinks:
            yield Skipped(path, rel, "symbolic link (not followed)")
            return
        # Below a real folder, a name that is not a link resolves to folder/name:
        # realpath (one lstat per path component) is only needed for links.
        if is_link or parent_real is None:
            real = os.path.realpath(path)
        else:
            real = os.path.join(parent_real, path.name)
        if not _under(real, self.root_real):
            yield Skipped(path, rel, "outside the scan root", report=is_link)
            return
        try:
            st = path.stat() if is_link else lst
        except OSError as exc:
            yield Skipped(path, rel, f"unreadable: {exc.strerror}", report=True)
            return
        is_dir = stat.S_ISDIR(st.st_mode)
        if self._excluded(rel, real, is_dir, ignores):
            if not is_dir:
                yield Skipped(path, rel, "excluded by ignore rules")
            return
        if is_dir:
            yield from self._dir(path, rel, ignores, real)
            return
        if not stat.S_ISREG(st.st_mode):
            yield Skipped(path, rel, "not a regular file")
            return
        ext = path.suffix.lower()
        fmt = self.extensions.get(ext)
        if fmt is None:
            yield Skipped(path, rel, f"not a scanned format ({ext or 'no extension'})")
            return
        if st.st_size > self.max_bytes:
            yield Skipped(
                path,
                rel,
                f"larger than {self.settings.max_file_size_mb:g} MB",
                size=st.st_size,
                report=True,
            )
            return
        yield Candidate(path, rel, st.st_size, fmt, (st.st_dev, st.st_ino))


def read_and_hash(
    path: Path,
    root_real: str,
    *,
    follow_symlinks: bool,
    max_bytes: int,
    expect: tuple[int, int] | None = None,
) -> tuple[bytes, str]:
    """Read a file once, in 1 MB chunks, hashing as it goes. Returns (bytes, sha256).

    With `expect`, the (st_dev, st_ino) the walker saw under the scan root: the
    opened file must be that same file, so anything swapped in after the walk
    (a link, a renamed folder) is refused. Without it, the path is resolved and
    must lie under root_real. Unless following symlinks, the file is opened
    with O_NOFOLLOW.
    """
    import hashlib

    if expect is None:
        real = os.path.realpath(path)
        if not _under(real, root_real):
            raise PermissionError("resolves outside the scan root")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_CLOEXEC", 0)
    if not follow_symlinks:
        flags |= getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise PermissionError("not a regular file")
        if expect is not None and (st.st_dev, st.st_ino) != expect:
            raise PermissionError("replaced since the folder was walked")
        digest = hashlib.sha256()
        chunks = []
        total = 0
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError("grew past the size limit while being read")
            digest.update(chunk)
            chunks.append(chunk)
    return b"".join(chunks), digest.hexdigest()
