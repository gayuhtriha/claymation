// Still frame + lembar kontak v_sheet.jpg untuk cek tampilan sesuai gaya-claymation.md.
import { bundle } from "@remotion/bundler";
import { ensureBrowser, renderStill, selectComposition } from "@remotion/renderer";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const tmp = process.env.TEMP_DIR || (fs.existsSync("D:/") ? "D:/remotion-tmp" : path.join(os.tmpdir(), "remotion-tmp"));
fs.mkdirSync(tmp, { recursive: true });
process.env.TEMP = process.env.TMP = tmp;

const [prefix, frames, scale = "0.5"] = process.argv.slice(2);
if (!prefix || !frames) { console.error("pakai: node scripts/stills.js <prefix> <f1,f2,...> [skala]"); process.exit(1); }
const id = process.env.FILM_COMP || "Film";
const entry = path.resolve(process.env.FILM_ENTRY || "src/index.ts");
const inputProps = process.env.FILM_PROPS ? JSON.parse(process.env.FILM_PROPS) : {};
const glBackend = process.platform === "linux" ? "swangle" : "angle";
const chromeOpts = { gl: glBackend, enableMultiProcessOnLinux: true, disableWebSecurity: true };

fs.mkdirSync(path.dirname(prefix), { recursive: true });
await ensureBrowser();
const serveUrl = await bundle({ entryPoint: entry, publicDir: path.resolve("public") });
const composition = await selectComposition({ serveUrl, id, inputProps, chromiumOptions: chromeOpts, timeoutInMilliseconds: 90000 });
const files = [];
for (const f of frames.split(",").map(Number)) {
  const output = `${prefix}${String(f).padStart(5, "0")}.jpg`;
  await renderStill({
    serveUrl,
    composition,
    frame: Math.min(f, composition.durationInFrames - 1),
    output,
    imageFormat: "jpeg",
    jpegQuality: 92,
    scale: Number(scale),
    inputProps,
    chromiumOptions: chromeOpts,
    timeoutInMilliseconds: 90000,
  });
  files.push(output);
}
if (files.length > 1) {
  const portrait = composition.height > composition.width;
  const cols = Math.min(portrait ? 4 : 4, files.length), rows = Math.ceil(files.length / cols);
  const list = `${prefix}_list.txt`;
  fs.writeFileSync(list, files.map((f) => `file '${path.resolve(f).split(path.sep).join("/")}'`).join("\n"));
  execFileSync("ffmpeg", ["-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", list, "-vf", `scale=${portrait ? 360 : 480}:-1,tile=${cols}x${rows}:padding=6:color=black`, "-frames:v", "1", `${prefix}sheet.jpg`]);
  fs.rmSync(list, { force: true });
  console.log("sheet ->", `${prefix}sheet.jpg`);
}
