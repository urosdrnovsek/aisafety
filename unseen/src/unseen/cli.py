"""Command line entry point.

Exit codes:
  0  scanned, nothing at or above --fail-on
  1  findings at or above --fail-on (takes precedence over 3 across several files)
  2  usage error
  3  a file could not be read or parsed
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from rich.console import Console
from rich.table import Table

from unseen import __version__, scan_file
from unseen.core import registry
from unseen.core.models import ScanResult, Severity
from unseen.report import console as console_report
from unseen.report import html as html_report
from unseen.report import json_out

EXIT_OK, EXIT_FINDINGS, EXIT_USAGE, EXIT_UNREADABLE = 0, 1, 2, 3
SUBCOMMANDS = ("scan", "detectors", "version")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="unseen",
        description=(
            "Show the text in a document that a language model reads but a human never sees."
        ),
    )
    parser.add_argument("--version", action="version", version=f"unseen {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="{scan,detectors,version}")

    scan = sub.add_parser("scan", help="scan one or more documents (.docx, .pdf, .txt, .md)")
    scan.add_argument("files", nargs="+", metavar="FILE")
    scan.add_argument("--format", choices=("console", "html", "json"), default="console")
    scan.add_argument("-o", "--output", metavar="PATH", help="write the report to a file")
    scan.add_argument(
        "--fail-on",
        choices=("info", "notice", "suspicious", "hidden"),
        default="suspicious",
        help="exit with code 1 when a finding reaches this level (default: suspicious)",
    )
    scan.add_argument("--show-visible", action="store_true", help="add a visible-vs-machine view")
    scan.add_argument(
        "--disable", metavar="DETECTOR[,DETECTOR]", default="", help="turn off detectors"
    )
    scan.add_argument(
        "--max-excerpt",
        type=int,
        default=None,
        metavar="N",
        help="truncate quoted text to N characters (default 400; JSON keeps full text unless set)",
    )
    noise = scan.add_mutually_exclusive_group()
    noise.add_argument("-q", "--quiet", action="store_true", help="one line per file")
    noise.add_argument("-v", "--verbose", action="store_true", help="evidence, notes and timings")
    scan.add_argument("--no-colour", "--no-color", dest="no_colour", action="store_true")

    sub.add_parser("detectors", help="list the detectors and what they look for")
    sub.add_parser("version", help="print the version")
    return parser


def _exit_code(results: Sequence[ScanResult], fail_on: Severity) -> int:
    if any(r.max_severity is not None and r.max_severity >= fail_on for r in results):
        return EXIT_FINDINGS
    if any(r.failed for r in results):
        return EXIT_UNREADABLE
    return EXIT_OK


def _cmd_detectors(console: Console) -> int:
    table = Table(show_header=True, header_style="bold", box=None, padding=(0, 2))
    table.add_column("detector")
    table.add_column("formats")
    table.add_column("looks for")
    for name, description, formats in registry.describe():
        table.add_row(name, ", ".join("all" if f == "*" else f for f in formats), description)
    console.print(table)
    return EXIT_OK


def _cmd_scan(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    disabled = [d.strip() for d in args.disable.split(",") if d.strip()]
    unknown = set(disabled) - set(registry.names())
    if unknown:
        parser.error(f"unknown detector(s): {', '.join(sorted(unknown))} (see: unseen detectors)")
    if args.max_excerpt is not None and args.max_excerpt < 0:
        parser.error("--max-excerpt must be 0 (no limit) or more")

    results = [scan_file(Path(f), disable=disabled) for f in args.files]
    fail_on = Severity.parse(args.fail_on)

    if args.format == "json":
        output = json_out.render(results, max_excerpt=args.max_excerpt or 0)
    elif args.format == "html":
        output = html_report.render(
            results, max_excerpt=400 if args.max_excerpt is None else args.max_excerpt
        )
    else:
        output = None

    if output is not None:
        if args.output:
            Path(args.output).write_text(output, encoding="utf-8")
        else:
            sys.stdout.write(output)
        return _exit_code(results, fail_on)

    max_excerpt = 400 if args.max_excerpt is None else args.max_excerpt
    options = {
        "max_excerpt": max_excerpt,
        "show_visible": args.show_visible,
        "quiet": args.quiet,
        "verbose": args.verbose,
    }
    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            console = Console(
                file=fh, width=100, no_color=True, force_terminal=False, highlight=False
            )
            console_report.render(results, console, **options)
    else:
        console = Console(no_color=args.no_colour or None, highlight=False)
        console_report.render(results, console, **options)
    return _exit_code(results, fail_on)


def main(argv: Sequence[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    # Convenience: "unseen essay.docx" means "unseen scan essay.docx".
    if args_list and args_list[0] not in SUBCOMMANDS and not args_list[0].startswith("-"):
        args_list.insert(0, "scan")
    parser = _parser()
    args = parser.parse_args(args_list)
    if args.command == "scan":
        return _cmd_scan(args, parser)
    if args.command == "detectors":
        return _cmd_detectors(Console(highlight=False))
    if args.command == "version":
        print(f"unseen {__version__}")
        return EXIT_OK
    parser.print_help()
    return EXIT_USAGE


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
