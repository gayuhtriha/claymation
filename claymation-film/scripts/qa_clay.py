# QA per frame khusus film claymation / stop-motion:
# - frame hitam / putih tak terduga
# - frame beku nyata (>= 15 frame identik = 0.5 s; 2-3 frame identik pada on-twos/on-threes dianggap normal)
# - "pop" (lompatan 1 frame besar di tengah shot di luar cut/xfade/flash)
# - loudness audio (EBU R128 / true peak) dan lembar kontak per shot.
# Pakai: python -I scripts/qa_clay.py out/final.mp4 out/qa [out/shots.json]
import json, os, subprocess, sys
import numpy as np

video, outdir = sys.argv[1], sys.argv[2]
cfg = json.load(open(sys.argv[3], encoding="utf-8")) if len(sys.argv) > 3 else {}
os.makedirs(outdir, exist_ok=True)
probe = subprocess.run(
    ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0", video],
    capture_output=True, text=True, check=True,
).stdout.strip().split(",")
vw, vh = int(probe[0]), int(probe[1])
W, H = (160, 90) if vw >= vh else (90, 160)
raw = subprocess.run(
    ["ffmpeg", "-v", "error", "-i", video, "-vf", f"scale={W}:{H}", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
    capture_output=True, check=True,
).stdout
fr = np.frombuffer(raw, np.uint8).reshape(-1, H, W).astype(np.float32) / 255.0
n = len(fr)
mean = fr.mean((1, 2))
diff = np.r_[0, np.abs(np.diff(fr, axis=0)).mean((1, 2))]

cuts = set(cfg.get("cuts", [])) | {f for f in range(n) if diff[f] > 0.24}
xf = {int(k): v for k, v in cfg.get("xfade", {}).items()}
flash = set()
for a in cfg.get("flash", []):
    flash |= set(range(a, a + 5))
near_cut = lambda f: any(abs(f - c) <= 3 for c in cuts) or any(c - x // 2 - 2 <= f <= c + x // 2 + 2 for c, x in xf.items())

issues = []
for f in range(n):
    if mean[f] < 0.035:
        issues.append((f, "hitam", round(float(mean[f]), 3)))
    if mean[f] > 0.955 and f not in flash:
        issues.append((f, "putih", round(float(mean[f]), 3)))
    if f > 0 and 0.12 < diff[f] <= 0.24 and not near_cut(f) and f not in flash:
        issues.append((f, "pop", round(float(diff[f]), 3)))

freeze_limit = int(cfg.get("freeze_frames", 15))
run = 0
for f in range(1, n):
    run = run + 1 if diff[f] < 0.0006 else 0
    if run == freeze_limit:
        issues.append((f - freeze_limit + 1, f"beku>={freeze_limit}", None))

lo = subprocess.run(
    ["ffmpeg", "-hide_banner", "-i", video, "-af", "ebur128=peak=true", "-f", "null", "-"],
    capture_output=True, text=True,
).stderr
summ = lo[lo.rfind("Summary:"):] if "Summary:" in lo else "tanpa audio"
json.dump({"frames": n, "issues": issues, "loudness": summ}, open(os.path.join(outdir, "qa.json"), "w", encoding="utf-8"), indent=1)

starts = sorted(set(cfg.get("shots", [])) or {0} | {c for c in cuts if diff[c] > 0.24}) + [n]
starts = [s for i, s in enumerate(starts) if i == 0 or s - starts[i - 1] > 15]
for i in range(len(starts) - 1):
    a, b = starts[i], starts[i + 1]
    picks = [min(n - 1, int(a + (b - a) * k / 6 + 2)) for k in range(6)]
    sel = "+".join(rf"eq(n\,{p})" for p in picks)
    tile = "3x2" if vw >= vh else "6x1"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", video, "-vf", f"select='{sel}',scale={480 if vw >= vh else 270}:-1,tile={tile}:padding=4",
         "-frames:v", "1", os.path.join(outdir, f"shot{i + 1:03d}.jpg")],
        check=True,
    )
print(f"{n} frame, {len(issues)} masalah")
for x in issues[:40]:
    print(x)
print(summ[:600])
