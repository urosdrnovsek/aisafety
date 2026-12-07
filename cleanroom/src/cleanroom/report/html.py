"""The single-file HTML report: open it from file://, e-mail it, archive it.

It shows attacker-controlled text: file names, excerpts, everything quoted from
a document. So:
  - Jinja2 autoescaping is on;
  - every string from a document goes through inert(), which escapes it and
    turns invisible and control characters into labelled pills;
  - nothing from a document is ever marked safe as it is;
  - a Content-Security-Policy allows no network access at all, and only the one
    inline script below, by its hash.

The report keeps at most max_detailed files in full (the worst ones) and counts
the rest, so a 50,000-file scan still produces a file a browser can open.
"""

from __future__ import annotations

import base64
import hashlib
from importlib import resources
from typing import IO, Any

from jinja2 import Environment, select_autoescape
from markupsafe import Markup, escape
from unseen.core.text import safe_display

from cleanroom.models import BANDS, FileReport, ScanHeader, ScanSummary
from cleanroom.report.base import TopN
from cleanroom.report.present import ExcerptPolicy, finding_dict, hit_dict

SCRIPT = (
    "(function(){var list=document.getElementById('files');if(!list)return;"
    "function apply(){var q=document.getElementById('q').value.toLowerCase();var on={};"
    "document.querySelectorAll('input[data-band]').forEach(function(b){on[b.dataset.band]=b.checked;});"
    "list.querySelectorAll('details.file').forEach(function(d){"
    "d.hidden=!(on[d.dataset.band]&&(!q||d.dataset.path.indexOf(q)>=0));});}"
    "document.querySelectorAll('input[data-band]').forEach(function(b){b.addEventListener('change',apply);});"
    "document.getElementById('q').addEventListener('input',apply);"
    "document.querySelectorAll('button[data-sort]').forEach(function(b){b.addEventListener('click',function(){"
    "var k=b.dataset.sort;"
    "var items=Array.prototype.slice.call(list.querySelectorAll('details.file'));"
    "items.sort(function(x,y){"
    "var p=x.dataset.path<y.dataset.path?-1:x.dataset.path>y.dataset.path?1:0;"
    "return k==='path'?p:((+y.dataset[k])-(+x.dataset[k])||p);});"
    "items.forEach(function(i){list.appendChild(i);});});});})();"
)


def inert(text: object) -> Markup:
    """Escape document text, with invisible characters shown as pills."""
    out = []
    for piece, is_pill in safe_display(str(text)):
        if is_pill:
            out.append(Markup('<span class="pill">{}</span>').format(piece))
        else:
            out.append(escape(piece))
    return Markup("").join(out)


def _env() -> Environment:
    env = Environment(autoescape=select_autoescape(default=True, default_for_string=True))
    env.filters["inert"] = inert
    return env


class HtmlReporter:
    def __init__(self, out: IO[str], policy: ExcerptPolicy, *, max_detailed: int = 500) -> None:
        self.out = out
        self.policy = policy
        self.top = TopN(max_detailed)
        self.problems = TopN(200)
        self.flagged = 0
        self.header: ScanHeader | None = None

    def start(self, header: ScanHeader) -> None:
        self.header = header

    def add(self, report: FileReport) -> None:
        if report.band != "CLEAN":
            self.flagged += 1
            self.top.add(report)
        if report.status in ("error", "timeout") or (report.status == "skipped" and report.error):
            self.problems.add(report)

    def _file(self, r: FileReport) -> dict[str, Any]:
        hits = [hit_dict(h, self.policy) for h in r.hits if h.rule_id in r.signatures]
        findings = [finding_dict(f, self.policy) for f in r.findings if f.get("severity") != "INFO"]
        return {
            "path": r.rel_path,
            "path_key": r.rel_path.lower(),
            "band": r.band,
            "score": r.risk_score,
            "uncapped": r.uncapped_score,
            "format": r.format,
            "status": r.status,
            "error": r.error,
            "sha256": r.sha256,
            "size": r.size_bytes,
            "top": max(r.contributions, key=lambda c: c.points).detail if r.contributions else "",
            "contributions": r.contributions,
            "suppressed": r.suppressed,
            "hits": hits,
            "findings": findings[:20],
            "more_findings": max(0, len(findings) - 20),
        }

    def finish(self, summary: ScanSummary, extra: dict[str, Any]) -> None:
        source = (
            resources.files("cleanroom.report")
            .joinpath("templates/report.html.j2")
            .read_text("utf-8")
        )
        digest = base64.b64encode(hashlib.sha256(SCRIPT.encode()).digest()).decode()
        detailed = [self._file(r) for r in self.top.sorted()]
        html = (
            _env()
            .from_string(source)
            .render(
                header=self.header,
                summary=summary,
                bands=list(reversed(BANDS)),
                files=detailed,
                not_detailed=self.flagged - len(detailed),
                problems=[self._file(r) for r in self.problems.sorted()],
                more_problems=self.problems.total - len(self.problems),
                skipped=sorted(summary.skipped_reasons.items(), key=lambda kv: (-kv[1], kv[0])),
                baseline_lines=extra.get("baseline_lines", []),
                warnings=extra.get("warnings", []),
                full_excerpts=self.policy.full,
                masked=self.policy.mask and not self.policy.full,
                script=Markup(SCRIPT),
                script_hash=f"sha256-{digest}",
            )
        )
        self.out.write(html)
        self.out.flush()
