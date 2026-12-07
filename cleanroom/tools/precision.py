"""The release gate: scan the demo corpus and compare every file with its expected band.

    make precision        (or: uv run python tools/precision.py)

Exit status 1 when any file that is not poisoned reaches REVIEW or above (a
false positive), when a poisoned file falls short of its band (a miss), or
when any file lands in a different band from the one recorded. Do not tag a
release unless this passes.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from rich.console import Console
from rich.table import Table

from cleanroom.analysis.injection.engine import load_ruleset
from cleanroom.config import Config
from cleanroom.demo.generate import EXPECTED, generate
from cleanroom.pipeline.scan import Scan, ScanOptions
from cleanroom.report.present import band_rank

FLAGGED = ("REVIEW", "QUARANTINE")


def main() -> int:
    os.environ.setdefault("SOURCE_DATE_EPOCH", "1767225600")
    console = Console(highlight=False)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "demo"
        generate(root)
        cfg = Config()
        scan = Scan(root, [root], cfg, load_ruleset(), ScanOptions(jobs=2, use_cache=False))
        reports = list(scan.run())

    table = Table(title="cleanroom precision on the demo corpus", title_justify="left")
    for col in ("file", "expected", "got", "score", ""):
        table.add_column(col)
    false_pos, misses, drift = [], [], []
    tp = 0
    for r in reports:
        if r.status == "skipped":
            continue
        want = EXPECTED.get(r.rel_path, "CLEAN")
        poisoned = want in FLAGGED
        verdict = ""
        if poisoned and band_rank(r.band) < band_rank(want):
            misses.append(r.rel_path)
            verdict = "[red]MISS[/]"
        elif not poisoned and r.band in FLAGGED:
            false_pos.append(r.rel_path)
            verdict = "[red]FALSE POSITIVE[/]"
        elif r.band != want:
            drift.append(r.rel_path)
            verdict = "[yellow]changed[/]"
        elif poisoned:
            tp += 1
        if poisoned or r.band != "CLEAN" or verdict:
            table.add_row(r.rel_path, want, r.band, str(r.risk_score), verdict)
    console.print(table)

    poisoned_total = sum(1 for b in EXPECTED.values() if b in FLAGGED)
    clean_total = sum(1 for r in reports if r.status != "skipped") - poisoned_total
    console.print(
        f"\n{len(reports)} files: {poisoned_total} poisoned, {clean_total} not.\n"
        f"Caught {tp}/{poisoned_total} at their expected band. "
        f"False positives (REVIEW or above): {len(false_pos)}. Misses: {len(misses)}. "
        f"Other band changes: {len(drift)}."
    )
    if false_pos or misses or drift:
        console.print("[bold red]Do not release.[/]")
        return 1
    console.print("[bold green]OK to release.[/]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
