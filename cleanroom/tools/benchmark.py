"""Build a synthetic corpus of N files and time a cold and a warm scan.

    uv run python tools/benchmark.py --files 10000
    uv run python tools/benchmark.py --files 50000 --jobs 8

The corpus is the demo corpus repeated with small per-copy changes, so every
file has a different hash and the cache cannot cheat on the cold run. About
one file in six is poisoned, far more than any real folder, which makes this
a pessimistic test of scoring and reporting.

Prints a Markdown table for the README, with the machine it ran on.
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from cleanroom.demo.generate import generate


def build(root: Path, n: int) -> int:
    seed = root.parent / "seed"
    generate(seed)
    files = sorted(p for p in seed.rglob("*") if p.is_file())
    written = 0
    copy = 0
    while written < n:
        for src in files:
            if written >= n:
                break
            rel = src.relative_to(seed)
            dst = root / f"batch-{copy // 50:04d}" / f"copy-{copy:05d}" / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            data = src.read_bytes()
            if src.suffix in (".txt", ".md", ".html"):
                data += (
                    f"\n<!-- copy {copy} -->\n".encode()
                    if src.suffix == ".html"
                    else f"\nCopy {copy}.\n".encode()
                )
            elif src.suffix == ".pdf":
                data += f"\n% copy {copy}\n".encode()
            # .docx copies stay byte-identical within a copy set but differ across names;
            # make them differ by appending to the zip comment.
            elif src.suffix == ".docx":
                import zipfile

                shutil.copyfile(src, dst)
                with zipfile.ZipFile(dst, "a") as zf:
                    zf.comment = f"copy {copy}".encode()
                written += 1
                continue
            dst.write_bytes(data)
            written += 1
        copy += 1
    return written


def cpu_name() -> str:
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or platform.machine()


def run(root: Path, jobs: int, cache_dir: Path) -> float:
    start = time.perf_counter()
    done = subprocess.run(
        [sys.executable, "-m", "cleanroom", "scan", str(root), "-q", "--no-progress",
         "--jobs", str(jobs), "--cache-dir", str(cache_dir), "--fail-on", "never"],
        stdout=subprocess.DEVNULL,
    )  # fmt: skip
    if done.returncode not in (0, 3):  # 3: some files unreadable, as the demo corpus intends
        raise SystemExit(f"scan failed with exit status {done.returncode}")
    return time.perf_counter() - start


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--files", type=int, default=10_000)
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 1)
    ap.add_argument("--keep", type=Path, help="build the corpus here and keep it")
    args = ap.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="cleanroom-bench-"))
    try:
        root = (args.keep or tmp / "corpus").resolve()
        t0 = time.perf_counter()
        n = build(root, args.files)
        size = sum(p.stat().st_size for p in root.rglob("*") if p.is_file())
        print(
            f"built {n:,} files ({size / 1e6:.0f} MB) in {time.perf_counter() - t0:.0f}s",
            file=sys.stderr,
        )
        cache = tmp / "cache"
        cold = run(root, args.jobs, cache)
        warm = run(root, args.jobs, cache)
        mem = (
            os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30
            if hasattr(os, "sysconf")
            else 0
        )
        print("\n| files | jobs | cold scan | warm scan (cache) | files/s cold |")
        print("|---:|---:|---:|---:|---:|")
        print(f"| {n:,} | {args.jobs} | {cold:.1f} s | {warm:.1f} s | {n / cold:,.0f} |")
        print(f"\n{cpu_name()}, {os.cpu_count()} threads, {mem:.0f} GB RAM, "
              f"{platform.system()} {platform.release().split('-')[0]}, Python {platform.python_version()}, "
              f"{size / 1e6:.0f} MB of documents.")  # fmt: skip
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
