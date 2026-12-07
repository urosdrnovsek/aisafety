"""cleanroom command line.

    cleanroom scan ./corpus                 (or just: cleanroom ./corpus)
    cleanroom scan ./corpus -o report.html -o results.sarif
    cleanroom allow corpus/templates/letter.docx --reason "house template"
    cleanroom diff last-week.json today.json
    cleanroom restore --manifest quarantine/manifest.json
    cleanroom demo ./demo-corpus
    cleanroom rules [--test "some text"]

Exit codes: 0 nothing at or above --fail-on; 1 files at or above it;
2 usage or configuration error; 3 files that could not be read and
nothing at or above --fail-on.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
from collections.abc import Sequence
from contextlib import ExitStack
from datetime import date
from pathlib import Path
from typing import IO, Any

from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, TimeElapsedColumn
from rich.text import Text

from cleanroom import __version__
from cleanroom.analysis.injection.engine import RuleError, load_ruleset
from cleanroom.config import (
    CONFIG_NAME,
    FAIL_ON,
    FORMAT_EXTENSIONS,
    Config,
    ConfigError,
    append_allow_entry,
    band_at_least,
    find_config,
    load_config,
)
from cleanroom.models import BANDS
from cleanroom.pipeline.dispatcher import default_jobs
from cleanroom.pipeline.scan import Scan, ScanOptions
from cleanroom.report.base import Reporter
from cleanroom.report.console import ConsoleReporter, safe
from cleanroom.report.html import HtmlReporter
from cleanroom.report.json_out import JsonReporter
from cleanroom.report.present import ExcerptPolicy
from cleanroom.report.sarif import SarifReporter
from cleanroom.state.baseline import BaselineDiff, BaselineError, diff_reports, load_report

EXIT_OK, EXIT_FINDINGS, EXIT_USAGE, EXIT_UNREADABLE = 0, 1, 2, 3
COMMANDS = ("scan", "allow", "diff", "restore", "demo", "rules", "version")
OUTPUT_TYPES = {".json": "json", ".html": "html", ".htm": "html", ".sarif": "sarif"}


class UsageError(Exception):
    pass


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="cleanroom",
        description="Find the documents in a folder that are trying to talk to your model. "
        "Offline: no API key, no network, no model.",
    )
    sub = p.add_subparsers(dest="command")

    s = sub.add_parser("scan", help="scan files and folders")
    s.add_argument("paths", nargs="*", type=Path, default=[Path(".")], metavar="PATH")
    s.add_argument(
        "--format",
        choices=("console", "json", "html", "sarif"),
        default="console",
        help="what to print on stdout (default: console)",
    )
    s.add_argument(
        "-o",
        "--output",
        action="append",
        type=Path,
        default=[],
        metavar="FILE",
        help="also write a report; .json, .html or .sarif (repeatable)",
    )
    s.add_argument(
        "--fail-on",
        choices=FAIL_ON,
        help="exit 1 when a file reaches this band (default: review, or [thresholds] fail_on)",
    )
    s.add_argument(
        "--config", type=Path, help=f"settings file (default: the nearest {CONFIG_NAME})"
    )
    s.add_argument("--jobs", type=int, help="worker processes (default: CPU count; 1 = in-process)")
    s.add_argument("--timeout", type=float, help="seconds per file before giving up (default 30)")
    s.add_argument(
        "--max-file-size", type=float, metavar="MB", help="skip larger files (default 50)"
    )
    s.add_argument(
        "--follow-symlinks", action="store_true", help="follow symbolic links inside the scan root"
    )
    s.add_argument("--no-cache", action="store_true", help="do not read or write the cache")
    s.add_argument("--clear-cache", action="store_true", help="empty the cache before scanning")
    s.add_argument(
        "--cache-dir", type=Path, help="where the cache lives (default: ROOT/.cleanroom)"
    )
    s.add_argument(
        "--baseline", type=Path, metavar="JSON", help="report what changed since this JSON report"
    )
    s.add_argument(
        "--save-baseline", type=Path, metavar="JSON", help="save this scan as a JSON report"
    )
    s.add_argument("--quarantine", type=Path, metavar="DIR", help="move flagged files into DIR")
    s.add_argument(
        "--quarantine-band",
        choices=[b.lower() for b in BANDS[1:]],
        default="quarantine",
        help="lowest band that is moved (default: quarantine)",
    )
    s.add_argument(
        "--quarantine-max",
        type=int,
        default=50,
        metavar="N",
        help="refuse to move more than N files without --yes (default 50)",
    )
    s.add_argument(
        "--yes", action="store_true", help="confirm a quarantine larger than --quarantine-max"
    )
    s.add_argument("--full-excerpts", action="store_true", help="show whole texts, unmasked")
    s.add_argument("--no-progress", action="store_true", help="no progress display")
    s.add_argument("-q", "--quiet", action="store_true", help="summary only")

    a = sub.add_parser("allow", help="add an allowlist entry for a file")
    a.add_argument("path", type=Path)
    a.add_argument("--reason", required=True, help="why this is acceptable (recorded in the file)")
    group = a.add_mutually_exclusive_group()
    group.add_argument("--mechanism", help="allow one hidden-content mechanism on this path only")
    group.add_argument("--rule", dest="rule_id", help="allow one rule on this path only")
    a.add_argument(
        "--glob", help="path pattern instead of the exact path (with --mechanism or --rule)"
    )
    a.add_argument(
        "--config", type=Path, help=f"settings file to append to (default: nearest {CONFIG_NAME})"
    )

    d = sub.add_parser("diff", help="compare two JSON reports")
    d.add_argument("old", type=Path)
    d.add_argument("new", type=Path)

    r = sub.add_parser("restore", help="move quarantined files back")
    r.add_argument("--manifest", type=Path, required=True)

    m = sub.add_parser("demo", help="write a synthetic corpus to try cleanroom on")
    m.add_argument("folder", type=Path)
    m.add_argument("--force", action="store_true", help="write into a folder that is not empty")

    ru = sub.add_parser("rules", help="list the injection rules, or test text against them")
    ru.add_argument("--test", metavar="TEXT", help="show which rules match TEXT")
    ru.add_argument("--config", type=Path, help="include user rules from this settings file")

    sub.add_parser("version", help="print versions")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and args_list[0] not in COMMANDS and args_list[0] not in ("-h", "--help"):
        args_list.insert(0, "scan")
    parser = _parser()
    try:
        args = parser.parse_args(args_list)
    except SystemExit as exc:
        return EXIT_USAGE if exc.code not in (0, None) else EXIT_OK
    if args.command is None:
        parser.print_help()
        return EXIT_USAGE
    err = Console(stderr=True, highlight=False)
    try:
        handler = globals()[f"_cmd_{args.command}"]
        return int(handler(args, err))
    except (UsageError, ConfigError, RuleError, BaselineError) as exc:
        err.print(Text(f"cleanroom: {exc}", style="red"))
        return EXIT_USAGE
    except KeyboardInterrupt:
        err.print(Text("cleanroom: interrupted", style="red"))
        return 130


# ---------------------------------------------------------------------------
# scan


def _scan_root(paths: list[Path]) -> Path:
    for p in paths:
        if not p.exists():
            raise UsageError(f"{p}: no such file or folder")
    resolved = [p.resolve() for p in paths]
    if len(resolved) == 1 and resolved[0].is_dir():
        return resolved[0]
    cwd = Path.cwd().resolve()
    if all(r == cwd or cwd in r.parents for r in resolved):
        return cwd
    return Path(os.path.commonpath([r if r.is_dir() else r.parent for r in resolved]))


def _apply_cli(cfg: Config, args: argparse.Namespace) -> None:
    if args.fail_on:
        cfg.thresholds.fail_on = args.fail_on
    if args.timeout is not None:
        if args.timeout <= 0:
            raise UsageError("--timeout must be positive")
        cfg.scan.timeout_seconds = args.timeout
    if args.max_file_size is not None:
        cfg.scan.max_file_size_mb = args.max_file_size
    if args.follow_symlinks:
        cfg.scan.follow_symlinks = True
    if args.full_excerpts:
        cfg.report.full_excerpts = True


def _open_output(stack: ExitStack, path: Path) -> IO[str]:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        return stack.enter_context(path.open("w", encoding="utf-8", newline="\n"))
    except OSError as exc:
        raise UsageError(f"{path}: cannot write: {exc.strerror}") from None


def _cmd_scan(args: argparse.Namespace, err: Console) -> int:
    root = _scan_root(args.paths)
    config_path = args.config or find_config(root)
    cfg = load_config(config_path)
    _apply_cli(cfg, args)
    ruleset = load_ruleset(cfg.rules)
    jobs = args.jobs if args.jobs is not None else (cfg.scan.jobs or default_jobs())
    if jobs < 1:
        raise UsageError("--jobs must be at least 1")
    for out in args.output:
        if out.suffix.lower() not in OUTPUT_TYPES:
            raise UsageError(f"{out}: the extension must be .json, .html or .sarif")

    cache_dir = args.cache_dir or (root / ".cleanroom")
    extra_excludes = [cache_dir]
    if args.quarantine:
        extra_excludes.append(args.quarantine)
    for out in [*args.output, *([args.save_baseline] if args.save_baseline else [])]:
        extra_excludes.append(out)
    options = ScanOptions(
        jobs=jobs,
        use_cache=not args.no_cache,
        cache_path=cache_dir / "cache.db",
        extra_excludes=extra_excludes,
    )
    targets = [p.resolve() for p in args.paths]
    scan = Scan(root, targets, cfg, ruleset, options)
    if args.clear_cache:
        n = scan.cache.clear()
        err.print(Text(f"cache cleared ({n:,} entries)", style="dim"))

    baseline = None
    if args.baseline:
        started, old = load_report(args.baseline)
        baseline = BaselineDiff(old=old, old_started_at=started)

    policy = ExcerptPolicy(mask=cfg.report.mask, full=cfg.report.full_excerpts)
    out_console = Console(highlight=False, soft_wrap=False)
    reporters: list[Reporter] = []
    with ExitStack() as stack:
        report_hint = next(
            (str(o) for o in args.output if o.suffix.lower() in (".html", ".htm")), None
        )
        if args.format == "console":
            reporters.append(
                ConsoleReporter(out_console, policy, quiet=args.quiet, report_hint=report_hint)
            )
        else:
            reporters.append(_reporter(args.format, sys.stdout, policy, cfg, ruleset))
        for out in args.output:
            kind = OUTPUT_TYPES[out.suffix.lower()]
            reporters.append(_reporter(kind, _open_output(stack, out), policy, cfg, ruleset))
        if args.save_baseline:
            reporters.append(JsonReporter(_open_output(stack, args.save_baseline), policy))

        for rep in reporters:
            rep.start(scan.header)

        fail_hit = False
        unreadable = False
        to_quarantine: list[Any] = []
        quarantine_band = args.quarantine_band.upper()

        show_progress = not args.no_progress and err.is_terminal and sys.stdout.isatty()
        progress = Progress(
            SpinnerColumn(),
            TextColumn("{task.completed:,} files"),
            TimeElapsedColumn(),
            TextColumn("[dim]{task.fields[current]}"),
            console=err,
            transient=True,
            disable=not show_progress,
        )
        with progress:
            task = progress.add_task("scan", total=None, current="")
            for report in scan.run():
                for rep in reporters:
                    rep.add(report)
                if baseline is not None:
                    baseline.add_report(report)
                if band_at_least(report.band, cfg.thresholds.fail_on):
                    fail_hit = True
                if report.status in ("error", "timeout"):
                    unreadable = True
                if args.quarantine:
                    from cleanroom.actions.quarantine import Planned, qualifies

                    if qualifies(report, quarantine_band):
                        to_quarantine.append(Planned.from_report(report))
                if show_progress:
                    progress.update(task, advance=1, current=_short(report.rel_path))

        extra: dict[str, Any] = {"warnings": scan.warnings}
        if baseline is not None:
            baseline.finish()
            extra["baseline"] = baseline.to_dict()
            extra["baseline_lines"] = baseline.lines()
        for rep in reporters:
            rep.finish(scan.summary, extra)

    if args.quarantine:
        code = _do_quarantine(to_quarantine, args, root, err)
        if code:
            return code

    if fail_hit:
        return EXIT_FINDINGS
    return EXIT_UNREADABLE if unreadable else EXIT_OK


def _short(rel: str, width: int = 50) -> str:
    text = "".join(c if c.isprintable() else "?" for c in rel)
    return text if len(text) <= width else "…" + text[-(width - 1) :]


def _reporter(
    kind: str, out: IO[str], policy: ExcerptPolicy, cfg: Config, ruleset: Any
) -> Reporter:
    if kind == "json":
        return JsonReporter(out, policy)
    if kind == "sarif":
        return SarifReporter(out, ruleset, cfg)
    if kind == "html":
        return HtmlReporter(out, policy, max_detailed=cfg.report.max_detailed)
    raise UsageError(f"unknown format {kind}")


def _do_quarantine(planned: list[Any], args: argparse.Namespace, root: Path, err: Console) -> int:
    from cleanroom.actions.quarantine import QuarantineError, quarantine

    try:
        result = quarantine(
            planned, args.quarantine, root, max_files=args.quarantine_max, yes=args.yes
        )
    except QuarantineError as exc:
        err.print(Text(f"cleanroom: quarantine refused: {exc}", style="red"))
        return EXIT_USAGE
    if result.moved:
        err.print(
            Text(
                f"Quarantined {len(result.moved)} file(s) into {args.quarantine}. "
                f"Undo with: cleanroom restore --manifest {result.manifest}"
            )
        )
    for rel, why in result.skipped:
        err.print(Text.assemble("  not moved: ", safe(rel), f" ({why})"))
    return 0


# ---------------------------------------------------------------------------
# the other commands


def _cmd_allow(args: argparse.Namespace, err: Console) -> int:
    path: Path = args.path
    if not path.is_file():
        raise UsageError(f"{path}: not a file")
    config_path = args.config or find_config(path.resolve()) or (Path.cwd() / CONFIG_NAME)
    base = config_path.resolve().parent
    entry: dict[str, str] = {"reason": args.reason, "added": date.today().isoformat()}
    if args.mechanism or args.rule_id:
        if args.glob:
            entry["path_glob"] = args.glob
        else:
            try:
                entry["path_glob"] = path.resolve().relative_to(base).as_posix()
            except ValueError:
                raise UsageError(
                    f"{path} is not inside {base}, where {config_path.name} is"
                ) from None
        if args.mechanism:
            entry["mechanism"] = args.mechanism
        else:
            if load_ruleset().get(args.rule_id) is None:
                raise UsageError(f"unknown rule {args.rule_id!r} (see: cleanroom rules)")
            entry["rule_id"] = args.rule_id
    else:
        if args.glob:
            raise UsageError("--glob needs --mechanism or --rule")
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
        entry["sha256"] = h.hexdigest()
    load_config(config_path if config_path.exists() else None)  # refuse to extend a broken file
    append_allow_entry(config_path, entry)
    what = entry.get("mechanism") or entry.get("rule_id") or "the whole file (until it changes)"
    Console(highlight=False).print(
        Text.assemble("Allowed ", (what, "bold"), " for ", safe(str(path)), f" in {config_path}")
    )
    return EXIT_OK


def _cmd_diff(args: argparse.Namespace, err: Console) -> int:
    diff = diff_reports(args.old, args.new)
    out = Console(highlight=False)
    for line in diff.lines(limit=50):
        out.print(Text(line))
    return EXIT_FINDINGS if diff.new_findings else EXIT_OK


def _cmd_restore(args: argparse.Namespace, err: Console) -> int:
    from cleanroom.actions.quarantine import QuarantineError, restore

    try:
        result = restore(args.manifest)
    except QuarantineError as exc:
        raise UsageError(str(exc)) from None
    out = Console(highlight=False)
    out.print(f"Restored {len(result.moved)} file(s).")
    for rel, why in result.skipped:
        out.print(Text.assemble("  not restored: ", safe(rel), f" ({why})"))
    return EXIT_OK if not result.skipped else EXIT_UNREADABLE


def _cmd_demo(args: argparse.Namespace, err: Console) -> int:
    from cleanroom.demo.generate import generate

    folder: Path = args.folder
    if folder.exists() and any(folder.iterdir()) and not args.force:
        raise UsageError(f"{folder} is not empty (use --force to write into it anyway)")
    written = generate(folder)
    Console(highlight=False).print(
        f"Wrote {len(written)} files to {folder}. Now try:\n\n    cleanroom scan {folder}\n"
    )
    return EXIT_OK


def _cmd_rules(args: argparse.Namespace, err: Console) -> int:
    cfg = load_config(args.config) if args.config else Config()
    rs = load_ruleset(cfg.rules)
    out = Console(highlight=False)
    if args.test is not None:
        matched = [r for r in rs.rules if r.matches(args.test)]
        for r in matched:
            out.print(Text.assemble((r.id, "bold"), f"  {r.severity}, {r.points} points"))
        if not matched:
            out.print("No rule matches.")
        return EXIT_FINDINGS if matched else EXIT_OK
    out.print(Text(f"Rule set {rs.version} ({len(rs.rules)} rules)", style="bold"))
    for r in rs.rules:
        out.print(
            Text.assemble(
                (f"{r.id:<28}", "bold"),
                f" {r.severity:<8} {r.points:>3}  ",
                r.description,
                (" (yours)" if r.user else "", "dim"),
            )
        )
    return EXIT_OK


def _cmd_version(args: argparse.Namespace, err: Console) -> int:
    import unseen

    rs = load_ruleset()
    print(f"cleanroom {__version__}\nunseen {unseen.__version__}\nrules {rs.version}")
    print("formats: " + ", ".join(sorted(FORMAT_EXTENSIONS)))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
