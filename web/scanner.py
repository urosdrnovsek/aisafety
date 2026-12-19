"""One local document per disposable worker. Only JSON leaves the worker."""

import json
from dataclasses import asdict

from cleanroom.analysis.adapter import analyse
from cleanroom.analysis.injection.engine import Engine, load_ruleset
from cleanroom.analysis.scoring import score_file
from cleanroom.config import Config
from cleanroom.models import STATUS_SCANNED

rules = load_ruleset()


def scan(buffer, extension):
    result = analyse(bytes(buffer.to_py()), "document." + extension, Engine(rules))
    if result.failed or result.errors or result.refused or result.format_mismatch:
        return json.dumps(
            {
                "error": "The file could not be fully read. Check its format and remove any password."
            }
        )
    if not result.machine_chars and not result.findings and not result.hits:
        return json.dumps(
            {"error": "No readable text found. Image-only documents need OCR first."}
        )
    score = score_file(
        result,
        status=STATUS_SCANNED,
        rel_path="document." + extension,
        sha256="",
        cfg=Config(),
        ruleset=rules,
    )
    findings = sorted(result.findings, key=lambda x: -x["severity_level"])
    return json.dumps(
        {
            "band": score.band,
            "score": score.score,
            "rules": rules.version,
            "format": result.format,
            "characters": result.machine_chars,
            "notes": [n[:500] for n in result.notes[:20]],
            "reasons": [asdict(c) for c in score.contributions],
            "hits": [asdict(h) for h in result.hits],
            "count": len(findings),
            "findings": [
                {
                    "title": f["title"],
                    "where": f["location"]["locator"],
                    "description": f["explanation"][:500],
                    "excerpt": f["text"][:350],
                }
                for f in findings[:100]
            ],
        }
    )
