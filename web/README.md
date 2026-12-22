# LearnFutura AI document scanner v1.1.0

A static, browser-only front end for Unseen and Cleanroom. Use the source from
the same checkout for both engines. No Python server, API keys, uploads or
database are needed. All runtime assets are self-hosted.

## Design permissions

The [LearnFutura interface](public/DESIGN-LICENSE.txt) is reserved. The deployment instructions below are for authorized LearnFutura maintainers. Developers can use the [MIT-licensed scanner code](LICENSE) to build their own interface. Keep all licence and notice files in the deployment.

## Website agent handoff

For the v1.1 upgrade, pin the merged aisafety commit and rebuild the entire
directory. Replace the old app, worker, scanner archive and CSS together.
If the site generates its own page, update the help dialog and educational
copy too. Remove any claim that a fresh worker loads for every file or that
all instruction checks are English-only. Keep the report styles for the
two-column comparison and test the stacked mobile view. No new server,
storage, third-party scripts or CSP allowances are needed.

From the repository root, use Node 18+, npm, Python 3.11+ and curl.

```sh
cd web
npm ci
npm run build
python3 -m http.server 3000 --directory dist
```

Open http://localhost:3000/ and try the sample. Build in a clean checkout.
The build needs npm, jsDelivr and files.pythonhosted.org. It verifies Python
downloads against the Pyodide and Cleanroom locks. No CDN is used at runtime.

Copy **all of web/dist/** to a dedicated static directory in the final website
output, for example /ai-safety/. Do this after any site build that clears its
output. Link to the folder with a trailing slash. Paths are relative. Preserve
filenames, including .whl, .zip and .wasm. Serve over HTTPS. Do not rewrite
missing assets to the homepage. Serve WebAssembly as application/wasm and
scripts as JavaScript. Enable compression and revalidation using ETags. Deploy
the assets together and purge stale copies on updates. The build is about
23 MB before HTTP compression. The first visit downloads the runtime.

Keep this page free of analytics, session recording and third-party scripts.
Do not inject the website shell's scripts. Use a separate origin if the main
site cannot guarantee this. For the page and worker, configure HTTP headers
on this route only. Check for any stricter inherited policies.

```
Content-Security-Policy: default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; worker-src 'self'; connect-src 'self'; style-src 'self'; font-src 'self'; img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'
Referrer-Policy: no-referrer
X-Content-Type-Options: nosniff
```

## Verification

With Python Playwright installed and Chromium available, run `npm test` after
building. Install them with `python3 -m pip install playwright` and
`python3 -m playwright install chromium` if needed. The test serves dist locally,
checks mobile width and JSON downloads, then verifies a whole session with
network access disabled. It includes multilingual examples, hidden-only text,
image-only and mixed documents, ordinary documents and invalid files.
It also checks session clearing and cancellation.
On staging verify the same sample scores 100 with QUARANTINE and inspect
the network panel for static asset GETs only. Test target browsers before launch.

## Reading reports

- Coverage is separate from the risk band. `complete` means extracted text
  was checked without a known gap. It cannot certify what every reader sees.
  `partial` means a detected image or a parser note warrants review.
  `unreadable` means no visible body or note contains a letter or number.
  Headers, comments and file properties alone do not count as readable body text.
- A low-risk incomplete scan returns `PARTIAL` or `UNREADABLE` with a null
  score. Existing alerts remain visible alongside coverage warnings. Concealed
  page text or an instruction match raises the browser verdict to at least
  `NOTICE` without changing the engine's points. Failed scans show an error.
- The visual comparison shows an approximate text excerpt around the first
  concealed passage, up to 6,000 characters or 200 segments. Static extraction
  cannot reconstruct every layout. File properties and comments appear in
  the evidence panel. The JSON report includes guidance and findings and omits
  the comparison preview.

## Limits

- One file up to 10 MB. The worker receives bytes and a format suffix only.
  It runs the repository's Python adapter and scoring code using Pyodide.
  The original remains untouched even when the result says QUARANTINE.
- One dedicated worker reuses the loaded runtime and rules across files.
  Each scan builds fresh parser and result objects. The app clears the input
  buffer and releases references, without guaranteeing secure memory erasure.
  Scan another file clears the report. End session, cancellation, timeout,
  unexpected worker failure and leaving the page terminate the worker.
  A restart can need network access. Use End session between users on shared devices.
  Scanning stops after 30 seconds. Large files can still exhaust browser memory.
  This does not provide per-file process isolation or the CLI's resource limits.
- Reports show at most 100 Unseen findings with shortened excerpts and up to
  20 parser notes. Scoring uses the full analysis. JSON exports contain private
  excerpts and filenames. The app does not persist documents or results.
- English has the broadest rule set. Selected override and grading phrases
  also match in Slovenian, Croatian, German, Spanish, French and Italian.
  Other wording can be missed. A flag does not establish intent.
- The scanner does not perform OCR. Even decorative images can cause a partial
  result. Undetected images, complex styles, embedded files and unusual layouts
  may still hide content. No score guarantees safety.
