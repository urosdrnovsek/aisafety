// One scanner runtime per session. OCR uses only self-hosted, preloaded assets.
importScripts("./ocr.js");
let scan;
async function prepare(language) {
  const ocrReady = imageReader.prepare(language).catch(() => false);
  if (!scan) {
    importScripts("./pyodide.js");
    const [py, archive] = await Promise.all([
      loadPyodide({ indexURL: new URL(".", location.href).href }),
      fetch("./scanner.zip").then((response) => {
        if (!response.ok) throw Error("Scanner unavailable");
        return response.arrayBuffer();
      }),
    ]);
    py.unpackArchive(archive, "zip");
    await py.loadPackage(["lxml", "cryptography", "charset-normalizer"], {
      checkIntegrity: true,
    });
    py.runPython("from scanner import scan");
    scan = py.globals.get("scan");
  }
  postMessage({ ready: true, ocr: await ocrReady });
}
self.onmessage = async ({ data }) => {
  if (data.language) {
    try {
      await prepare(data.language);
    } catch {
      postMessage({
        error:
          "Scanner could not load. Check the connection and reload the page.",
      });
    }
    return;
  }
  const input = new Uint8Array(data.bytes);
  const reader = imageReader.session(input);
  try {
    const result = await scan(
      input,
      data.extension,
      reader.read,
      reader.language,
    );
    postMessage(JSON.parse(result));
  } catch {
    postMessage({
      error: "Analysis stopped. Try a smaller, readable document.",
    });
  } finally {
    input.fill(0);
    reader.close();
  }
};
