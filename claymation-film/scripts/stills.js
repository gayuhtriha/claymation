// Still frame + lembar kontak untuk cek tampilan.
// Pakai (dari folder proyek): node scripts/stills.js out/r1/v_ 40,240,560 0.5
//   argumen: <prefix keluaran> <daftar frame dipisah koma> [skala, default 0.5]
//   env FILM_COMP = id komposisi (default "Film"), FILM_ENTRY = entry lain (sandbox), FILM_PROPS = JSON inputProps,
//   TEMP_DIR = folder temp di drive besar (default D:/remotion-tmp kalau ada, kalau tidak temp sistem).
import { bundle } from "@remotion/bundler";
import { renderStill, selectComposition } from "@remotion/renderer";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const tmp = process.env.TEMP_DIR || (fs.existsSync("D:/") ? "D:/remotion-tmp" : null);
if (tmp) { fs.mkdirSync(tmp, { recursive: true }); process.env.TEMP = process.env.TMP = tmp; }
const [prefix, frames, scale = "0.5"] = process.argv.slice(2);
if (!prefix || !frames) { console.error("pakai: node scripts/stills.js <prefix> <f1,f2,...> [skala]"); process.exit(1); }
const id = process.env.FILM_COMP || "Film";
const entry = path.resolve(process.env.FILM_ENTRY || "src/index.ts");
const inputProps = process.env.FILM_PROPS ? JSON.parse(process.env.FILM_PROPS) : {};
fs.mkdirSync(path.dirname(prefix), { recursive: true });
const serveUrl = await bundle({ entryPoint: entry, publicDir: path.resolve("public") });
const composition = await selectComposition({ serveUrl, id, inputProps, chromiumOptions: { gl: "angle" } });
const files = [];
for (const f of frames.split(",").map(Number)) {
  const output = `${prefix}${String(f).padStart(5, "0")}.jpg`;
  const t0 = Date.now();
  await renderStill({ serveUrl, composition, frame: Math.min(f, composition.durationInFrames - 1), output, imageFormat: "jpeg", jpegQuality: 90,
    scale: Number(scale), inputProps, chromiumOptions: { gl: "angle" }, timeoutInMilliseconds: 240000,
    onBrowserLog: (l) => { if (l.type === "error" && !l.text.includes("404")) console.log("[browser]", l.text.slice(0, 300)); } });
  files.push(output);
  console.log("still", f, "->", output, ((Date.now() - t0) / 1000).toFixed(1) + "s");
}
if (files.length > 1) {
  const portrait = composition.height > composition.width;
  const cols = Math.min(portrait ? 6 : 4, files.length), rows = Math.ceil(files.length / cols);
  const list = `${prefix}_list.txt`;
  fs.writeFileSync(list, files.map((f) => `file '${path.resolve(f).split(path.sep).join("/")}'`).join("\n"));
  execFileSync("ffmpeg", ["-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", list, "-vf", `scale=${portrait ? 270 : 480}:-1,tile=${cols}x${rows}:padding=4:color=black`, "-frames:v", "1", `${prefix}sheet.jpg`]);
  fs.rmSync(list, { force: true });
  console.log("sheet ->", `${prefix}sheet.jpg`);
}
