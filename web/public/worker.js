// All assets are local. File bytes only arrive after initialization finishes.
async function start() {
  importScripts("./pyodide.js");
  const py = await loadPyodide({ indexURL: new URL(".", location.href).href });
  const archive = await fetch("./scanner.zip");
  if (!archive.ok) throw Error("Scanner unavailable");
  py.unpackArchive(await archive.arrayBuffer(), "zip");
  await py.loadPackage(["lxml", "cryptography", "charset-normalizer"], {
    checkIntegrity: true,
  });
  py.runPython("from scanner import scan");
  const scan = py.globals.get("scan");
  self.onmessage = ({ data }) => {
    try {
      postMessage(JSON.parse(scan(new Uint8Array(data.bytes), data.extension)));
    } catch {
      postMessage({
        error: "Analysis stopped. Try a smaller, readable document.",
      });
    }
  };
  postMessage({ ready: true });
}
start().catch((e) => {
  console.error("Scanner startup failed", e);
  postMessage({
    error: "Scanner could not load. Check the connection and reload the page.",
  });
});
