# aisafety

Small, offline command-line tools that help keep documents from steering AI systems.

| Tool | What it does | Status |
|------|--------------|--------|
| [**unseen**](unseen/) | Shows every character in a document that a language model reads but a human never sees. | v0.2.0 |
| [**cleanroom**](cleanroom/) | Scans a folder of documents for prompt injection before it reaches an AI system: ranked, explained, with an HTML report, SARIF and exit codes. Built on unseen. | v0.1.0 |

No API keys, no accounts, no network calls.

```sh
uv tool install "git+https://github.com/urosdrnovsek/aisafety#subdirectory=cleanroom"
cleanroom demo demo-corpus && cleanroom scan demo-corpus -o report.html
```

Neither tool is on PyPI: the names `unseen` and `cleanroom` there belong to unrelated projects.

[Browser scanner v1.2.0 and deployment guide](web/) — read printed text in scanned PDFs and Word images, compare hidden passages and scan offline after startup.

## Licensing

[Unseen](unseen/LICENSE) and [Cleanroom](cleanroom/LICENSE) are MIT licensed.
The [LearnFutura scanner design](web/public/DESIGN-LICENSE.txt) is reserved.
Reusing the protected interface requires written permission. See the
[web licensing guide](web/LICENSE) for the scope of each licence.
