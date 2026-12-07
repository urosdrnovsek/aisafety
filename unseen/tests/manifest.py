"""Shared by the manifest test and tools/precision.py."""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

from unseen import ScanResult, Severity, scan_file

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

FIXTURES = Path(__file__).parent / "fixtures"


@dataclass
class Case:
    name: str
    file: str
    mechanisms: set[str] | None
    max_severity: str | None
    hidden_contains: str | None
    likely_injection: bool
    failed: bool

    @property
    def negative(self) -> bool:
        return self.file.startswith("negative/")


@dataclass
class Outcome:
    case: Case
    result: ScanResult
    problems: list[str] = field(default_factory=list)


def load() -> list[Case]:
    data = tomllib.loads((FIXTURES / "manifest.toml").read_text("utf-8"))
    cases = []
    for name, spec in data.items():
        mechs = spec.get("expect_mechanisms")
        cases.append(
            Case(
                name=name,
                file=spec["file"],
                mechanisms=set(mechs) if mechs is not None else None,
                max_severity=spec.get("expect_max_severity"),
                hidden_contains=spec.get("expect_hidden_contains"),
                likely_injection=bool(spec.get("expect_likely_injection", False)),
                failed=bool(spec.get("expect_failed", False)),
            )
        )
    return cases


def check(case: Case) -> Outcome:
    result = scan_file(FIXTURES / case.file)
    out = Outcome(case, result)
    if case.failed:
        if not result.failed:
            out.problems.append("expected the file to be refused, but it was scanned")
        return out
    if result.failed:
        out.problems.append(f"could not scan: {result.errors}")
        return out
    found = {f.mechanism for f in result.findings}
    if case.mechanisms is not None and found != case.mechanisms:
        out.problems.append(f"mechanisms {sorted(found)} != expected {sorted(case.mechanisms)}")
    worst = result.max_severity
    worst_name = worst.name if worst is not None else "NONE"
    if case.max_severity is not None and worst_name != case.max_severity:
        out.problems.append(f"max severity {worst_name} != expected {case.max_severity}")
    if case.negative and worst is not None and worst >= Severity.SUSPICIOUS:
        out.problems.append(f"negative fixture reached {worst.name}")
    if case.hidden_contains:
        pool = [f.span.text for f in result.findings if f.conceals]
        pool += [str(f.evidence.get("decoded", "")) for f in result.findings]
        haystack = " ".join(pool).casefold()
        if case.hidden_contains.casefold() not in haystack:
            out.problems.append(f"hidden text does not contain {case.hidden_contains!r}")
    if case.likely_injection and not any(f.likely_injection for f in result.findings):
        out.problems.append("no finding was tagged likely injection")
    return out
