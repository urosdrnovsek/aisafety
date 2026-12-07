"""The single-file HTML report.

It displays attacker-controlled text, so: Jinja2 autoescaping on, every
document string built into Markup here from escaped pieces, control and
invisible characters turned into labelled pills, and a Content-Security-
Policy that allows no network access and only the one inline script below.
"""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Sequence
from importlib import resources

from jinja2 import Environment, select_autoescape
from markupsafe import Markup, escape

from unseen import __version__
from unseen.core.models import ScanResult
from unseen.core.text import excerpt, safe_display
from unseen.report.labels import SEVERITY_ORDER, split_sections, title

_SCRIPT = (
    "document.querySelectorAll('input[data-sev]').forEach(function(b){"
    "b.addEventListener('change',function(){"
    "document.body.classList.toggle('hide-'+b.dataset.sev,!b.checked);});});"
)


def inert(text: str, marked: bool = False) -> Markup:
    """Escape document text and show its invisible characters as pills."""
    out = []
    for piece, is_pill in safe_display(text):
        if is_pill:
            out.append(Markup('<span class="pill">{}</span>').format(piece))
        else:
            out.append(escape(piece))
    joined = Markup("").join(out)
    return Markup("<mark>{}</mark>").format(joined) if marked and joined else joined


def _env() -> Environment:
    env = Environment(autoescape=select_autoescape(default=True, default_for_string=True))
    return env


def _file_context(result: ScanResult, max_excerpt: int) -> dict:
    on_page, off_page = split_sections(result)
    sections = []
    for heading, findings in (
        (None, on_page),
        ("Read by extractors, not shown on the page", off_page),
    ):
        items = []
        last = None
        for f in findings:
            decoded = f.evidence.get("decoded")
            items.append(
                {
                    "severity": f.severity.name,
                    "title": title(f),
                    "locator": f.span.locator,
                    "explanation": f.explanation,
                    "text": inert(excerpt(f.span.text, max_excerpt)),
                    "same": f.span.order == last,
                    "decoded": inert(excerpt(decoded, max_excerpt))
                    if isinstance(decoded, str)
                    else None,
                    "matches": list(f.matches),
                    "likely_injection": f.likely_injection,
                }
            )
            last = f.span.order
        sections.append({"heading": heading, "findings": items})

    rows, omitted = [], 0
    for block in result.blocks:
        if all(seg.visible for seg in block.segments):
            omitted += 1
            continue
        machine = Markup("").join(inert(seg.text, marked=not seg.visible) for seg in block.segments)
        rows.append(
            {"visible": inert(excerpt(block.visible_text, max_excerpt)), "machine": machine}
        )

    worst = result.max_severity
    return {
        "path": result.path,
        "format": result.format,
        "failed": result.failed,
        "errors": result.errors,
        "worst": worst.name if worst is not None else None,
        "findings": result.findings,
        "visible_chars": result.visible_chars,
        "machine_chars": result.machine_chars,
        "hidden_chars": result.hidden_chars,
        "sections": sections,
        "diff_rows": rows,
        "diff_omitted": omitted if rows else 0,
    }


def render(results: Sequence[ScanResult], max_excerpt: int = 400) -> str:
    source = (
        resources.files("unseen.report").joinpath("templates/report.html.j2").read_text("utf-8")
    )
    template = _env().from_string(source)
    digest = base64.b64encode(hashlib.sha256(_SCRIPT.encode()).digest()).decode()
    return template.render(
        files=[_file_context(r, max_excerpt) for r in results],
        severities=[s.name for s in SEVERITY_ORDER],
        version=__version__,
        script=Markup(_SCRIPT),
        script_hash=f"sha256-{digest}",
    )
