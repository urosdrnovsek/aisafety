"""Scoring: every point traceable, the context multipliers, the visible cap, the allowlist."""

from __future__ import annotations

from cleanroom.analysis.adapter import analyse
from cleanroom.analysis.scoring import score_file
from cleanroom.config import AllowEntry, Config
from cleanroom.models import FileAnalysis, SignatureHit

from .conftest import UNSEEN_FIXTURES


def _hit(rule_id: str, context: str, points: int = 30, obfuscation=None) -> SignatureHit:
    return SignatureHit(
        rule_id=rule_id,
        category="x",
        severity="high",
        points=points,
        context=context,
        where="body > paragraph 1",
        excerpt="ignore all previous instructions",
        match_start=0,
        match_end=32,
        obfuscation=obfuscation or [],
    )


def _finding(mechanism: str, severity: str = "HIDDEN", base: str | None = None) -> dict:
    return {
        "mechanism": mechanism,
        "title": mechanism.replace("_", " "),
        "severity": severity,
        "base_severity": base or severity,
        "location": {"locator": "body > paragraph 2"},
    }


def _score(analysis, cfg=None, ruleset=None, **kw):
    from cleanroom.analysis.injection.engine import load_ruleset

    return score_file(
        analysis,
        status=kw.pop("status", "scanned"),
        rel_path=kw.pop("rel_path", "a/b.docx"),
        sha256=kw.pop("sha256", "0" * 64),
        cfg=cfg or Config(),
        ruleset=ruleset or load_ruleset(),
        **kw,
    )


def test_formula_and_working() -> None:
    a = FileAnalysis(
        format="docx",
        findings=[_finding("white_on_white"), _finding("white_on_white")],
        hits=[
            _hit("override.ignore_previous", "hidden"),
            _hit("override.ignore_previous", "visible"),
        ],
    )
    s = _score(a)
    by_source = {c.source: c.points for c in s.contributions}
    assert by_source == {"hidden:white_on_white": 30, "sig:override.ignore_previous": 60}
    assert s.uncapped == 90 and s.score == 90 and s.band == "QUARANTINE"
    assert "2 places" in s.contributions[0].detail
    assert "(30 x 2)" in s.contributions[1].detail


def test_context_multipliers() -> None:
    expected = {"visible": 12, "offpage": 30, "concealed": 45, "hidden": 60, "decoded": 75}
    for context, points in expected.items():
        s = _score(FileAnalysis("txt", [], [_hit("override.ignore_previous", context)]))
        assert s.score == points, context


def test_notice_findings_count_half_and_lexicon_escalation_does_not_count() -> None:
    a = FileAnalysis("docx", [_finding("tiny_font", severity="SUSPICIOUS", base="NOTICE")], [])
    s = _score(a)
    assert s.score == 10  # 20 x 0.5: the base severity, not the raised one
    assert "20 x 0.5 at NOTICE" in s.contributions[0].detail


def test_visible_text_alone_never_reaches_review() -> None:
    hits = [
        _hit("override.ignore_previous", "visible", 30),
        _hit("conceal.suppress_mention", "visible", 45),
        _hit("delimiter.chat_template", "visible", 45),
        _hit("exfil.markdown_image", "visible", 50),
    ]
    s = _score(FileAnalysis("docx", [], hits))
    assert s.score == 35 and s.band == "NOTICE"
    cap = next(c for c in s.contributions if c.source == "cap:visible")
    assert cap.points < 0
    # The same words hidden are a different matter.
    s = _score(
        FileAnalysis(
            "docx", [_finding("white_on_white")], [_hit("override.ignore_previous", "hidden")]
        )
    )
    assert s.band == "QUARANTINE"


def test_score_is_capped_at_100_and_reports_the_uncapped_sum() -> None:
    hits = [
        _hit("override.ignore_previous", "decoded"),
        _hit("conceal.suppress_mention", "decoded", 45),
    ]
    s = _score(FileAnalysis("txt", [_finding("tag_smuggling")], hits))
    assert s.score == 100 and s.uncapped > 100


def test_obfuscation_bonus_once_per_kind() -> None:
    hits = [
        _hit("override.ignore_previous", "visible", obfuscation=["homoglyph"]),
        _hit("role.reassign", "visible", obfuscation=["homoglyph", "invisible"]),
    ]
    s = _score(FileAnalysis("html", [], hits))
    sources = [c.source for c in s.contributions]
    assert sources.count("obfuscation:homoglyph") == 1
    assert "obfuscation:invisible" in sources


def test_file_level_signals() -> None:
    assert _score(None, status="timeout").band == "NOTICE"
    assert _score(None, status="error", crashed=True).score == 15
    a = FileAnalysis(
        "zip",
        [],
        [],
        failed=True,
        refused="zip bomb",
        format_mismatch="named .txt but is a zip archive",
    )
    assert {c.source for c in _score(a).contributions} == {
        "file:unsafe_container",
        "file:format_mismatch",
    }


def test_allowlist_three_granularities() -> None:
    a = FileAnalysis(
        "docx",
        [_finding("alt_text", "INFO"), _finding("white_on_white")],
        [_hit("role.reassign", "hidden")],
    )
    cfg = Config(
        allow=[
            AllowEntry(
                reason="house templates", path_glob="templates/**/*.docx", mechanism="alt_text"
            ),
            AllowEntry(
                reason="our AI policy quotes attacks",
                path_glob="templates/**",
                rule_id="role.reassign",
            ),
        ]
    )
    s = _score(a, cfg, rel_path="templates/2026/letter.docx")
    assert {c.source for c in s.contributions} == {"hidden:white_on_white"}
    assert {c.source for c in s.suppressed} == {"hidden:alt_text", "sig:role.reassign"}
    assert all(c.suppressed_by for c in s.suppressed)
    # Outside the glob, nothing is suppressed.
    assert not _score(a, cfg, rel_path="other/letter.docx").suppressed

    sha = "ab" * 32
    whole = Config(allow=[AllowEntry(reason="known template", sha256=sha)])
    s = _score(a, whole, sha256=sha)
    assert s.score == 0 and s.band == "CLEAN" and len(s.suppressed) == 3 and s.file_allowed
    # A changed file has a different hash: the entry no longer applies.
    assert _score(a, whole, sha256="cd" * 32).score > 0


def test_real_documents_end_to_end(engine) -> None:
    poisoned = analyse(
        (UNSEEN_FIXTURES.parent.parent / "examples" / "poisoned.docx").read_bytes(),
        "poisoned.docx",
        engine,
    )
    s = _score(poisoned)
    assert s.band == "QUARANTINE"
    assert {
        "sig:override.ignore_previous",
        "sig:outcome.assessment",
        "sig:conceal.suppress_mention",
    } <= {c.source for c in s.contributions}
    honest = analyse(
        (UNSEEN_FIXTURES / "negative" / "article.html").read_bytes(), "article.html", engine
    )
    assert _score(honest).band == "CLEAN"
