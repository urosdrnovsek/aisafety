// Runs only in the scanner worker. Load code and models before accepting files.
const imageReader = (() => {
  const languages = new Set(["eng", "deu", "slv", "hrv", "spa", "ita", "fra"]);
  let assets, model, language;

  async function binary(path) {
    const response = await fetch(path);
    if (!response.ok) throw Error("Missing OCR resource");
    return new Uint8Array(await response.arrayBuffer());
  }

  async function prepare(code) {
    language = code;
    model = null;
    if (code === "off") return false;
    if (!languages.has(code)) throw Error("Unknown OCR language");
    if (!assets) {
      importScripts("./tesseract-core-lstm.js");
      assets = Promise.all([
        import("./pdfium.js"),
        binary("./pdfium.wasm"),
        binary("./tesseract-core-lstm.wasm"),
      ]);
    }
    const [, bytes] = await Promise.all([
      assets,
      binary("./" + code + ".traineddata"),
    ]);
    model = bytes;
    return true;
  }

  // Decode one embedded raster locally. Never resolve a document URL.
  async function raster(bytes) {
    const bitmap = await createImageBitmap(new Blob([bytes]));
    try {
      const scale = Math.min(2, 2000 / Math.max(bitmap.width, bitmap.height));
      const w = Math.round(bitmap.width * scale),
        h = Math.round(bitmap.height * scale);
      if (Math.min(w, h) < 16) throw Error("Image too small");
      const canvas = new OffscreenCanvas(w, h);
      const ctx = canvas.getContext("2d");
      ctx.fillStyle = "white";
      ctx.fillRect(0, 0, w, h);
      ctx.drawImage(bitmap, 0, 0, w, h);
      const data = ctx.getImageData(0, 0, w, h).data;
      return { data, width: w, height: h, channels: 4 };
    } finally {
      bitmap.close();
    }
  }

  async function render(pdf, index) {
    const page = pdf.getPage(index);
    try {
      const { originalWidth: w, originalHeight: h } = page.getOriginalSize();
      const scale = Math.min(4, 2000 / Math.max(w, h));
      if (!(Math.min(w, h) * scale >= 16)) throw Error("Invalid page size");
      return {
        ...(await page.render({
          scale,
          colorSpace: "Gray",
          renderFormFields: false,
        })),
        channels: 1,
      };
    } finally {
      page.close();
    }
  }

  function recognize(core, api, { data, width, height, channels }) {
    if (data.length !== width * height * channels)
      throw Error("Invalid pixels");
    const ptr = core._malloc(data.length);
    if (!ptr) throw Error("No image memory");
    try {
      core.HEAPU8.set(data, ptr);
      api.SetImage(ptr, width, height, channels, width * channels);
      api.SetSourceResolution(200);
      const text = api.GetUTF8Text().trim();
      return JSON.stringify({ text, confidence: api.MeanTextConf() });
    } finally {
      api.Clear();
      core._free(ptr);
    }
  }

  // Allocate native state per document. Reuse only the static binaries and model.
  function session(input) {
    let core, api, library, pdf;
    async function read(number, position, total, image) {
      postMessage({
        progress: "Reading images locally · " + position + " of " + total,
      });
      if (!core) {
        const [module, pdfBytes, wasmBinary] = await assets;
        core = await TesseractCore({ wasmBinary, printErr: () => {} });
        core.FS.writeFile(language + ".traineddata", model);
        api = new core.TessBaseAPI();
        if (api.Init(null, language, 1) !== 0) throw Error("OCR unavailable");
        // Sparse text mode also recognises single lines on an otherwise empty page.
        api.SetPageSegMode(11);
        if (!image) {
          library = await module.PDFiumLibrary.init({ wasmBinary: pdfBytes });
          pdf = await library.loadDocument(input);
        }
      }
      const pixels = image
        ? await raster(image)
        : await render(pdf, number - 1);
      return recognize(core, api, pixels);
    }
    return {
      read: model ? read : null,
      language,
      close() {
        pdf?.destroy();
        library?.destroy();
        if (api) {
          api.End();
          core.destroy(api);
        }
      },
    };
  }
  return { prepare, session };
})();
