"""Render the README screenshot (docs/screenshot.svg) from a real scan of the demo file."""

from __future__ import annotations

import io
from pathlib import Path

from rich.console import Console
from rich.terminal_theme import MONOKAI

from unseen import scan_file
from unseen.report import console as console_report

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    result = scan_file(ROOT / "examples" / "poisoned.docx")
    result.path = "examples/poisoned.docx"
    console = Console(
        record=True, width=96, force_terminal=True, color_system="truecolor", file=io.StringIO()
    )
    console.print("[dim]$[/] unseen scan examples/poisoned.docx\n")
    console_report.render([result], console)
    out = ROOT / "docs" / "screenshot.svg"
    out.parent.mkdir(exist_ok=True)
    console.save_svg(str(out), title="unseen", theme=MONOKAI)
    print(f"wrote {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
