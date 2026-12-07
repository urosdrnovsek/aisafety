"""The terminal report: summary first, worst files after, capped at 20.

Document text reaches the terminal only as rich Text objects. Markup in it is
never interpreted, and invisible or control characters become labelled pills.
"""

from __future__ import annotations

from typing import Any

from rich.console import Console
from rich.table import Table
from rich.text import Text
from unseen.core.text import safe_display

from cleanroom.models import BANDS, FileReport, ScanHeader, ScanSummary
from cleanroom.report.base import TopN
from cleanroom.report.present import ExcerptPolicy

BAND_STYLE = {
    "QUARANTINE": "bold white on red",
    "REVIEW": "bold red",
    "NOTICE": "yellow",
    "CLEAN": "green",
}
PILL = "black on yellow"


def safe(text: str, style: str = "") -> Text:
    out = Text(style=style)
    for piece, is_pill in safe_display(text):
        out.append(f"[{piece}]" if is_pill else piece, style=PILL if is_pill else "")
    return out


class ConsoleReporter:
    def __init__(
        self,
        console: Console,
        policy: ExcerptPolicy,
        *,
        top: int = 20,
        quiet: bool = False,
        report_hint: str | None = None,
    ) -> None:
        self.console = console
        self.policy = policy
        self.quiet = quiet
        self.top = TopN(top)
        self.flagged = 0
        self.problems = TopN(10)
        self.report_hint = report_hint
        self.header: ScanHeader | None = None

    def start(self, header: ScanHeader) -> None:
        self.header = header

    def add(self, report: FileReport) -> None:
        if report.band != "CLEAN":
            self.flagged += 1
            self.top.add(report)
        if report.status in ("error", "timeout") or (report.status == "skipped" and report.error):
            self.problems.add(report)

    def finish(self, summary: ScanSummary, extra: dict[str, Any]) -> None:
        c = self.console
        h = self.header
        assert h is not None
        c.print(
            Text.assemble(
                ("cleanroom ", "bold"),
                f"{h.cleanroom_version}  ·  rules {h.ruleset_version}  ·  "
                f"unseen {h.unseen_version}",
            )
        )
        cached = f", {summary.files_cached} from cache" if summary.files_cached else ""
        c.print(
            Text.assemble(
                "Scanned ",
                safe(h.root, "bold"),
                f": {summary.files_seen:,} files seen, {summary.files_scanned:,} scanned{cached}, "
                f"{summary.files_errored + summary.files_timed_out:,} unreadable, "
                f"{summary.files_skipped:,} skipped",
            )
        )
        for reason, n in sorted(summary.skipped_reasons.items(), key=lambda kv: (-kv[1], kv[0])):
            c.print(Text(f"  skipped {n:,}: {reason}", style="dim"))

        bands = Table.grid(padding=(0, 2))
        bands.add_column(justify="left")
        bands.add_column(justify="right")
        for band in reversed(BANDS):
            n = summary.band_counts.get(band, 0)
            bands.add_row(Text(band, style=BAND_STYLE[band] if n else "dim"), f"{n:,}")
        c.print()
        c.print(bands)

        for line in extra.get("baseline_lines", []):
            c.print(line, highlight=False, markup=False)

        if not self.quiet:
            for report in self.top.sorted():
                c.print()
                self._file(report)
            more = self.flagged - len(self.top)
            if more > 0:
                hint = (
                    f": see {self.report_hint}"
                    if self.report_hint
                    else " (write a full report with -o report.html)"
                )
                c.print(Text(f"\n… and {more:,} more flagged files{hint}", style="dim"))
            if self.problems.total:
                c.print(Text("\nCould not scan", style="bold"))
                for r in self.problems.sorted():
                    c.print(
                        Text.assemble(
                            "  ", safe(r.rel_path), Text(f"  {r.status}: {r.error}", style="dim")
                        )
                    )
                if self.problems.total > len(self.problems):
                    c.print(
                        Text(
                            f"  … and {self.problems.total - len(self.problems)} more", style="dim"
                        )
                    )

        c.print()
        suppressed = summary.suppressed_findings
        c.print(
            Text(
                f"Suppressed by the allowlist: {suppressed:,} "
                f"finding{'s' if suppressed != 1 else ''}"
                + (f" ({summary.files_allowed} whole files)" if summary.files_allowed else ""),
                style="dim" if not suppressed else "",
            )
        )
        for warning in extra.get("warnings", []):
            c.print(Text(f"warning: {warning}", style="yellow"))

    def _file(self, r: FileReport) -> None:
        c = self.console
        width = max(20, min(c.width, 100) - 24)
        head = Table.grid(expand=False)
        head.add_column(width=width, no_wrap=True, overflow="ellipsis")
        head.add_column(justify="right", width=10)
        head.add_column(justify="left", width=13)
        head.add_row(
            safe(r.rel_path, "bold"),
            Text(f"score {r.risk_score}"),
            Text(f" {r.band}", style=BAND_STYLE[r.band]),
        )
        c.print(head)
        for contrib in r.contributions:
            sign = "+" if contrib.points >= 0 else "-"
            c.print(
                Text.assemble((f"  {sign}{abs(contrib.points):>3}  ", "bold"), safe(contrib.detail))
            )
        if r.uncapped_score > 100:
            c.print(Text(f"  ----\n  = {r.uncapped_score} -> capped at 100", style="dim"))
        best = max(r.hits, key=lambda h: (h.points, h.context), default=None) if r.hits else None
        if best is not None and best.rule_id in r.signatures:
            before, match, after, _ = self.policy.hit(best)
            quote = Text("  > ", style="dim")
            quote.append_text(safe(before, "dim"))
            quote.append_text(safe(match, "bold reverse"))
            quote.append_text(safe(after, "dim"))
            c.print(quote)
        if r.suppressed:
            c.print(Text(f"  ({len(r.suppressed)} suppressed by the allowlist)", style="dim"))
        if r.error:
            c.print(Text.assemble(("  note: ", "dim"), safe(r.error, "dim")))
