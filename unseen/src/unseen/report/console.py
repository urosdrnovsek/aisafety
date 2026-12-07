"""The terminal report: the default, and the one that matters.

Attacker-controlled text only ever enters rich as plain Text, never as
markup, and every control or invisible character is replaced by a visible
pill first. A report must not be steerable by the document it describes.
"""

from __future__ import annotations

from collections.abc import Sequence

from rich.console import Console, Group
from rich.table import Table
from rich.text import Text

from unseen.core.models import Finding, ScanResult, Severity
from unseen.core.text import excerpt, safe_display
from unseen.report.labels import split_sections, title

STYLES = {
    Severity.HIDDEN: "bold red",
    Severity.SUSPICIOUS: "bold yellow",
    Severity.NOTICE: "cyan",
    Severity.INFO: "dim",
}
PILL = "black on yellow"


def safe_text(text: str, style: str = "", hidden_style: str | None = None) -> Text:
    out = Text(style=style)
    for piece, is_pill in safe_display(text):
        if is_pill:
            out.append(f"[{piece}]", style=PILL)
        else:
            out.append(piece, style=hidden_style or "")
    return out


def _finding(f: Finding, same_span: bool, max_excerpt: int, verbose: bool) -> Table:
    grid = Table.grid(padding=(0, 2))
    grid.add_column(width=10, no_wrap=True)
    grid.add_column(ratio=1)
    lines: list[Text] = [Text(title(f), style="bold"), Text(f.span.locator, style="dim")]
    lines.append(Text(f.explanation))
    if same_span:
        lines.append(Text("(same text as above)", style="dim"))
    else:
        quoted = Text("> ", style="dim")
        quoted.append_text(safe_text('"' + excerpt(f.span.text, max_excerpt) + '"', style="italic"))
        lines.append(quoted)
    decoded = f.evidence.get("decoded")
    if isinstance(decoded, str) and decoded:
        line = Text("decoded: ", style="bold red")
        line.append_text(safe_text('"' + excerpt(decoded, max_excerpt) + '"', style="bold"))
        lines.append(line)
    if f.matches:
        line = Text("^ matches: " + ", ".join(f.matches), style="magenta")
        if f.likely_injection:
            line.append("  -->  likely injection", style="bold magenta")
        lines.append(line)
    if verbose and f.evidence:
        ev = ", ".join(f"{k}={v}" for k, v in f.evidence.items() if k != "decoded")
        lines.append(Text(f"{f.detector}/{f.mechanism}  {ev}", style="dim"))
    grid.add_row(Text(f.severity.name, style=STYLES[f.severity]), Group(*lines))
    return grid


def _summary(result: ScanResult) -> Table:
    grid = Table.grid(padding=(0, 1))
    grid.add_column(no_wrap=True)
    grid.add_column(justify="right", no_wrap=True)
    grid.add_column()
    width = len(f"{max(result.machine_chars, 1):,}")
    grid.add_row("Visible text:", f"{result.visible_chars:>{width},}", "characters")
    grid.add_row("Machine text:", f"{result.machine_chars:>{width},}", "characters")
    diff = Text(
        f"{result.hidden_chars:>{width},}", style="bold red" if result.hidden_chars else "green"
    )
    grid.add_row("Difference:", diff, "characters not shown to a human reader")
    return grid


def _two_columns(result: ScanResult, max_excerpt: int) -> Table:
    table = Table(
        title="What a person sees, and what a machine reads", show_lines=True, expand=True
    )
    table.add_column("Visible", ratio=1)
    table.add_column("Machine", ratio=1)
    for block in result.blocks:
        machine = Text()
        for seg in block.segments:
            machine.append_text(
                safe_text(seg.text, hidden_style=None if seg.visible else "reverse red")
            )
        visible = safe_text(excerpt(block.visible_text, max_excerpt))
        if max_excerpt and len(machine) > max_excerpt:
            machine.truncate(max_excerpt, overflow="ellipsis")
        table.add_row(visible, machine)
    return table


def render(
    results: Sequence[ScanResult],
    console: Console,
    *,
    max_excerpt: int = 400,
    show_visible: bool = False,
    quiet: bool = False,
    verbose: bool = False,
) -> None:
    for i, result in enumerate(results):
        if i:
            console.print()
        worst = result.max_severity
        header = safe_text(result.path, style="bold")
        if result.failed:
            header.append("  ---  could not be read", style="bold red")
        else:
            n = len(result.findings)
            header.append(f"  ---  {n} finding{'s' if n != 1 else ''}  ---  worst: ")
            header.append(
                worst.name if worst is not None else "none",
                style=STYLES.get(worst, "green") if worst is not None else "green",
            )
        if quiet:
            if not result.failed:
                header.append(f"  ---  {result.hidden_chars:,} characters hidden", style="dim")
            console.print(header)
            for err in result.errors:
                console.print(safe_text(f"  error: {err}", style="red"))
            continue

        console.print(header)
        console.print()
        for err in result.errors:
            console.print(safe_text(f"error: {err}", style="red"))
        if result.failed:
            continue

        on_page, off_page = split_sections(result)
        for heading, findings in (
            (None, on_page),
            ("Read by extractors, not shown on the page", off_page),
        ):
            if not findings:
                continue
            if heading:
                console.rule(Text(heading, style="bold"), align="left", style="dim")
            last_order = None
            for f in findings:
                console.print(_finding(f, f.span.order == last_order, max_excerpt, verbose))
                console.print()
                last_order = f.span.order

        if show_visible and result.blocks:
            console.print(_two_columns(result, max_excerpt))
            console.print()

        console.print(_summary(result))
        if verbose:
            for note in result.notes:
                console.print(safe_text(f"note: {note}", style="dim"))
            console.print(Text(f"{result.format}, scanned in {result.duration_ms} ms", style="dim"))
        elif result.notes:
            console.print(Text(f"{len(result.notes)} note(s); --verbose to see them", style="dim"))
