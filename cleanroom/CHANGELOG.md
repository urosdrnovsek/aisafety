# Changelog

## 0.1.0 (unreleased)

First release.

- `cleanroom scan`:
  - walks folders, honouring `.gitignore`, `.cleanroomignore` and `[scan] exclude`;
  - parses each file in an isolated worker with a per-file timeout;
  - scores every file 0–100 from unseen's hidden-content findings and an injection rule engine, and ranks the files into CLEAN, NOTICE, REVIEW and QUARANTINE.
- 15 injection rules as data (`rules.toml`, version 2026.12.1). Each rule carries examples and negatives, checked at load. Matching happens after normalisation: compatibility forms, look-alike letters, invisible characters, tag smuggling, base64.
- Context multipliers: the same words count for more the better they are hidden. Rules matched only in visible text are capped at 35 points.
- Outputs:
  - console;
  - a self-contained HTML report with a strict CSP;
  - streamed JSON (schema 1);
  - SARIF 2.1.0.
- `.cleanroom.toml`: scan settings, thresholds, scoring overrides, user rules, and an allowlist at three granularities (hash, path plus mechanism, path plus rule). Suppressed findings are always counted.
- `cleanroom allow`, `cleanroom diff`, `cleanroom restore`, `cleanroom demo`, `cleanroom rules`, `cleanroom version`.
- A content-hash cache, keyed on the unseen, rule-set and cleanroom versions.
- Baselines: `--save-baseline` and `--baseline` report what changed.
- `--quarantine DIR` moves files and writes a manifest. A file is hashed again before it moves.
- Exit codes 0, 1, 2 and 3. A GitHub Action (`action.yml` at the repository root) and a pre-commit recipe.
- `SOURCE_DATE_EPOCH` makes every output reproducible byte for byte.
