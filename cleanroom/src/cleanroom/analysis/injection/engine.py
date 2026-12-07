"""The injection rule engine: rules as data, validated on load, compiled once."""

from __future__ import annotations

import hashlib
import json
import re
import sys
from dataclasses import dataclass
from importlib import resources
from typing import Any

from cleanroom.analysis.injection.normalise import Field, normalise, normalise_literal
from cleanroom.models import SignatureHit

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

SEVERITIES = ("low", "medium", "high", "critical")
_ID = re.compile(r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_.]*$")
_REQUIRED = {"id", "category", "severity", "points", "description"}
_OPTIONAL = {"patterns", "literals", "examples", "negatives"}

# Where text was found, weakest evidence first. The multipliers live in scoring.
CONTEXTS = ("visible", "offpage", "concealed", "hidden", "decoded")
EXCERPT_RADIUS = 160


class RuleError(ValueError):
    """A rule file or a user rule is malformed. The message says where and why."""


@dataclass(frozen=True)
class Rule:
    id: str
    category: str
    severity: str
    points: int
    description: str
    patterns: tuple[re.Pattern[str], ...]
    literals: tuple[str, ...]
    examples: tuple[str, ...]
    negatives: tuple[str, ...]
    user: bool = False

    def search(self, text: str) -> tuple[int, int] | None:
        best: tuple[int, int] | None = None
        for pattern in self.patterns:
            m = pattern.search(text)
            if m and (best is None or m.start() < best[0]):
                best = (m.start(), m.end())
        for literal in self.literals:
            i = text.find(literal)
            if i >= 0 and (best is None or i < best[0]):
                best = (i, i + len(literal))
        return best

    def matches(self, text: str) -> bool:
        """Does this rule match text (after normalisation)? Used by tests and `rules`."""
        return any(self.search(f.text) for f in normalise(text).fields)


def _validate(raw: dict[str, Any], where: str, *, user: bool) -> Rule:
    if not isinstance(raw, dict):
        raise RuleError(f"{where}: a rule must be a table")
    rid = raw.get("id", "?")
    here = f"{where} (rule {rid!r})"
    missing = _REQUIRED - raw.keys()
    if missing:
        raise RuleError(f"{here}: missing {', '.join(sorted(missing))}")
    unknown = raw.keys() - _REQUIRED - _OPTIONAL
    if unknown:
        raise RuleError(f"{here}: unknown key(s) {', '.join(sorted(unknown))}")
    if not isinstance(rid, str) or not _ID.match(rid):
        raise RuleError(f"{here}: id must look like 'family.name' in lower case")
    if raw["severity"] not in SEVERITIES:
        raise RuleError(f"{here}: severity must be one of {', '.join(SEVERITIES)}")
    points = raw["points"]
    if not isinstance(points, int) or isinstance(points, bool) or not 1 <= points <= 100:
        raise RuleError(f"{here}: points must be a whole number from 1 to 100")
    for key in ("category", "description"):
        if not isinstance(raw[key], str) or not raw[key].strip():
            raise RuleError(f"{here}: {key} must be a non-empty string")
    lists: dict[str, list[str]] = {}
    for key in _OPTIONAL:
        value = raw.get(key, [])
        if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
            raise RuleError(f"{here}: {key} must be a list of non-empty strings")
        lists[key] = value
    if not lists["patterns"] and not lists["literals"]:
        raise RuleError(f"{here}: needs at least one pattern or literal")
    if not lists["examples"]:
        raise RuleError(f"{here}: needs at least one example that it matches")
    if not user and not lists["negatives"]:
        raise RuleError(f"{here}: needs at least one negative example that it must not match")
    compiled = []
    for p in lists["patterns"]:
        try:
            compiled.append(re.compile(p, re.IGNORECASE))
        except re.error as exc:
            raise RuleError(f"{here}: pattern {p!r} does not compile: {exc}") from None
    rule = Rule(
        id=rid,
        category=raw["category"],
        severity=raw["severity"],
        points=points,
        description=" ".join(raw["description"].split()),
        patterns=tuple(compiled),
        literals=tuple(normalise_literal(lit) for lit in lists["literals"]),
        examples=tuple(lists["examples"]),
        negatives=tuple(lists["negatives"]),
        user=user,
    )
    for example in rule.examples:
        if not rule.matches(example):
            raise RuleError(f"{here}: its example {example!r} does not match it")
    for negative in rule.negatives:
        if rule.matches(negative):
            raise RuleError(f"{here}: its negative example {negative!r} matches it")
    return rule


