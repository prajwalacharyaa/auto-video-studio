// usage: node scripts/render-range.mjs <out.mp4> <part> <parts> [gl] [concurrency]
// Renders slice <part> (0-based) of <parts> equal slices of the "Short" composition at full size (h264, CRF 16,
// yuv420p). Slices rendered with the same settings join losslessly with ffmpeg's concat demuxer (-c copy), so a long
// short can be split across machines. Prints only frame counts (safe for public logs).
import fs from "node:fs";
import os from "node:os";
const TMP = process.env.REMOTION_TMP || `${os.tmpdir()}/remotion-tmp`;
fs.mkdirSync(TMP, { recursive: true });
process.env.TEMP = process.env.TMP = process.env.TMPDIR = TMP;
const { bundle } = await import("@remotion/bundler");
const { renderMedia, selectComposition } = await import("@remotion/renderer");
const path = await import("node:path");
const [out, partS, partsS, gl = "swangle", conc = "2"] = process.argv.slice(2);
const part = Number(partS), parts = Number(partsS);
if (!(parts >= 1 && part >= 0 && part < parts)) throw new Error("usage: render-range.mjs <out.mp4> <part> <parts> [gl] [concurrency]");
const chromiumOptions = { gl };
const serveUrl = await bundle({ entryPoint: path.resolve("src/index.ts"), publicDir: path.resolve("public") });
const composition = await selectComposition({ serveUrl, id: "Short", chromiumOptions });
const total = composition.durationInFrames;
const a = Math.floor((total * part) / parts), b = Math.floor((total * (part + 1)) / parts) - 1;
console.log(`slice ${part + 1}/${parts}: frames ${a}-${b} of ${total}`);
let shown = -1;
const t0 = Date.now();
await renderMedia({
  composition, serveUrl, codec: "h264", crf: 16, pixelFormat: "yuv420p", outputLocation: out, frameRange: [a, b],
  chromiumOptions, concurrency: Number(conc), timeoutInMilliseconds: 300000, muted: true,
  onProgress: ({ renderedFrames }) => {
    const k = Math.floor(renderedFrames / 10);
    if (k !== shown) { shown = k; console.log(`frames ${renderedFrames}/${b - a + 1}  ${((Date.now() - t0) / 1000).toFixed(0)} s`); }
  },
});
console.log("done", ((Date.now() - t0) / 1000).toFixed(0) + " s");
