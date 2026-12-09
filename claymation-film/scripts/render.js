// Render film panjang per potongan (bisa dilanjutkan kalau terputus), gabungkan, lalu mux dengan audio.
// Skala: 0.5 = preview cepat, 1 = 1080p, 4/3 = 2K final (1440x2560 / 2560x1440).
import { bundle } from "@remotion/bundler";
import { ensureBrowser, renderMedia, selectComposition } from "@remotion/renderer";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const [out = "out/final.mp4", scaleArg = "4/3", chunkArg = "1800"] = process.argv.slice(2);
const scale = scaleArg === "4/3" || scaleArg.startsWith("1.33") ? 4 / 3 : Number(scaleArg);
const chunk = Number(chunkArg);
const id = process.env.FILM_COMP || "Film";
const isLinux = process.platform === "linux";
const glBackend = isLinux ? "swangle" : "angle";
const chromeOpts = { gl: glBackend, enableMultiProcessOnLinux: true, disableWebSecurity: true };
const conc = Math.max(1, Math.min(6, Number(process.env.FILM_CONCURRENCY) || Math.max(2, Math.floor(os.cpus().length / 2))));

const tmp = process.env.TEMP_DIR || (fs.existsSync("D:/") ? "D:/remotion-tmp" : path.join(os.tmpdir(), "remotion-tmp"));
fs.mkdirSync(tmp, { recursive: true });
process.env.TEMP = process.env.TMP = tmp;

await ensureBrowser();
const serveUrl = await bundle({ entryPoint: path.resolve("src/index.ts"), publicDir: path.resolve("public") });
const composition = await selectComposition({ serveUrl, id, chromiumOptions: chromeOpts, timeoutInMilliseconds: 90000 });
const total = Math.min(composition.durationInFrames, Number(process.env.FILM_MAXFRAMES || Infinity));
console.log(`${id}: ${composition.width}x${composition.height}, ${total} frame, skala ${scale.toFixed(4)}, gl=${glBackend}, concurrency=${conc}`);

const dir = path.join(path.dirname(out), "_chunks");
fs.mkdirSync(dir, { recursive: true });
const parts = [];
for (let a = 0, k = 0; a < total; a += chunk, k++) {
  const b = Math.min(total, a + chunk) - 1;
  const p = path.join(dir, `part${String(k).padStart(3, "0")}_x${Math.round(scale * 1000)}.mp4`);
  parts.push(p);
  if (fs.existsSync(p) && fs.statSync(p).size > 1000) { console.log("lewati", p); continue; }
  const t0 = Date.now();
  await renderMedia({
    serveUrl,
    composition,
    codec: "h264",
    crf: 17,
    scale,
    frameRange: [a, b],
    outputLocation: p + ".part.mp4",
    muted: true,
    concurrency: conc,
    chromiumOptions: chromeOpts,
    timeoutInMilliseconds: 240000,
  });
  fs.renameSync(p + ".part.mp4", p);
  console.log(`  potongan ${k} (${a}-${b}) selesai dalam ${((Date.now() - t0) / 1000).toFixed(1)} dtk`);
}
const list = path.join(dir, "list.txt");
fs.writeFileSync(list, parts.map((p) => `file '${path.resolve(p).split(path.sep).join("/")}'`).join("\n"));
const video = out.replace(/\.mp4$/, "_video.mp4");
execFileSync("ffmpeg", ["-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", list, "-c", "copy", video], { stdio: "inherit" });
const mix = path.join("audio", "out", "mix.wav");
if (fs.existsSync(mix)) {
  execFileSync("ffmpeg", ["-y", "-v", "error", "-i", video, "-i", mix, "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "320k", "-shortest", out], { stdio: "inherit" });
  console.log("selesai ->", out);
} else {
  fs.renameSync(video, out);
  console.log("selesai (tanpa audio) ->", out);
}
