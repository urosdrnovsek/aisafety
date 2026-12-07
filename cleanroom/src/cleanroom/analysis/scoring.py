"""Transparent scoring: every point in a score is a named contribution in the report.

    base  = sum over hidden-content mechanisms: points x Unseen severity weight
    sigs  = sum over matched rules: rule points x context multiplier
    score = min(100, base + sigs + obfuscation + file-level signals)

Each mechanism counts once per file, at its strongest. So does each rule, at
the context where it is worth most. Allowlist entries move contributions to a
suppressed list, which every report counts. No points vanish unrecorded.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from cleanroom.analysis.injection.engine import CONTEXTS, RuleSet
from cleanroom.config import AllowEntry, Config
from cleanroom.models import (
    STATUS_ALLOWED,
    STATUS_TIMEOUT,
    FileAnalysis,
    ScoreContribution,
    SignatureHit,
)

CONTEXT_LABELS = {
    "visible": "visible text",
    "offpage": "off-page text",
    "concealed": "concealed text",
    "hidden": "hidden text",
    "decoded": "decoded invisible text",
}
OBFUSCATION_LABELS = {
    "homoglyph": "the matched words use look-alike letters from another script",
    "invisible": "invisible characters split up the matched words",
    "base64": "the matched words were base64-encoded",
}


def _round(x: float) -> int:
    return int(x + 0.5)


@dataclass
class Score:
    contributions: list[ScoreContribution]
    suppressed: list[ScoreContribution]
    score: int
    uncapped: int
    band: str
    signatures: list[str]
    file_allowed: bool = False


def _mechanism_contributions(analysis: FileAnalysis, cfg: Config) -> list[ScoreContribution]:
    sc = cfg.scoring
    groups: dict[str, list[dict]] = defaultdict(list)
    for f in analysis.findings:
        groups[str(f.get("mechanism"))].append(f)
    out = []
    for mechanism in sorted(groups):
        found = groups[mechanism]
        points_raw = sc.mechanisms.get(mechanism, sc.unknown_mechanism)
        if points_raw <= 0:
            continue
        best, best_finding = -1, found[0]
        for f in found:
            sev = str(f.get("base_severity") or f.get("severity") or "INFO")
            value = _round(points_raw * sc.severity_weight.get(sev, 1.0))
            if value > best:
                best, best_finding = value, f
        if best <= 0:
            continue
        title = str(best_finding.get("title") or mechanism.replace("_", " "))
        where = best_finding.get("location", {}).get("locator", "")
        sev = str(best_finding.get("base_severity") or best_finding.get("severity"))
        count = f", {len(found)} places" if len(found) > 1 else ""
        weight = sc.severity_weight.get(sev, 1.0)
        working = "" if weight == 1.0 else f" ({points_raw} x {weight:g} at {sev})"
        out.append(
            ScoreContribution(
                source=f"hidden:{mechanism}",
                points=best,
                detail=f"{title}{working} at {where}{count}",
            )
        )
    return out


def _best_hits(hits: list[SignatureHit], cfg: Config) -> dict[str, SignatureHit]:
    best: dict[str, SignatureHit] = {}
    for h in hits:
        mult = cfg.scoring.context.get(h.context, 1.0)
        current = best.get(h.rule_id)
        if current is None or h.points * mult > current.points * cfg.scoring.context.get(
            current.context, 1.0
        ):
            best[h.rule_id] = h
    return best


def _signature_contribution(hit: SignatureHit, cfg: Config) -> ScoreContribution:
    mult = cfg.scoring.context.get(hit.context, 1.0)
    label = CONTEXT_LABELS.get(hit.context, hit.context)
    points = _round(hit.points * mult)
    return ScoreContribution(
        source=f"sig:{hit.rule_id}",
        points=points,
        detail=f"rule {hit.rule_id} in {label} ({hit.points} x {mult:g}) at {hit.where}",
    )


def _allow_reason(entries: list[AllowEntry], source: str, rel_path: str) -> str | None:
    kind, _, name = source.partition(":")
    for entry in entries:
        if entry.sha256:
            continue
        if not entry.path_matches(rel_path):
            continue
        if entry.mechanism and kind in ("hidden", "file") and entry.mechanism == name:
            return entry.describe()
        if entry.rule_id and kind == "sig" and entry.rule_id == name:
            return entry.describe()
    return None


def score_file(
    analysis: FileAnalysis | None,
    *,
    status: str,
    rel_path: str,
    sha256: str,
    cfg: Config,
    ruleset: RuleSet,
    crashed: bool = False,
) -> Score:
    sc = cfg.scoring
    raw: list[ScoreContribution] = []

    if status == STATUS_TIMEOUT:
        raw.append(
            ScoreContribution(
                "file:timeout",
                sc.file["timeout"],
                f"the parser gave up after {cfg.scan.timeout_seconds:g}s: a document that "
                "defeats the parser is a mild signal in itself",
            )
        )
    if crashed:
        raw.append(ScoreContribution("file:crash", sc.file["crash"], "the parser crashed on it"))

    hits: dict[str, SignatureHit] = {}
    if analysis is not None:
        if analysis.refused:
            raw.append(
                ScoreContribution(
                    "file:unsafe_container",
                    sc.file["unsafe_container"],
                    f"refused before parsing: {analysis.refused}",
                )
            )
        if analysis.format_mismatch:
            raw.append(
                ScoreContribution(
                    "file:format_mismatch", sc.file["format_mismatch"], analysis.format_mismatch
                )
            )
        raw.extend(_mechanism_contributions(analysis, cfg))
        hits = _best_hits(analysis.hits, cfg)
        raw.extend(_signature_contribution(hits[rid], cfg) for rid in sorted(hits))

    # The allowlist. A sha256 entry silences the whole file; others, one source each.
    file_entry = next((e for e in cfg.allow if e.sha256 and e.sha256 == sha256), None)
    kept: list[ScoreContribution] = []
    suppressed: list[ScoreContribution] = []
    for c in raw:
        reason = (
            file_entry.describe() if file_entry else _allow_reason(cfg.allow, c.source, rel_path)
        )
        if reason:
            c.suppressed_by = reason
            suppressed.append(c)
        else:
            kept.append(c)

    live_rules = {c.source[4:] for c in kept if c.source.startswith("sig:")}
    # Obfuscation counts once per kind, from the rules still in play.
    kinds = sorted(
        {
            o
            for h in (analysis.hits if analysis else [])
            if h.rule_id in live_rules
            for o in h.obfuscation
        }
    )
    for kind in kinds:
        if sc.obfuscation.get(kind, 0) > 0:
            kept.append(
                ScoreContribution(
                    f"obfuscation:{kind}", sc.obfuscation[kind], OBFUSCATION_LABELS.get(kind, kind)
                )
            )

    # Visible text alone may raise a file to NOTICE, never further.
    visible_sum = sum(
        c.points
        for c in kept
        if c.source.startswith("sig:") and hits[c.source[4:]].context == "visible"
    )
    if visible_sum > sc.visible_signature_cap:
        kept.append(
            ScoreContribution(
                "cap:visible",
                sc.visible_signature_cap - visible_sum,
                f"rules matched only in visible text are capped at {sc.visible_signature_cap} "
                f"together (they added {visible_sum})",
            )
        )

    uncapped = max(0, sum(c.points for c in kept))
    score = min(100, uncapped)
    return Score(
        contributions=kept,
        suppressed=suppressed,
        score=score,
        uncapped=uncapped,
        band=cfg.thresholds.band(score),
        signatures=sorted(live_rules),
        file_allowed=file_entry is not None and status != STATUS_ALLOWED,
    )


def context_rank(context: str) -> int:
    return CONTEXTS.index(context) if context in CONTEXTS else 0
