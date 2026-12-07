"""Configuration: .cleanroom.toml in the scan root, defaults, the allowlist, user rules."""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from datetime import date
from importlib import resources
from pathlib import Path
from typing import Any

import pathspec

from cleanroom.models import BANDS

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

CONFIG_NAME = ".cleanroom.toml"

FORMAT_EXTENSIONS = {
    "docx": (".docx", ".docm"),
    "pdf": (".pdf",),
    "html": (".html", ".htm", ".xhtml"),
    "txt": (".txt",),
    "md": (".md", ".markdown"),
}
DEFAULT_FORMATS = ["docx", "pdf", "txt", "md", "html"]
FAIL_ON = ("notice", "review", "quarantine", "never")


class ConfigError(ValueError):
    """The configuration is wrong. The message names the file and the key."""


@dataclass
class ScanSettings:
    exclude: list[str] = field(default_factory=list)
    max_file_size_mb: float = 50.0
    timeout_seconds: float = 30.0
    formats: list[str] = field(default_factory=lambda: list(DEFAULT_FORMATS))
    follow_symlinks: bool = False
    jobs: int | None = None
    memory_limit_mb: int | None = None  # RLIMIT_AS per worker, POSIX only

    def extensions(self) -> dict[str, str]:
        return {ext: fmt for fmt in self.formats for ext in FORMAT_EXTENSIONS[fmt]}


@dataclass
class Thresholds:
    fail_on: str = "review"
    notice: int = 15
    review: int = 40
    quarantine: int = 70

    def band(self, score: int) -> str:
        if score >= self.quarantine:
            return "QUARANTINE"
        if score >= self.review:
            return "REVIEW"
        if score >= self.notice:
            return "NOTICE"
        return "CLEAN"


@dataclass
class ReportSettings:
    max_detailed: int = 500  # HTML: files shown in full; the rest are summarised
    full_excerpts: bool = False
    mask: bool = True  # mask e-mail addresses and long numbers in excerpts


@dataclass
class AllowEntry:
    reason: str
    sha256: str | None = None
    path_glob: str | None = None
    mechanism: str | None = None
    rule_id: str | None = None
    added: str | None = None
    _spec: pathspec.GitIgnoreSpec | None = field(default=None, repr=False, compare=False)

    def path_matches(self, rel_path: str) -> bool:
        if self.path_glob is None:
            return True
        if self._spec is None:
            self._spec = pathspec.GitIgnoreSpec.from_lines([self.path_glob])
        return self._spec.match_file(rel_path)

    def describe(self) -> str:
        if self.sha256:
            return f"sha256 {self.sha256[:12]}: {self.reason}"
        what = self.mechanism or self.rule_id
        return f"{what} in {self.path_glob}: {self.reason}"


@dataclass
class ScoringConfig:
    mechanisms: dict[str, int]
    severity_weight: dict[str, float]
    context: dict[str, float]
    obfuscation: dict[str, int]
    file: dict[str, int]
    visible_signature_cap: int
    unknown_mechanism: int


@dataclass
class Config:
    scan: ScanSettings = field(default_factory=ScanSettings)
    thresholds: Thresholds = field(default_factory=Thresholds)
    report: ReportSettings = field(default_factory=ReportSettings)
    allow: list[AllowEntry] = field(default_factory=list)
    rules: list[dict[str, Any]] = field(default_factory=list)
    scoring: ScoringConfig = field(default_factory=lambda: default_scoring())
    path: Path | None = None

    def summary(self) -> dict[str, Any]:
        """What a report records about the settings it ran with."""
        return {
            "config_file": self.path.name if self.path else None,
            "formats": self.scan.formats,
            "max_file_size_mb": self.scan.max_file_size_mb,
            "timeout_seconds": self.scan.timeout_seconds,
            "follow_symlinks": self.scan.follow_symlinks,
            "exclude": self.scan.exclude,
            "thresholds": {
                "notice": self.thresholds.notice,
                "review": self.thresholds.review,
                "quarantine": self.thresholds.quarantine,
                "fail_on": self.thresholds.fail_on,
            },
            "allowlist_entries": len(self.allow),
            "user_rules": len(self.rules),
        }


def _load_toml(text: str, where: str) -> dict[str, Any]:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{where}: not valid TOML: {exc}") from None


def default_scoring() -> ScoringConfig:
    raw = _load_toml(
        resources.files("cleanroom.analysis").joinpath("scoring.toml").read_text("utf-8"),
        "scoring.toml",
    )
    return ScoringConfig(
        mechanisms={k: int(v) for k, v in raw["mechanisms"].items()},
        severity_weight={k: float(v) for k, v in raw["severity_weight"].items()},
        context={k: float(v) for k, v in raw["context"].items()},
        obfuscation={k: int(v) for k, v in raw["obfuscation"].items()},
        file={k: int(v) for k, v in raw["file"].items()},
        visible_signature_cap=int(raw["visible_signature_cap"]),
        unknown_mechanism=int(raw["unknown_mechanism"]),
    )


