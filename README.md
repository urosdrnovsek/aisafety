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

[Browser scanner and static deployment guide](web/) — run both engines locally in a browser with WebAssembly.
