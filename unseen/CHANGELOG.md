# Changelog

## 0.2.0

- HTML input. Hidden text is found through CSS the page declares itself:
  - colour against background, `font-size:0` and `opacity:0`;
  - off-screen positioning;
  - `display:none`, `visibility:hidden`, the `hidden` attribute, `mso-hide:all` and zero-height boxes;
  - comments, alt text, screen-reader-only text, `<title>` and `<meta>` descriptions.
- `scan_bytes(data, name)` scans in memory, with nothing written to disk. In 0.1.0 it went through a temp file.
- `Finding.base_severity`, and `base_severity` in the JSON output: the severity before the instruction lexicon raised it.
- `Segment.order`: the span each piece of a block came from.
- `ScanResult.unsafe`, and `unsafe` in the JSON output: the file was refused as an attack on parsers, not merely unreadable.
- A `py.typed` marker, so type checkers use unseen's annotations.

## 0.1.0

- First release: .docx, .pdf and plain text; terminal, HTML and JSON reports.