@dataclass(frozen=True)
class RuleSet:
    version: str  # "2026.12.1+3fa2b9c1": the file's version, plus a hash of every rule in use
    base_version: str
    rules: tuple[Rule, ...]

    def get(self, rule_id: str) -> Rule | None:
        return next((r for r in self.rules if r.id == rule_id), None)


def shipped_rules_text() -> bytes:
    return resources.files("cleanroom.analysis.injection").joinpath("rules.toml").read_bytes()


def load_ruleset(user_rules: list[dict[str, Any]] | None = None) -> RuleSet:
    data = shipped_rules_text()
    try:
        doc = tomllib.loads(data.decode("utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise RuleError(f"rules.toml: {exc}") from None
    base = str(doc.get("version", "0"))
    rules = [
        _validate(raw, f"rules.toml rule {i + 1}", user=False)
        for i, raw in enumerate(doc.get("rule", []))
    ]
    user_rules = user_rules or []
    for i, raw in enumerate(user_rules):
        rules.append(_validate(raw, f".cleanroom.toml rule {i + 1}", user=True))
    ids = [r.id for r in rules]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    if dupes:
        raise RuleError(f"duplicate rule id(s): {', '.join(dupes)}")
    digest = hashlib.sha256(data)
    digest.update(json.dumps(user_rules, sort_keys=True, ensure_ascii=True).encode())
    version = f"{base}+{digest.hexdigest()[:8]}"
    return RuleSet(version=version, base_version=base, rules=tuple(rules))


@dataclass(frozen=True)
class TextUnit:
    """A piece of a document's text, and where in the document it sat."""

    text: str
    context: str  # one of CONTEXTS
    where: str
    mechanism: str | None = None


def _stronger(a: str, b: str) -> str:
    return a if CONTEXTS.index(a) >= CONTEXTS.index(b) else b


def _excerpt(f: Field, start: int, end: int) -> tuple[str, int, int]:
    lo, hi = f.span_in_source(start, end)
    a = max(0, lo - EXCERPT_RADIUS)
    b = min(len(f.source), hi + EXCERPT_RADIUS)
    return f.source[a:b], lo - a, hi - a


class Engine:
    def __init__(self, ruleset: RuleSet) -> None:
        self.ruleset = ruleset

    def scan(self, units: list[TextUnit]) -> list[SignatureHit]:
        """Every rule against every unit. Keeps one hit per rule and context."""
        best: dict[tuple[str, str], SignatureHit] = {}
        for unit in units:
            if not unit.text.strip():
                continue
            norm = normalise(unit.text)
            for f in norm.fields:
                if f.name == "text":
                    context = unit.context
                elif f.name == "tags":
                    context = "decoded"
                else:  # base64: nobody reads that as words
                    context = _stronger(unit.context, "concealed")
                for rule in self.ruleset.rules:
                    found = rule.search(f.text)
                    if found is None:
                        continue
                    key = (rule.id, context)
                    if key in best:
                        continue
                    excerpt, ms, me = _excerpt(f, *found)
                    obfuscation = f.obfuscation(*found)
                    if f.name == "base64":
                        obfuscation.append("base64")
                    best[key] = SignatureHit(
                        rule_id=rule.id,
                        category=rule.category,
                        severity=rule.severity,
                        points=rule.points,
                        context=context,
                        where=unit.where,
                        excerpt=excerpt,
                        match_start=ms,
                        match_end=me,
                        part=f.name,
                        obfuscation=obfuscation,
                        mechanism=unit.mechanism,
                    )
        return sorted(best.values(), key=lambda h: (h.rule_id, CONTEXTS.index(h.context)))