def _check_keys(table: dict[str, Any], allowed: set[str], where: str) -> None:
    unknown = set(table) - allowed
    if unknown:
        raise ConfigError(
            f"{where}: unknown key(s) {', '.join(sorted(unknown))} "
            f"(expected: {', '.join(sorted(allowed))})"
        )


def _number(value: Any, where: str, *, minimum: float = 0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < minimum:
        raise ConfigError(f"{where}: must be a number of at least {minimum:g}")
    return float(value)


def _strings(value: Any, where: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"{where}: must be a list of strings")
    return list(value)


def _apply_scan(s: ScanSettings, t: dict[str, Any], where: str) -> None:
    _check_keys(
        t,
        {"exclude", "max_file_size_mb", "timeout_seconds", "formats", "follow_symlinks", "jobs",
         "memory_limit_mb"},
        where,
    )  # fmt: skip
    if "exclude" in t:
        s.exclude = _strings(t["exclude"], f"{where}.exclude")
    if "max_file_size_mb" in t:
        s.max_file_size_mb = _number(t["max_file_size_mb"], f"{where}.max_file_size_mb")
    if "timeout_seconds" in t:
        s.timeout_seconds = _number(t["timeout_seconds"], f"{where}.timeout_seconds", minimum=1)
    if "formats" in t:
        formats = _strings(t["formats"], f"{where}.formats")
        bad = [f for f in formats if f not in FORMAT_EXTENSIONS]
        if bad or not formats:
            raise ConfigError(
                f"{where}.formats: unknown format(s) {', '.join(bad) or '(none given)'} "
                f"(expected some of: {', '.join(FORMAT_EXTENSIONS)})"
            )
        s.formats = formats
    if "follow_symlinks" in t:
        if not isinstance(t["follow_symlinks"], bool):
            raise ConfigError(f"{where}.follow_symlinks: must be true or false")
        s.follow_symlinks = t["follow_symlinks"]
    if "jobs" in t:
        s.jobs = int(_number(t["jobs"], f"{where}.jobs", minimum=1))
    if "memory_limit_mb" in t:
        s.memory_limit_mb = int(
            _number(t["memory_limit_mb"], f"{where}.memory_limit_mb", minimum=64)
        )


def _apply_thresholds(th: Thresholds, t: dict[str, Any], where: str) -> None:
    _check_keys(t, {"fail_on", "notice", "review", "quarantine"}, where)
    if "fail_on" in t:
        if t["fail_on"] not in FAIL_ON:
            raise ConfigError(f"{where}.fail_on: must be one of {', '.join(FAIL_ON)}")
        th.fail_on = t["fail_on"]
    for key in ("notice", "review", "quarantine"):
        if key in t:
            setattr(th, key, int(_number(t[key], f"{where}.{key}", minimum=1)))
    if not th.notice < th.review < th.quarantine <= 100:
        raise ConfigError(f"{where}: need notice < review < quarantine <= 100")


def _apply_report(r: ReportSettings, t: dict[str, Any], where: str) -> None:
    _check_keys(t, {"max_detailed", "full_excerpts", "mask"}, where)
    if "max_detailed" in t:
        r.max_detailed = int(_number(t["max_detailed"], f"{where}.max_detailed", minimum=1))
    for key in ("full_excerpts", "mask"):
        if key in t:
            if not isinstance(t[key], bool):
                raise ConfigError(f"{where}.{key}: must be true or false")
            setattr(r, key, t[key])


def _apply_scoring(sc: ScoringConfig, t: dict[str, Any], where: str) -> None:
    tables = {"mechanisms", "severity_weight", "context", "obfuscation", "file"}
    _check_keys(t, tables | {"visible_signature_cap", "unknown_mechanism"}, where)
    for name in tables:
        if name not in t:
            continue
        target = getattr(sc, name)
        if not isinstance(t[name], dict):
            raise ConfigError(f"{where}.{name}: must be a table")
        for key, value in t[name].items():
            here = f"{where}.{name}.{key}"
            if name in ("severity_weight", "context"):
                if key not in target:
                    raise ConfigError(f"{here}: unknown key (expected: {', '.join(target)})")
                target[key] = _number(value, here)
            else:
                if name != "mechanisms" and key not in target:
                    raise ConfigError(f"{here}: unknown key (expected: {', '.join(target)})")
                target[key] = int(_number(value, here))
    for key in ("visible_signature_cap", "unknown_mechanism"):
        if key in t:
            setattr(sc, key, int(_number(t[key], f"{where}.{key}")))


def _allow_entry(t: Any, where: str) -> AllowEntry:
    if not isinstance(t, dict):
        raise ConfigError(f"{where}: must be a table")
    _check_keys(t, {"sha256", "path_glob", "mechanism", "rule_id", "reason", "added"}, where)
    for key, value in t.items():
        if not isinstance(value, (str, date)):
            raise ConfigError(f"{where}.{key}: must be a string")
    reason = str(t.get("reason", "")).strip()
    if not reason:
        raise ConfigError(f"{where}: every allowlist entry needs a reason")
    entry = AllowEntry(
        reason=reason,
        sha256=(t.get("sha256") or None),
        path_glob=t.get("path_glob"),
        mechanism=t.get("mechanism"),
        rule_id=t.get("rule_id"),
        added=str(t["added"]) if "added" in t else None,
    )
    if entry.sha256:
        sha = entry.sha256.lower()
        if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
            raise ConfigError(f"{where}.sha256: must be a full 64-character SHA-256")
        entry.sha256 = sha
        if entry.path_glob or entry.mechanism or entry.rule_id:
            raise ConfigError(f"{where}: a sha256 entry stands alone (it silences the whole file)")
    else:
        if not entry.path_glob:
            raise ConfigError(
                f"{where}: needs either sha256, or path_glob with mechanism or rule_id"
            )
        if bool(entry.mechanism) == bool(entry.rule_id):
            raise ConfigError(
                f"{where}: a path_glob entry needs exactly one of mechanism or rule_id "
                "(to skip whole paths, use [scan] exclude)"
            )
    return entry


def find_config(start: Path) -> Path | None:
    """The .cleanroom.toml in start or the nearest folder above it."""
    here = start if start.is_dir() else start.parent
    for folder in [here, *here.parents]:
        candidate = folder / CONFIG_NAME
        if candidate.is_file():
            return candidate
    return None


def load_config(path: Path | None) -> Config:
    cfg = Config()
    if path is None:
        return cfg
    where = path.name
    try:
        text = path.read_text("utf-8")
    except OSError as exc:
        raise ConfigError(f"{path}: cannot read: {exc}") from None
    raw = _load_toml(text, where)
    _check_keys(raw, {"scan", "thresholds", "report", "allow", "rule", "scoring"}, where)
    for key, apply in (
        ("scan", lambda t, w: _apply_scan(cfg.scan, t, w)),
        ("thresholds", lambda t, w: _apply_thresholds(cfg.thresholds, t, w)),
        ("report", lambda t, w: _apply_report(cfg.report, t, w)),
        ("scoring", lambda t, w: _apply_scoring(cfg.scoring, t, w)),
    ):
        if key in raw:
            if not isinstance(raw[key], dict):
                raise ConfigError(f"{where} [{key}]: must be a table")
            apply(raw[key], f"{where} [{key}]")
    allow = raw.get("allow", [])
    if not isinstance(allow, list):
        raise ConfigError(f"{where}: use [[allow]] (an array of tables)")
    cfg.allow = [_allow_entry(t, f"{where} [[allow]] {i + 1}") for i, t in enumerate(allow)]
    rules = raw.get("rule", [])
    if not isinstance(rules, list):
        raise ConfigError(f"{where}: use [[rule]] (an array of tables)")
    cfg.rules = rules
    cfg.path = path
    return cfg


def band_at_least(band: str, fail_on: str) -> bool:
    if fail_on == "never":
        return False
    return BANDS.index(band) >= BANDS.index(fail_on.upper())


def _toml_string(value: str) -> str:
    out = value.replace("\\", "\\\\").replace('"', '\\"')
    out = "".join(c if c.isprintable() else f"\\u{ord(c):04x}" for c in out)
    return f'"{out}"'


def append_allow_entry(config_path: Path, entry: dict[str, str]) -> None:
    """Append one [[allow]] table, keeping the rest of the file exactly as it was."""
    lines = ["", "[[allow]]"]
    for key in ("sha256", "path_glob", "mechanism", "rule_id", "reason", "added"):
        if entry.get(key):
            lines.append(f"{key} = {_toml_string(entry[key])}")
    existing = config_path.read_text("utf-8") if config_path.exists() else ""
    if existing and not existing.endswith("\n"):
        existing += "\n"
    new_text = existing + "\n".join(lines) + "\n"
    _load_toml(new_text, config_path.name)  # never write a file that will not load
    config_path.write_text(new_text, "utf-8")
