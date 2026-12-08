// Render film panjang per potongan (bisa dilanjutkan kalau terputus), gabungkan, lalu mux dengan audio.
// Pakai (dari folder proyek):
//   node scripts/render.js out/final.mp4 [skala] [frame per potongan]
//   skala: 0.5 = preview cepat, 1 = 1080p, 4/3 = 2K final (dipakai 1.3333333333333333 supaya tinggi tepat
//   1440 / 2560 px; Remotion menolak 1439.96). Default 1. Potongan default 1800 frame (1 menit).
//   Potongan yang sudah jadi di <folder keluaran>/_chunks/ dilewati: render yang mati di tengah tinggal diulang.
//   Audio: audio/out/mix.wav kalau ada (Remotion menulis track audio kosong -> -map 0:v:0 -map 1:a:0).
//   env FILM_COMP = id komposisi (default "Film"), TEMP_DIR = folder temp di drive besar.
import { bundle } from "@remotion/bundler";
import { renderMedia, selectComposition } from "@remotion/renderer";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const [out = "out/final.mp4", scaleArg = "1", chunkArg = "1800"] = process.argv.slice(2);
const scale = scaleArg === "4/3" || scaleArg.startsWith("1.33") ? 4 / 3 : Number(scaleArg);
const chunk = Number(chunkArg);
const id = process.env.FILM_COMP || "Film";
const tmp = process.env.TEMP_DIR || (fs.existsSync("D:/") ? "D:/remotion-tmp" : null);
if (tmp) { fs.mkdirSync(tmp, { recursive: true }); process.env.TEMP = process.env.TMP = tmp; }

const serveUrl = await bundle({ entryPoint: path.resolve("src/index.ts"), publicDir: path.resolve("public") });
const composition = await selectComposition({ serveUrl, id, chromiumOptions: { gl: "angle" } });
const total = Math.min(composition.durationInFrames, Number(process.env.FILM_MAXFRAMES || Infinity)); // FILM_MAXFRAMES: uji cepat
console.log(`${id}: ${composition.width}x${composition.height}, ${total} frame, skala ${scale.toFixed(4)}, potongan ${chunk}`);

const dir = path.join(path.dirname(out), "_chunks");
fs.mkdirSync(dir, { recursive: true });
const parts = [];
for (let a = 0, k = 0; a < total; a += chunk, k++) {
  const b = Math.min(total, a + chunk) - 1;
  const p = path.join(dir, `part${String(k).padStart(3, "0")}_x${Math.round(scale * 1000)}.mp4`);
  parts.push(p);
  if (fs.existsSync(p) && fs.statSync(p).size > 1000) { console.log("lewati", p); continue; }
  const t0 = Date.now();
  await renderMedia({ serveUrl, composition, codec: "h264", crf: 16, scale, frameRange: [a, b], outputLocation: p + ".part.mp4", muted: true,
    concurrency: 2, chromiumOptions: { gl: "angle" }, timeoutInMilliseconds: 240000,
    onProgress: ({ progress }) => { if (Math.round(progress * 100) % 10 === 0) process.stdout.write(`\r  potongan ${k}: ${Math.round(progress * 100)}%   `); } });
  fs.renameSync(p + ".part.mp4", p);
  console.log(`\n  potongan ${k} (${a}-${b}) selesai dalam ${((Date.now() - t0) / 60000).toFixed(1)} menit`);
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
  console.log("selesai (tanpa audio: audio/out/mix.wav belum ada) ->", out);
}
