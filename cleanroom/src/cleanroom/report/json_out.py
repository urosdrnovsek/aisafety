"""JSON output, schema 1: the ScanReport, streamed one FileReport at a time.

The header goes first, the reports follow as they finish, and the counters
come last, because they are only known at the end. Readers should not depend
on key order. Output is ASCII-only, so invisible characters are visible as
escapes.
"""

from __future__ import annotations

import json
from typing import IO, Any

from cleanroom.models import FileReport, ScanHeader, ScanSummary
from cleanroom.report.present import ExcerptPolicy, report_dict


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, sort_keys=False)


class JsonReporter:
    def __init__(self, out: IO[str], policy: ExcerptPolicy) -> None:
        self.out = out
        self.policy = policy
        self.first = True

    def start(self, header: ScanHeader) -> None:
        h = header.to_dict()
        self.out.write("{\n")
        self.out.write(f'  "schema": {h["schema"]},\n')
        self.out.write('  "tool": "cleanroom",\n')
        for key in ("started_at", "root", "cleanroom_version", "unseen_version", "ruleset_version"):
            self.out.write(f'  "{key}": {_dump(h[key])},\n')
        self.out.write(f'  "config": {_dump(h["config"])},\n')
        self.out.write('  "reports": [')

    def add(self, report: FileReport) -> None:
        self.out.write("\n    " if self.first else ",\n    ")
        self.first = False
        self.out.write(_dump(report_dict(report, self.policy)))

    def finish(self, summary: ScanSummary, extra: dict[str, Any]) -> None:
        self.out.write("\n  ]" if not self.first else "]")
        s = summary.to_dict()
        for key, value in s.items():
            self.out.write(f",\n  {_dump(key)}: {_dump(value)}")
        if extra.get("baseline"):
            self.out.write(f',\n  "baseline": {_dump(extra["baseline"])}')
        self.out.write(f',\n  "warnings": {_dump(extra.get("warnings", []))}')
        self.out.write("\n}\n")
        self.out.flush()
