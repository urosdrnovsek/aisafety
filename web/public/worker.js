// One runtime per session. Never write documents into the virtual filesystem.
async function start() {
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
  const scan = py.globals.get("scan");
  self.onmessage = ({ data }) => {
    const input = new Uint8Array(data.bytes);
    try {
      postMessage(JSON.parse(scan(input, data.extension)));
    } catch {
      postMessage({
        error: "Analysis stopped. Try a smaller, readable document.",
      });
    } finally {
      input.fill(0);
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
