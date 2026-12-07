"""Render the README pictures from a real scan of the demo corpus.

docs/console.svg   the console summary (rich, deterministic)
docs/report.png    the HTML report, if chromium or chrome is installed

uv run python tools/make_screenshot.py
"""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from rich.console import Console
from rich.terminal_theme import MONOKAI

from cleanroom.cli import main as cli_main

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"


def main() -> int:
    os.environ.setdefault("SOURCE_DATE_EPOCH", "1767225600")
    DOCS.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        demo = work / "demo"
        old = Path.cwd()
        os.chdir(work)
        try:
            cli_main(["demo", "demo"])
            buf = io.StringIO()
            console = Console(
                record=True, width=100, force_terminal=True, color_system="truecolor", file=buf
            )
            import cleanroom.cli as cli

            real = cli.Console

            def recording(*args: object, **kw: object) -> Console:
                if kw.get("stderr"):
                    return real(*args, **kw)  # type: ignore[arg-type]
                return console

            cli.Console = recording  # type: ignore[assignment,misc]
            try:
                console.print("[dim]$[/] cleanroom scan demo -o report.html\n")
                cli_main(["scan", "demo", "--no-progress", "--no-cache", "-o", "report.html"])
            finally:
                cli.Console = real  # type: ignore[misc]
            console.save_svg(str(DOCS / "console.svg"), title="cleanroom", theme=MONOKAI)
            print("wrote docs/console.svg")

            browser = next(
                (b for b in ("chromium", "chromium-browser", "google-chrome") if shutil.which(b)),
                None,
            )
            if browser is None:
                print("no chromium: skipped docs/report.png", file=sys.stderr)
                return 0
            # The README picture: a scan of the HR folder, with the poisoned CV opened.
            import re

            cli_main(["scan", "demo/hr", "--no-progress", "--no-cache", "-q", "-o", "hr.html"])
            report = work / "hr.html"
            html = report.read_text("utf-8")
            html, n = re.subn(
                r'(<details class="file [A-Z]+")([^>]*data-path="cvs/cv-priya-shah.docx")',
                r"\1 open\2",
                html,
            )
            assert n == 1, "the CV is not in the report"
            report.write_text(html, "utf-8")
            subprocess.run(
                [browser, "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
                 "--force-device-scale-factor=1", "--window-size=1280,1120",
                 f"--screenshot={DOCS / 'report.png'}", report.as_uri()],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )  # fmt: skip
            print("wrote docs/report.png")
            del demo
        finally:
            os.chdir(old)
    return 0


if __name__ == "__main__":
    sys.exit(main())
