# JSON output, schema 1

`unseen scan --format json` writes one JSON document. cleanroom and CI integrations consume it. Fields are only ever added within schema 1. Removing or changing the meaning of a field means schema 2.

The output is ASCII-only (`ensure_ascii`). Invisible characters therefore appear as `​`-style escapes and can't hide in the report either.

```json
{
  "schema": 1,
  "tool": "unseen",
  "version": "0.2.0",
  "files": [ FileResult, ... ]
}
```

## FileResult

| field | type | meaning |
|---|---|---|
| `path` | string | the path as given on the command line |
| `format` | string | `docx`, `pdf`, `html`, `text`, or `unknown` if unreadable |
| `failed` | bool | the file could not be read at all (unsupported, corrupt, or refused as unsafe) |
| `unsafe` | bool | reading stopped because the file is built to attack parsers (a DTD in an Office part, a zip bomb, path tricks). Added in 0.2.0 |
| `errors` | string[] | why reading failed, or what went wrong part-way |
| `notes` | string[] | things worth knowing that are not findings (missing theme part, style loop, ...) |
| `max_severity` | string or null | `INFO`, `NOTICE`, `SUSPICIOUS`, `HIDDEN`, or null for no findings |
| `counts` | object | number of findings per severity name |
| `visible_chars` | int | characters a person sees on the page |
| `machine_chars` | int | characters a text extractor can read |
| `hidden_chars` | int | `machine_chars - visible_chars` |
| `duration_ms` | int | scan time |
| `findings` | Finding[] | in document order |

## Finding

| field | type | meaning |
|---|---|---|
| `detector` | string | the detector that produced it (see `unseen detectors`) |
| `mechanism` | string | what is going on, for example `white_on_white` or `tag_smuggling`; stable identifiers |
| `title` | string | short human title, for display |
| `severity` | string | `INFO`, `NOTICE`, `SUSPICIOUS`, `HIDDEN` |
| `severity_level` | int | 0 to 3, the same scale |
| `base_severity` | string | the severity before instruction-like wording raised it; equals `severity` when nothing did. Added in 0.2.0 |
| `conceals` | bool | the whole span is not shown to a person |
| `off_page` | bool | the content is not part of the page at all: comments, alt text, metadata, deletions, annotations, attachments |
| `likely_injection` | bool | HIDDEN and the text reads like an instruction to an AI |
| `matches` | string[] | instruction-lexicon categories matched: `override`, `role`, `grading`, `exfil`, `delimiter` |
| `explanation` | string | one sentence for people |
| `evidence` | object | mechanism-specific facts, for example `colour`, `background`, `ratio`, `size_pt`, `render_mode`, `decoded`, `characters` |
| `location.source` | string | `body`, `header1`, `comments`, `docProps`, `page:3`, ... |
| `location.locator` | string | for example `body > paragraph 14 > run 2` or `page:3 bbox:(72,700,540,712)` |
| `location.kind` | string | `text`, `header_footer`, `note`, `comment`, `alt_text`, `metadata`, `deleted`, `annotation`, `attachment` |
| `location.order` | int | position in document or painting order; findings on the same text share it |
| `text` | string | the span's text, complete unless `--max-excerpt` was given |
| `text_truncated` | bool | whether `text` was cut by `--max-excerpt` |

When a finding decodes something, as `tag_smuggling` and `variation_selector_smuggling` do, the plaintext is in `evidence.decoded`.
