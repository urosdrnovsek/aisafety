# LearnFutura AI document scanner v1.2.0

A static, browser-only front end for Unseen and Cleanroom. Use the source from
the same checkout for both engines. No Python server, API keys, uploads or
database are needed. All runtime assets are self-hosted.

## Design permissions

The [LearnFutura interface](public/DESIGN-LICENSE.txt) is reserved. The deployment instructions below are for authorized LearnFutura maintainers. Developers can use the [MIT-licensed scanner code](LICENSE) to build their own interface. Keep all licence and notice files in the deployment.

## Website agent handoff

Pin the v1.2 commit and rebuild the entire web directory. The scanner
uses PDFium, Tesseract and local language files. Deploy the OCR worker helper,
the PDFium module, WebAssembly binaries, all seven .traineddata files and
licence notices together with the existing assets. No OCR service, API key,
extra origin or new CSP permission is required.

If the website generates its own page, copy the new **Image text (OCR)**
selector with id `ocr-language` and its options from public/index.html.
Include the new styles for the selector and transcript. Update the educational
copy, help dialog and file allowlists. Replace old guidance about image-only files
and the 23 MB download. Check for any existing site tests that assume every
report has a numeric score or that images cannot be analysed.

From the repository root, use Node 22+, npm, Python 3.11+ and curl.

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
output, for example /tools/ai-scanner/. Do this after any site build that clears its
output. Link to the folder with a trailing slash. Paths are relative. Preserve
filenames, including .whl, .zip, .traineddata and .wasm. Serve over HTTPS. Do not rewrite
missing assets to the homepage. Serve WebAssembly as application/wasm and
scripts as JavaScript. Enable compression and revalidation using ETags. Deploy
the assets together and purge stale copies on updates. The static directory is about
55 MB uncompressed. Startup loads approximately 37 MB before HTTP compression
with English selected. Only the selected language model is requested.
Serve .traineddata as application/octet-stream and pdfium.js as JavaScript.
The OCR engine and recogniser run inside the existing scanner worker.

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
It generates real printed examples as pixels in Chromium, checks OCR on PDF
and DOCX, verifies that image text triggers rules and tests the Off option.
It also checks session clearing and cancellation.
On staging verify the same sample scores 100 with QUARANTINE and inspect
the network panel for static asset GETs only. Test target browsers before launch.

## OCR and privacy

- Choose a printed language or Off before scanning. English is the default.
  Switching languages can fetch a same-origin model. Wait for the ready message
  before disconnecting. The document name and contents never become URLs.
- PDFium renders image-bearing PDF pages at up to 2,000 pixels on the long side.
  The transcript includes visible page text, which can overlap native PDF text.
  DOCX processing checks embedded PNG and JPEG files in word/media in archive
  order. Word image numbers are media indices, not page numbers. They can include
  unused images. External links are never followed.
- Tesseract reads printed text. Handwriting, low resolution, rotation and complex
  layouts can cause errors. OCR confidence describes character recognition, not
  security. Recognition stops at 12 image-bearing pages or 12 embedded files,
  including skipped media, and 12,000 characters per item. Oversized Word images
  (over 10 MB, 20 megapixels or 16,000 pixels on a side) are skipped.
- OCR transcripts are shown separately in memory. Detected instructions are
  scored like visible text and linked to their page or image. Existing hidden
  text and metadata checks still run. JSON omits full transcripts but can
  include private matched excerpts, recognition confidence and locations.
- Coverage `ocr` means all attempted items returned text with confidence at
  least 60/100, with no known gaps. In the absence of a risk finding the
  browser returns band `OCR` with a null score. Lower confidence, omissions,
  missing resources and parser notes retain partial or unreadable warnings.
  Check the transcript against the original before relying on it.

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

- One file up to 10 MB. The worker receives document bytes, a format suffix and the language choice.
  It runs the repository's Python adapter and scoring code using Pyodide.
  The original remains untouched even when the result says QUARANTINE.
- One dedicated worker reuses the loaded runtime and rules across files.
  Each scan builds fresh parser and result objects. The app clears the input
  buffer and releases references, without guaranteeing secure memory erasure.
  Scan another file clears the report. End session, cancellation, timeout,
  unexpected worker failure and leaving the page terminate the worker.
  A restart can need network access. Use End session between users on shared devices.
  Scanning stops after 120 seconds for OCR-enabled PDF and DOCX and 30 seconds otherwise. Large files can still exhaust browser memory.
  This does not provide per-file process isolation or the CLI's resource limits.
- Reports show at most 100 Unseen findings with shortened excerpts and up to
  20 parser notes. Scoring uses the native analysis and the bounded OCR text. JSON exports contain private
  excerpts and filenames. The app does not persist documents or results.
- English has the broadest rule set. Selected override and grading phrases
  also match in Slovenian, Croatian, German, Spanish, French and Italian.
  Other wording can be missed. A flag does not establish intent.
- Even decorative images can cause a partial
  result. Undetected images, complex styles, embedded files and unusual layouts
  may still hide content. No score guarantees safety.
