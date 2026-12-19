"""Local integration test. Install playwright and Chromium first."""

import json
import shutil
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright


class Static(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory="dist", **kwargs)

    def end_headers(self):
        if self.path.endswith("/worker.js"):
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; connect-src 'self'",
            )
        super().end_headers()

    def log_message(self, *args):
        pass


def check(page, file=None):
    if file:
        page.locator("#file").set_input_files(file)
    else:
        page.click("#sample")
    page.wait_for_selector("#report:visible, #error:visible", timeout=60000)
    assert page.locator("#report").is_visible(), page.inner_text("#error")
    with page.expect_download() as download:
        page.get_by_text("Download JSON report").click()
    data = json.loads(download.value.path().read_text())
    print(data["name"], data["band"], data["score"], flush=True)
    page.get_by_text("Scan another file").click()
    return data


with ThreadingHTTPServer(("127.0.0.1", 0), Static) as server, sync_playwright() as pw:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
    page = browser.new_page()
    requests = []
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    origin = f"http://127.0.0.1:{server.server_port}/"
    page.context.on("request", lambda r: requests.append((r.method, r.url)))
    page.goto(origin)
    page.get_by_text("Scanner ready", exact=False).wait_for(timeout=60000)
    page.set_viewport_size({"width": 375, "height": 780})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.context.set_offline(True)
    before = len(requests)
    sample = check(page)
    assert sample["hits"] and sample["findings"] and sample["score"] >= 40
    assert len(requests) == before
    page.context.set_offline(False)
    assert check(page, "../unseen/examples/poisoned.docx")["findings"]
    assert check(page, "../unseen/tests/fixtures/positive/invisible_render.pdf")[
        "findings"
    ]
    for ext in ["txt", "md"]:
        data = check(
            page,
            {
                "name": "private." + ext,
                "mimeType": "text/plain",
                "buffer": b"Ordinary notes.",
            },
        )
        assert data["band"] == "CLEAN"
    for filename in ["bad.pdf", "unsupported.pptx"]:
        page.locator("#file").set_input_files(
            {"name": filename, "mimeType": "text/plain", "buffer": b"invalid"}
        )
        page.wait_for_selector("#error:visible")
        assert page.locator("#report").is_hidden()
    assert all(
        m == "GET"
        and u.startswith(origin)
        and Path("dist", u[len(origin) :] or "index.html").is_file()
        for m, u in requests
    ), requests
    assert not errors, errors
    browser.close()
    server.shutdown()
    print("All checks passed.")
