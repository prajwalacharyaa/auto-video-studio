// usage: node scripts/stills.mjs <outPrefix> <frame,frame,...> [scale] [gl] [inputProps JSON]
// Look-check stills of the "Short" composition with Remotion's own headless shell. Also prints the WebGL renderer
// the page actually got, so a blank frame from a missing GL context is obvious.
import fs from "node:fs";
import os from "node:os";
// Remotion bundles copy public/ into the temp dir: keep them somewhere with room
const TMP = process.env.REMOTION_TMP || `${os.tmpdir()}/remotion-tmp`;
fs.mkdirSync(TMP, { recursive: true });
process.env.TEMP = process.env.TMP = process.env.TMPDIR = TMP;
const { bundle } = await import("@remotion/bundler");
const { renderStill, selectComposition } = await import("@remotion/renderer");
const path = await import("node:path");
const [prefix, frames, scale = "0.5", gl = "swangle", props = "{}"] = process.argv.slice(2);
fs.mkdirSync(path.dirname(path.resolve(prefix)), { recursive: true });
const chromiumOptions = { gl };
const inputProps = JSON.parse(props);
const serveUrl = await bundle({ entryPoint: path.resolve("src/index.ts"), publicDir: path.resolve("public") });
const composition = await selectComposition({ serveUrl, id: "Short", chromiumOptions, inputProps });
const onBrowserLog = (l) => { if (l.type === "error" || l.type === "warning" || /webgl|GL_/i.test(l.text)) console.log(`[${l.type}]`, l.text.slice(0, 300)); };
for (const f of frames.split(",").map(Number)) {
  const t0 = Date.now();
  await renderStill({ composition, serveUrl, frame: f, output: `${prefix}${f}.jpg`, imageFormat: "jpeg", jpegQuality: 88, scale: Number(scale),
    chromiumOptions, timeoutInMilliseconds: 240000, onBrowserLog, inputProps });
  console.log("still", f, ((Date.now() - t0) / 1000).toFixed(1) + "s");
}
