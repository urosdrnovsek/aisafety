"""Walker, dispatcher and cache: the parts that make a scan safe, complete and repeatable."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from cleanroom.config import Config, ScanSettings
from cleanroom.pipeline import dispatcher as dispatcher_mod
from cleanroom.pipeline.dispatcher import Dispatcher, Job
from cleanroom.pipeline.walker import Candidate, Skipped, Walker, read_and_hash

from .conftest import UNSEEN_FIXTURES


def _walk(root: Path, settings: ScanSettings | None = None, targets=None):
    w = Walker(root, settings or ScanSettings())
    found = list(w.walk(targets or [root]))
    scanned = [f.rel_path for f in found if isinstance(f, Candidate)]
    skipped = {f.rel_path: f.reason for f in found if isinstance(f, Skipped)}
    return scanned, skipped


def _tree(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)


# ---- walker -----------------------------------------------------------------


def test_walk_is_sorted_and_counts_everything(tmp_path: Path) -> None:
    _tree(tmp_path, {"b.txt": "b", "a.md": "a", "sub/c.txt": "c", "sheet.xlsx": "x", "noext": "x"})
    scanned, skipped = _walk(tmp_path)
    assert scanned == ["a.md", "b.txt", "sub/c.txt"]
    assert skipped == {
        "noext": "not a scanned format (no extension)",
        "sheet.xlsx": "not a scanned format (.xlsx)",
    }


def test_ignore_rules(tmp_path: Path) -> None:
    _tree(
        tmp_path,
        {
            ".gitignore": "*.log.txt\nbuild/\n",
            "keep.txt": "k",
            "debug.log.txt": "x",
            "build/out.txt": "x",
            "docs/.gitignore": "draft-*.md\n!draft-final.md\n",
            "docs/draft-1.md": "x",
            "docs/draft-final.md": "x",
            "docs/.cleanroomignore": "private/\n",
            "docs/private/notes.txt": "x",
            "node_modules/pkg/readme.md": "x",
            "archive/old.txt": "x",
            "archive/keep.pdf": "x",
        },
    )
    scanned, skipped = _walk(tmp_path, ScanSettings(exclude=["archive/**"]))
    assert scanned == ["docs/draft-final.md", "keep.txt"]
    assert skipped["debug.log.txt"] == "excluded by ignore rules"
    assert "node_modules/pkg/readme.md" not in skipped  # built-in ignores are not even listed


def test_size_cap_is_reported_not_dropped(tmp_path: Path) -> None:
    (tmp_path / "big.txt").write_bytes(b"x" * 3 * 1024 * 1024)
    w = Walker(tmp_path, ScanSettings(max_file_size_mb=1))
    found = list(w.walk([tmp_path]))
    assert len(found) == 1 and isinstance(found[0], Skipped)
    assert found[0].report and found[0].reason == "larger than 1 MB"


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symlinks")
def test_symlinks(tmp_path: Path) -> None:
    root = tmp_path / "root"
    outside = tmp_path / "outside"
    _tree(root, {"real/a.txt": "a"})
    _tree(outside, {"secret.txt": "s"})
    (root / "link-to-file.txt").symlink_to(root / "real" / "a.txt")
    (root / "link-outside.txt").symlink_to(outside / "secret.txt")
    (root / "real" / "loop").symlink_to(root)  # a loop

    scanned, skipped = _walk(root)
    assert scanned == ["real/a.txt"]
    assert skipped["link-to-file.txt"] == "symbolic link (not followed)"

    scanned, skipped = _walk(root, ScanSettings(follow_symlinks=True))
    assert scanned == ["link-to-file.txt", "real/a.txt"]  # the loop ends, the target is read
    assert skipped["link-outside.txt"] == "outside the scan root"


def test_read_and_hash_refuses_escapes(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("hello")
    data, sha = read_and_hash(
        tmp_path / "a.txt", str(tmp_path), follow_symlinks=False, max_bytes=100
    )
    assert data == b"hello" and sha.startswith("2cf24dba")
    with pytest.raises(PermissionError):
        read_and_hash(
            tmp_path / "a.txt", str(tmp_path / "elsewhere"), follow_symlinks=False, max_bytes=100
        )
    # The walker's identity check: a file replaced after the walk is refused.
    ident = (os.stat(tmp_path / "a.txt").st_dev, os.stat(tmp_path / "a.txt").st_ino)
    read_and_hash(
        tmp_path / "a.txt", str(tmp_path), follow_symlinks=False, max_bytes=100, expect=ident
    )
    (tmp_path / "b.txt").write_text("other")
    os.replace(tmp_path / "b.txt", tmp_path / "a.txt")
    with pytest.raises(PermissionError, match="replaced"):
        read_and_hash(
            tmp_path / "a.txt", str(tmp_path), follow_symlinks=False, max_bytes=100, expect=ident
        )
    if hasattr(os, "symlink"):
        (tmp_path / "l.txt").symlink_to(tmp_path / "a.txt")
        with pytest.raises(OSError):
            read_and_hash(tmp_path / "l.txt", str(tmp_path), follow_symlinks=False, max_bytes=100)


# ---- dispatcher ---------------------------------------------------------------


def test_pool_keeps_order_and_mixes_ready_items() -> None:
    items = []
    for i in range(30):
        items.append(Job(f"f{i}.txt", f"line {i}\n".encode(), tag=i) if i % 3 else ("ready", i))
    d = Dispatcher(jobs=3, timeout=30)
    out = list(d.run(items))
    assert [x[0] for x in out] == items
    assert all(o is None for item, o in out if not isinstance(item, Job))
    assert all(o is not None and o.status == "ok" for item, o in out if isinstance(item, Job))


def test_pool_survives_a_crash_and_kills_a_hang(monkeypatch) -> None:
    from tests import helpers

    monkeypatch.setattr(dispatcher_mod, "_worker_main", helpers.misbehaving_worker)
    jobs = [
        Job(n, b"x", tag=n) for n in ("a.txt", "crash.txt", "b.txt", "hang.txt", "c.txt", "d.txt")
    ]
    d = Dispatcher(jobs=2, timeout=2)
    out = {item.tag: o for item, o in d.run(jobs)}
    assert out["crash.txt"].status == "crash"
    assert out["hang.txt"].status == "timeout"
    for name in ("a.txt", "b.txt", "c.txt", "d.txt"):
        assert out[name].status == "ok" and out[name].analysis.notes == [name]


def test_inline_mode_times_out() -> None:
    big = ("word " * 200 + "\n").encode() * 20000  # a few MB of text
    d = Dispatcher(jobs=1, timeout=0.05)
    [(_item, outcome)] = list(d.run([Job("big.txt", big)]))
    assert outcome.status == "timeout"


# ---- the whole pipeline -------------------------------------------------------


def _scan(root: Path, *, jobs: int = 1, cache: bool = True, cfg: Config | None = None):
    from cleanroom.analysis.injection.engine import load_ruleset
    from cleanroom.pipeline.scan import Scan, ScanOptions

    cfg = cfg or Config()
    scan = Scan(
        root,
        [root],
        cfg,
        load_ruleset(cfg.rules),
        ScanOptions(jobs=jobs, use_cache=cache, cache_path=root / ".cleanroom" / "cache.db"),
    )
    reports = list(scan.run())
    return scan, reports


@pytest.fixture()
def corpus(tmp_path: Path) -> Path:
    root = tmp_path / "corpus"
    for sub in ("positive", "negative"):
        shutil.copytree(UNSEEN_FIXTURES / sub, root / sub)
    shutil.copy(root / "positive" / "white_on_white.docx", root / "renamed-copy.docx")
    return root


def test_cache_makes_rescans_free_and_changes_nothing(corpus: Path) -> None:
    scan1, cold = _scan(corpus)
    assert scan1.summary.files_cached == 0
    scan2, warm = _scan(corpus)
    analysed = [r for r in warm if r.sha256 and r.status in ("scanned", "error")]
    assert scan2.summary.files_cached == len(analysed) > 50
    assert [r.to_dict() for r in cold] == [r.to_dict() for r in warm]
    # The renamed duplicate was already free on the first run (in-run memo).
    by_path = {r.rel_path: r for r in cold}
    assert (
        by_path["renamed-copy.docx"].risk_score
        == by_path["positive/white_on_white.docx"].risk_score
    )


def test_rule_change_invalidates_the_cache(corpus: Path) -> None:
    _scan(corpus)
    cfg = Config(
        rules=[
            {
                "id": "local.codeword",
                "category": "local",
                "severity": "high",
                "points": 30,
                "description": "Our codeword",
                "literals": ["blue pelican"],
                "examples": ["blue pelican"],
            }
        ]
    )
    scan, _ = _scan(corpus, cfg=cfg)
    assert scan.summary.files_cached == 0


def test_pool_and_inline_agree_byte_for_byte(corpus: Path) -> None:
    _, inline = _scan(corpus, jobs=1, cache=False)
    _, pooled = _scan(corpus, jobs=4, cache=False)
    assert json.dumps([r.to_dict() for r in inline]) == json.dumps([r.to_dict() for r in pooled])
