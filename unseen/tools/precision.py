"""Run the whole fixture corpus and print true positives, false positives and misses per detector.

    make precision        (or: uv run python tools/precision.py)

Exit status 1 when anything on the negative corpus reaches SUSPICIOUS, or any
fixture disagrees with the manifest. Do not tag a release unless this passes.
"""

from __future__ import annotations

import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rich.console import Console
from rich.table import Table
from tests.manifest import check, load

from unseen import Severity


def main() -> int:
    console = Console(highlight=False)
    tp: Counter[str] = Counter()
    fp: Counter[str] = Counter()
    missed: Counter[str] = Counter()
    detector_of: dict[str, str] = {}
    negative_alarms: list[str] = []
    problems: dict[str, list[str]] = defaultdict(list)

    for case in load():
        outcome = check(case)
        if outcome.problems:
            problems[case.name] = outcome.problems
        if case.failed:
            continue
        found = {f.mechanism for f in outcome.result.findings}
        for f in outcome.result.findings:
            detector_of[f.mechanism] = f.detector
            if case.negative and f.severity >= Severity.SUSPICIOUS:
                negative_alarms.append(f"{case.file}: {f.mechanism} {f.severity.name}")
        expected = case.mechanisms or set()
        for m in found & expected:
            tp[m] += 1
        for m in found - expected:
            fp[m] += 1
        for m in expected - found:
            missed[m] += 1

    per_detector: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    for counter, idx in ((tp, 0), (fp, 1), (missed, 2)):
        for mechanism, n in counter.items():
            per_detector[detector_of.get(mechanism, "?")][idx] += n

    table = Table(title="Detection on the fixture corpus", show_lines=False)
    table.add_column("detector")
    table.add_column("true positives", justify="right")
    table.add_column("false positives", justify="right")
    table.add_column("missed", justify="right")
    for name in sorted(per_detector):
        a, b, c = per_detector[name]
        table.add_row(
            name, str(a), str(b) if not b else f"[red]{b}[/]", str(c) if not c else f"[red]{c}[/]"
        )
    console.print(table)

    if negative_alarms:
        console.print("[bold red]Negative corpus raised alarms:[/]")
        for line in negative_alarms:
            console.print(f"  {line}", markup=False)
    for name, issues in problems.items():
        console.print(f"[red]{name}[/]: " + "; ".join(issues))

    ok = not negative_alarms and not problems
    console.print("[bold green]OK to release[/]" if ok else "[bold red]Do not release[/]")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
