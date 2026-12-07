"""SARIF 2.1.0, for GitHub code scanning and every other SARIF consumer.

One rule per injection rule and per hidden-content mechanism, one result per
score contribution of a flagged file, and a level taken from the file's band:
QUARANTINE -> error, REVIEW -> warning, NOTICE -> note. CLEAN files produce no
results. Results are streamed. CI validates the output against the official
schema.
"""

from __future__ import annotations

import json
from typing import IO, Any
from urllib.parse import quote

from cleanroom import __version__
from cleanroom.analysis.injection.engine import RuleSet
from cleanroom.config import Config
from cleanroom.models import FileReport, ScanHeader, ScanSummary

SCHEMA_URI = "https://json.schemastore.org/sarif-2.1.0.json"
INFO_URI = "https://github.com/urosdrnovsek/aisafety/tree/main/cleanroom"
LEVELS = {"QUARANTINE": "error", "REVIEW": "warning", "NOTICE": "note"}
SECURITY_SEVERITY = {"critical": "9.0", "high": "7.5", "medium": "5.0", "low": "3.0"}
FILE_SIGNALS = {
    "timeout": "The parser gave up on this file after the time limit.",
    "crash": "The parser crashed on this file.",
    "unsafe_container": "A zip container refused before parsing (bomb, or unsafe entry names).",
    "format_mismatch": "The file's content contradicts its extension.",
}


def _sarif_id(source: str) -> str:
    kind, _, name = source.partition(":")
    return (
        {"sig": "rule", "hidden": "hidden", "file": "file", "obfuscation": "obfuscation"}.get(
            kind, kind
        )
        + "/"
        + name
    )


def _rules(ruleset: RuleSet, cfg: Config) -> list[dict[str, Any]]:
    rules: list[dict[str, Any]] = []
    for r in ruleset.rules:
        rules.append(
            {
                "id": f"rule/{r.id}",
                "name": r.id.replace(".", "_"),
                "shortDescription": {"text": r.description},
                "fullDescription": {
                    "text": f"{r.description}. Category {r.category}, {r.points} points before "
                    "the context multiplier."
                },
                "helpUri": INFO_URI,
                "properties": {
                    "category": r.category,
                    "security-severity": SECURITY_SEVERITY[r.severity],
                    "tags": ["security", "prompt-injection"],
                },
            }
        )
    for mechanism, points in sorted(cfg.scoring.mechanisms.items()):
        if points <= 0:
            continue
        rules.append(
            {
                "id": f"hidden/{mechanism}",
                "name": mechanism,
                "shortDescription": {"text": f"Hidden content: {mechanism.replace('_', ' ')}"},
                "helpUri": "https://github.com/urosdrnovsek/aisafety/tree/main/unseen",
                "properties": {
                    "security-severity": "5.0" if points >= 20 else "3.0",
                    "tags": ["security", "hidden-text"],
                },
            }
        )
    for name, text in FILE_SIGNALS.items():
        rules.append(
            {
                "id": f"file/{name}",
                "name": name,
                "shortDescription": {"text": text},
                "helpUri": INFO_URI,
                "properties": {"security-severity": "3.0", "tags": ["security"]},
            }
        )
    for name in ("homoglyph", "invisible", "base64"):
        rules.append(
            {
                "id": f"obfuscation/{name}",
                "name": f"obfuscation_{name}",
                "shortDescription": {"text": f"Matched words were disguised ({name})."},
                "helpUri": INFO_URI,
                "properties": {"security-severity": "5.0", "tags": ["security"]},
            }
        )
    return rules


class SarifReporter:
    def __init__(self, out: IO[str], ruleset: RuleSet, cfg: Config) -> None:
        self.out = out
        self.ruleset = ruleset
        self.cfg = cfg
        self.first = True
        self.rule_ids: set[str] = set()

    def start(self, header: ScanHeader) -> None:
        rules = _rules(self.ruleset, self.cfg)
        self.rule_ids = {r["id"] for r in rules}
        driver = {
            "name": "cleanroom",
            "version": __version__,
            "semanticVersion": __version__,
            "informationUri": INFO_URI,
            "rules": rules,
            "properties": {
                "ruleset_version": header.ruleset_version,
                "unseen_version": header.unseen_version,
            },
        }
        head = json.dumps({"$schema": SCHEMA_URI, "version": "2.1.0"}, ensure_ascii=True)[
            :-1
        ]  # leave the object open
        self.out.write(head)
        self.out.write(', "runs": [{"tool": {"driver": ')
        self.out.write(json.dumps(driver, ensure_ascii=True))
        self.out.write('}, "columnKind": "unicodeCodePoints", "results": [')

    def add(self, report: FileReport) -> None:
        level = LEVELS.get(report.band)
        if level is None:
            return
        uri = quote(report.rel_path, safe="/")
        for c in report.contributions:
            if c.points <= 0:
                continue
            rule_id = _sarif_id(c.source)
            if rule_id not in self.rule_ids:
                rule_id = "hidden/" + c.source.partition(":")[2]
                if rule_id not in self.rule_ids:
                    continue
            result = {
                "ruleId": rule_id,
                "level": level,
                "message": {
                    "text": f"{c.detail}. File score {report.risk_score} ({report.band}), "
                    f"this cause +{c.points}."
                },
                "locations": [
                    {
                        "physicalLocation": {
                            "artifactLocation": {"uri": uri, "uriBaseId": "%SRCROOT%"},
                            "region": {"startLine": 1},
                        }
                    }
                ],
                "partialFingerprints": {
                    "cleanroom/v1": f"{report.sha256[:32]}:{rule_id}",
                },
                "properties": {
                    "score": report.risk_score,
                    "band": report.band,
                    "points": c.points,
                },
            }
            self.out.write("\n" if self.first else ",\n")
            self.first = False
            self.out.write(json.dumps(result, ensure_ascii=True))

    def finish(self, summary: ScanSummary, extra: dict[str, Any]) -> None:
        invocation = {
            "executionSuccessful": True,
            "properties": {
                "files_seen": summary.files_seen,
                "files_scanned": summary.files_scanned,
                "band_counts": summary.band_counts,
                "suppressed_findings": summary.suppressed_findings,
            },
        }
        self.out.write('], "invocations": [')
        self.out.write(json.dumps(invocation, ensure_ascii=True))
        self.out.write("]}]}\n")
        self.out.flush()
