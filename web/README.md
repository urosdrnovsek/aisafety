# LearnFutura AI document scanner

A static, browser-only front end for Unseen and Cleanroom. Use the source from
the same checkout for both engines. No Python server, API keys, uploads or
database are needed. All runtime assets are self-hosted.

## Design permissions

The [LearnFutura interface](public/DESIGN-LICENSE.txt) is reserved. The deployment instructions below are for authorized LearnFutura maintainers. Developers can use the [MIT-licensed scanner code](LICENSE) to build their own interface. Keep all licence and notice files in the deployment.

## Website agent handoff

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
checks the mobile width, disconnects before scanning the HTML sample, inspects
downloaded results, checks PDF, DOCX, Markdown and text, and rejects bad input.
On staging verify the same sample scores 100 with QUARANTINE and inspect
the network panel for static asset GETs only. Test target browsers before launch.

## Limits

- One file up to 10 MB. The worker receives bytes and a format suffix only.
  It runs the repository's Python adapter and scoring code using Pyodide.
  The original remains untouched even when the result says QUARANTINE.
- A fresh worker loads for each document. Once ready, that scan can finish
  offline. Reopening or starting another scan may need network access for assets.
  Scanning stops after 30 seconds. Resource-heavy files can still exhaust browser
  memory. This does not provide the desktop CLI's process limits.
- Reports show at most 100 Unseen findings with shortened excerpts and up to
  20 parser notes. Scoring uses the full analysis. JSON exports contain private
  excerpts and filenames. The app does not persist documents or results.
- Detection is heuristic and instruction matching focuses on English.
  Scanned images need separate OCR. A low score does not certify safety.
