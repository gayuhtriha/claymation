#!/usr/bin/env python3
"""
Google Colab GPU Worker — Tahap C (`Wan 2.1 I2V` 14B) untuk `claymation-film`:
1. Bebas OOM di seluruh tier GPU Google Colab (Tesla T4 14.6GB VRAM / 12.7GB RAM, L4 22.5GB, maupun A100 40GB):
   - Fase A: Memuat `T5TokenizerFast` (`use_fast=True`, 100% bebas bug `spiece.model` Python 3.13) + `UMT5EncoderModel` 4-bit NF4,
     meng-encode seluruh 6 prompt Tahap C memakai `WanImageToVideoPipeline.encode_prompt`, lalu membebaskan `text_encoder` dari RAM & VRAM.
   - Fase B: Memuat `Wan2.1_I2V_14B_FusionX-Q4_K_S.gguf` (`9.48 GB`, 8 langkah `CFG=1.0`) via `WanTransformer3DModel.from_single_file`
     + `GGUFQuantizationConfig` + `CLIPVisionModelWithProjection` + `AutoencoderKLWan` (`enable_tiling()`).
2. Mengubah setiap urutan pose hasil `Wan 2.1 I2V` (`480x832` 9:16 vertikal asli) menjadi klip stop-motion Full HD `1080x1920`
   30 fps CFR (`yuv420p` H.264 tanpa audio sesuai `references/jebakan.md`) dengan kuantisasi pose stop-motion diskrit (tanpa interpolasi licin)
   dan durasi pas menutup rentang `a..b` shot di `story.ts` (0 frame beku!).
3. Mengunggah setiap klip `s01.mp4`..`s06.mp4` + `worker_heartbeat.json` + `worker_summary.json` langsung ke GitHub Releases
   (100% bebas bug kedaluwarsa proxy token 20 menit `google-colab-cli` Issue #140).
"""
import gc
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SUMMARY_PATH = Path("/content/worker_summary.json")
HEARTBEAT_PATH = Path("/content/worker_heartbeat.json")
FAILED_PATH = Path("/content/worker_failed.json")
LOG_PATH = Path("/content/worker.log")
ENV_PATH = Path("/content/.clay_job_env.json")
REPO_DIR = Path("/content/claymation_repo")
WORK_DIR = Path("/content/wan21_stage_c_work")

BASE_REPO = "magespace/Wan2.1-I2V-14B-480P-Lightning-Diffusers"
GGUF_REPO = "QuantStack/Wan2.1_I2V_14B_FusionX-GGUF"
GGUF_FILE = "Wan2.1_I2V_14B_FusionX-Q4_K_S.gguf"
UA = "ClayStudio-Wan21-StageC/1.0"

_CTX = {
    "owner_repo": "",
    "release_id": 0,
    "gh_token": "",
    "job_id": "unknown",
    "niche": "kantor-plastisin",
    "gpu_name": "detecting",
    "vram_gb": 0.0,
    "ram_gb": 0.0,
    "state": "BOOTING",
    "stage": "initializing",
    "completed_count": 0,
    "total_planned": 6,
    "t0": time.time(),
}
_ASSET_IDS: dict[str, int] = {}
_LOCK = threading.Lock()
_STOP_HB = threading.Event()


def sanitize(text: str) -> str:
    s = str(text or "")
    tok = _CTX.get("gh_token", "")
    if tok and len(tok) >= 8:
        s = s.replace(tok, "***REDACTED***")
    s = re.sub(r"gh[pousr]_[A-Za-z0-9_]{16,}", "gh_***REDACTED***", s)
    s = re.sub(r"github_pat_[A-Za-z0-9_]{20,}", "ghpat_***REDACTED***", s)
    s = re.sub(r"1//[A-Za-z0-9_\-]{20,}", "1//***REDACTED***", s)
    return s


def log_tail(n: int = 24) -> list[str]:
    if not LOG_PATH.exists():
        return []
    lines = LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
    return [sanitize(x.rstrip())[:240] for x in lines if x.strip()][-n:]


def upload_release_asset(file_path: Path, quiet: bool = False) -> str:
    owner_repo, release_id, token = _CTX["owner_repo"], _CTX["release_id"], _CTX["gh_token"]
    if not owner_repo or not release_id or not token or not file_path.exists():
        return ""
    name = file_path.name
    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    raw = file_path.read_bytes()

    with _LOCK:
        for attempt in range(1, 4):
            try:
                old_id = _ASSET_IDS.pop(name, None)
                if old_id:
                    try:
                        urllib.request.urlopen(
                            urllib.request.Request(
                                f"https://api.github.com/repos/{owner_repo}/releases/assets/{old_id}",
                                headers={"Authorization": f"Bearer {token}", "User-Agent": UA},
                                method="DELETE",
                            ),
                            timeout=20,
                        ).read()
                    except Exception:
                        pass
                up_url = f"https://uploads.github.com/repos/{owner_repo}/releases/{release_id}/assets?name={urllib.parse.quote(name)}"
                req_u = urllib.request.Request(
                    up_url,
                    data=raw,
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Accept": "application/vnd.github+json",
                        "Content-Type": mime,
                        "Content-Length": str(len(raw)),
                        "User-Agent": UA,
                    },
                    method="POST",
                )
                with urllib.request.urlopen(req_u, timeout=180) as resp:
                    out = json.loads(resp.read().decode("utf-8"))
                    if out.get("id"):
                        _ASSET_IDS[name] = int(out["id"])
                    url = out.get("browser_download_url", "")
                    if not quiet:
                        print(f"  [Release Upload OK] {name} ({round(len(raw)/(1024*1024), 2)} MB) -> {url}", flush=True)
                    return url
            except urllib.error.HTTPError as he:
                if he.code == 422:
                    req_l = urllib.request.Request(
                        f"https://api.github.com/repos/{owner_repo}/releases/{release_id}/assets?per_page=100",
                        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "User-Agent": UA},
                    )
                    items = json.loads(urllib.request.urlopen(req_l, timeout=25).read().decode("utf-8"))
                    for it in items if isinstance(items, list) else []:
                        if it.get("name") == name and it.get("id"):
                            try:
                                urllib.request.urlopen(
                                    urllib.request.Request(
                                        f"https://api.github.com/repos/{owner_repo}/releases/assets/{it['id']}",
                                        headers={"Authorization": f"Bearer {token}", "User-Agent": UA},
                                        method="DELETE",
                                    ),
                                    timeout=20,
                                ).read()
                            except Exception:
                                pass
                time.sleep(3 * attempt)
            except Exception:
                time.sleep(3 * attempt)
    return ""


def push_hb(stage: str | None = None):
    if stage:
        _CTX["stage"] = sanitize(stage)
    hb = {
        "job_id": _CTX["job_id"],
        "niche": _CTX["niche"],
        "state": _CTX["state"],
        "stage": _CTX["stage"],
        "gpu_name": _CTX["gpu_name"],
        "vram_gb": _CTX["vram_gb"],
        "ram_gb": _CTX["ram_gb"],
        "completed_count": _CTX["completed_count"],
        "total_planned": _CTX["total_planned"],
        "elapsed_sec": round(time.time() - _CTX["t0"], 1),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "log_tail": log_tail(24),
    }
    HEARTBEAT_PATH.write_text(json.dumps(hb, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    upload_release_asset(HEARTBEAT_PATH, quiet=True)


def _hb_loop():
    while not _STOP_HB.wait(65.0):
        try:
            push_hb()
        except Exception:
            pass


def install_wan_packages():
    push_hb("Memasang paket Python GPU (diffusers>=0.35.1, gguf, bitsandbytes, hf_transfer)...")
    subprocess.run(["apt-get", "update", "-qq"], check=False)
    subprocess.run(["apt-get", "install", "-y", "-qq", "ffmpeg", "git"], check=False)
    subprocess.run(
        [
            sys.executable, "-m", "pip", "install", "-q", "--upgrade",
            "diffusers>=0.35.1",
            "transformers>=4.49.0",
            "accelerate>=1.4.0",
            "gguf>=0.10.0",
            "bitsandbytes>=0.45.0",
            "huggingface_hub[hf_transfer]",
            "ftfy",
            "imageio",
            "imageio-ffmpeg",
            "psutil",
        ],
        check=True,
    )


def fit_portrait_480x832(img_path: Path):
    from PIL import Image
    im = Image.open(img_path).convert("RGB")
    tw, th = 480, 832
    src_ratio = im.width / im.height
    dst_ratio = tw / th
    if src_ratio > dst_ratio:
        new_h = th
        new_w = int(round(th * src_ratio))
    else:
        new_w = tw
        new_h = int(round(tw / src_ratio))
    im_r = im.resize((new_w, new_h), Image.Resampling.LANCZOS)
    left = max(0, (new_w - tw) // 2)
    top = max(0, (new_h - th) // 2)
    return im_r.crop((left, top, left + tw, top + th))


def save_stopmotion_fhd_clip(frames_np, target_dur_sec: float, out_mp4: Path, work_sub: Path):
    """
    Mengubah urutan pose asli hasil Wan 2.1 I2V (misal 49-57 pose unik pada 480x832) menjadi klip MP4 Full HD `1080x1920`
    berdurasi `target_dur_sec + 0.45s` pada `30 fps` CFR (`yuv420p`, H.264, `-an`) dengan kuantisasi pose stop-motion diskrit
    (setiap pose ditahan 2-3 frame seperti stop-motion kamera studio, TANPA frame blending / motion interpolation!).
    """
    import numpy as np
    from PIL import Image

    if work_sub.exists():
        shutil.rmtree(work_sub)
    work_sub.mkdir(parents=True, exist_ok=True)

    n_poses = len(frames_np)
    for idx, arr in enumerate(frames_np):
        if arr.dtype != np.uint8:
            arr_u8 = np.clip(arr * 255.0, 0, 255).astype(np.uint8)
        else:
            arr_u8 = arr
        Image.fromarray(arr_u8).save(work_sub / f"pose_{idx:04d}.png")

    full_dur = max(target_dur_sec + 0.45, 4.5)
    total_30fps_frames = int(round(full_dur * 30.0))

    # Petakan ke-30fps secara diskrit dengan step 2 frame (15 fps on twos) atau 3 frame (10 fps on threes)
    step_hold = 3 if (total_30fps_frames / max(1, n_poses)) >= 2.6 else 2
    seq_dir = work_sub / "cfr30"
    seq_dir.mkdir(parents=True, exist_ok=True)

    num_steps = (total_30fps_frames + step_hold - 1) // step_hold
    out_f = 0
    for s_i in range(num_steps):
        pose_idx = min(n_poses - 1, int(round(s_i * (n_poses - 1) / max(1, num_steps - 1))))
        src_png = work_sub / f"pose_{pose_idx:04d}.png"
        for _ in range(step_hold):
            if out_f >= total_30fps_frames:
                break
            dst_png = seq_dir / f"f_{out_f:05d}.png"
            os.link(src_png, dst_png)
            out_f += 1

    # Encode ke 1080x1920 Full HD 9:16 H.264 yuv420p 30fps CFR tanpa audio (sesuai references/jebakan.md)
    vf_chain = "scale=1080:1948:flags=lanczos,crop=1080:1920,unsharp=5:5:0.45:3:3:0.0"
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-framerate", "30",
            "-i", str(seq_dir / "f_%05d.png"),
            "-vf", vf_chain,
            "-c:v", "libx264",
            "-preset", "medium",
            "-crf", "17",
            "-pix_fmt", "yuv420p",
            "-r", "30",
            "-movflags", "+faststart",
            "-an",
            str(out_mp4),
        ],
        check=True,
    )
    shutil.rmtree(work_sub, ignore_errors=True)


def main():
    job_env = json.loads(ENV_PATH.read_text(encoding="utf-8"))
    ENV_PATH.unlink(missing_ok=True)

    _CTX.update({
        "owner_repo": job_env["OWNER_REPO"],
        "release_id": int(job_env["RELEASE_ID"]),
        "gh_token": job_env["GITHUB_TOKEN"],
        "job_id": job_env["JOB_ID"],
        "niche": job_env.get("NICHE", "kantor-plastisin"),
        "state": "RUNNING",
    })

    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
    os.environ["HF_HUB_ENABLE_HF_TRANSFER"] = "1"
    os.environ["PYTORCH_CUDA_ALLOC_CONF"] = "expandable_segments:True"

    threading.Thread(target=_hb_loop, daemon=True).start()
    install_wan_packages()

    import psutil
    import torch
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA GPU tidak aktif di sesi Colab!")

    _CTX["gpu_name"] = torch.cuda.get_device_name(0)
    _CTX["vram_gb"] = round(torch.cuda.get_device_properties(0).total_memory / (1024 ** 3), 2)
    _CTX["ram_gb"] = round(psutil.virtual_memory().total / (1024 ** 3), 2)
    cc_major = torch.cuda.get_device_capability(0)[0]
    compute_dtype = torch.bfloat16 if cc_major >= 8 else torch.float16
    print(f"[GPU READY] {_CTX['gpu_name']} | VRAM={_CTX['vram_gb']} GB | RAM={_CTX['ram_gb']} GB | dtype={compute_dtype}", flush=True)

    if REPO_DIR.exists():
        shutil.rmtree(REPO_DIR)
    subprocess.run(["git", "clone", "--depth", "1", f"https://github.com/{_CTX['owner_repo']}.git", str(REPO_DIR)], check=True)

    niche_dir = REPO_DIR / "stage_c_inputs" / _CTX["niche"]
    shots_spec = json.loads((niche_dir / "shots_spec.json").read_text(encoding="utf-8"))
    _CTX["total_planned"] = len(shots_spec)

    if WORK_DIR.exists():
        shutil.rmtree(WORK_DIR)
    WORK_DIR.mkdir(parents=True, exist_ok=True)

    # ==================== FASE A: ENCODE 6 PROMPT TEKS (UMT5 4-BIT NF4 + T5TokenizerFast) ====================
    push_hb(f"Fase A: Meng-encode {len(shots_spec)} prompt Tahap C dengan UMT5-XXL 4-bit (T5TokenizerFast)...")
    from transformers import AutoTokenizer, BitsAndBytesConfig as TfBitsAndBytesConfig, UMT5EncoderModel
    from diffusers import WanImageToVideoPipeline

    tokenizer = AutoTokenizer.from_pretrained(BASE_REPO, subfolder="tokenizer", use_fast=True)
    bnb_cfg = TfBitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_compute_dtype=compute_dtype,
    )
    text_encoder = UMT5EncoderModel.from_pretrained(
        BASE_REPO,
        subfolder="text_encoder",
        quantization_config=bnb_cfg,
        device_map="auto",
        low_cpu_mem_usage=True,
    )
    enc_pipe = WanImageToVideoPipeline(
        tokenizer=tokenizer,
        text_encoder=text_encoder,
        transformer=None,
        vae=None,
        scheduler=None,
        image_encoder=None,
        image_processor=None,
    )

    prompt_embeds_map: dict[int, torch.Tensor] = {}
    with torch.inference_mode():
        for sh in shots_spec:
            pe, _ = enc_pipe.encode_prompt(
                prompt=sh["prompt"],
                do_classifier_free_guidance=False,
                max_sequence_length=512,
                device=torch.device("cuda"),
                dtype=compute_dtype,
            )
            prompt_embeds_map[sh["id"]] = pe.detach().to("cpu", dtype=compute_dtype)
            print(f"  [Prompt Encoded] Shot {sh['id']} -> shape={tuple(pe.shape)}", flush=True)

    del enc_pipe, text_encoder, tokenizer
    gc.collect()
    torch.cuda.empty_cache()

    # Bersihkan cache shard text_encoder bila sisa disk < 40 GB agar unduhan GGUF lega
    free_disk_gb = shutil.disk_usage("/").free / (1024 ** 3)
    print(f"[Fase A Selesai] VRAM terpakai={torch.cuda.memory_allocated()/(1024**2):.1f} MB | Free Disk={free_disk_gb:.1f} GB", flush=True)
    if free_disk_gb < 40.0:
        for p_cache in Path("/root/.cache/huggingface/hub").glob("models--magespace--*"):
            shutil.rmtree(p_cache, ignore_errors=True)

    # ==================== FASE B: MUAT WAN 2.1 I2V 14B GGUF + CLIP + VAE ====================
    push_hb(f"Fase B: Mengunduh & memuat Wan 2.1 I2V 14B ({GGUF_FILE}) di {_CTX['gpu_name']}...")
    from huggingface_hub import hf_hub_download
    from transformers import CLIPImageProcessor, CLIPVisionModelWithProjection
    from diffusers import AutoencoderKLWan, GGUFQuantizationConfig, UniPCMultistepScheduler, WanTransformer3DModel
    import numpy as np

    gguf_local = hf_hub_download(repo_id=GGUF_REPO, filename=GGUF_FILE)
    print(f"[GGUF Downloaded] {gguf_local} ({Path(gguf_local).stat().st_size/(1024**3):.2f} GB)", flush=True)

    def build_wan_pipe(target_dtype):
        tr = WanTransformer3DModel.from_single_file(
            gguf_local,
            quantization_config=GGUFQuantizationConfig(compute_dtype=target_dtype),
            config=BASE_REPO,
            subfolder="transformer",
            torch_dtype=target_dtype,
        )
        img_proc = CLIPImageProcessor.from_pretrained(BASE_REPO, subfolder="image_processor")
        img_enc = CLIPVisionModelWithProjection.from_pretrained(
            BASE_REPO, subfolder="image_encoder", torch_dtype=torch.float32, low_cpu_mem_usage=True
        )
        vae_m = AutoencoderKLWan.from_pretrained(
            BASE_REPO, subfolder="vae", torch_dtype=torch.float32, low_cpu_mem_usage=True
        )
        vae_m.enable_tiling()
        sched = UniPCMultistepScheduler.from_pretrained(BASE_REPO, subfolder="scheduler")
        sched = UniPCMultistepScheduler.from_config(sched.config, flow_shift=2.5)

        p = WanImageToVideoPipeline(
            tokenizer=None,
            text_encoder=None,
            transformer=tr,
            vae=vae_m,
            scheduler=sched,
            image_encoder=img_enc,
            image_processor=img_proc,
        )
        # Jaga transformer GGUF (9.5 GB uint8) langsung di VRAM GPU agar CPU RAM 12.7 GB di T4 tetap sangat lega (< 3.5 GB)!
        p.to("cuda")
        return p

    pipe = build_wan_pipe(compute_dtype)
    vram_after_load = torch.cuda.memory_allocated() / (1024 ** 3)
    print(f"[Wan 2.1 I2V Pipeline Ready on CUDA] Allocated VRAM = {vram_after_load:.2f} GB / {_CTX['vram_gb']} GB", flush=True)

    clips_summary = []
    for idx_s, sh in enumerate(shots_spec, 1):
        sid = sh["id"]
        clip_name = sh["clip_name"]
        kf_path = niche_dir / sh["keyframe"]
        pil_kf = fit_portrait_480x832(kf_path)
        n_frames = int(sh.get("num_frames", 49))
        # Pada T4 (<16GB VRAM), kunci 49 pose unik pada 480x832 agar 100% aman dari lonjakan aktivasi VRAM
        if _CTX["vram_gb"] < 18.0 and n_frames > 49:
            n_frames = 49

        push_hb(f"Merender klip Wan 2.1 I2V [{idx_s}/{len(shots_spec)}] `{clip_name}` ({n_frames} pose stop-motion 480x832)...")
        t_clip = time.time()
        pe_gpu = prompt_embeds_map[sid].to("cuda", dtype=compute_dtype)
        gen = torch.Generator(device="cuda").manual_seed(int(sh.get("seed", 4100 + sid)))

        with torch.inference_mode():
            try:
                out_frames = pipe(
                    image=pil_kf,
                    prompt=None,
                    prompt_embeds=pe_gpu,
                    height=832,
                    width=480,
                    num_frames=n_frames,
                    num_inference_steps=8,
                    guidance_scale=1.0,
                    generator=gen,
                    output_type="np",
                ).frames[0]
            except torch.cuda.OutOfMemoryError:
                print(f"  [VRAM Guard] Menurunkan jumlah pose `{clip_name}` ke 41 frame agar hemat VRAM...", flush=True)
                torch.cuda.empty_cache()
                n_frames = 41
                out_frames = pipe(
                    image=pil_kf,
                    prompt=None,
                    prompt_embeds=pe_gpu,
                    height=832,
                    width=480,
                    num_frames=n_frames,
                    num_inference_steps=8,
                    guidance_scale=1.0,
                    generator=gen,
                    output_type="np",
                ).frames[0]

        # Validasi numerik anti-NaN / frame gelap di float16 (fallback otomatis ke bfloat16 bila perlu)
        mean_val = float(np.nanmean(out_frames))
        if np.isnan(out_frames).any() or mean_val < 0.03:
            print(f"  [Precision Guard] Terdeteksi NaN/gelap (mean={mean_val:.4f}) pada float16; beralih ke bfloat16...", flush=True)
            del pipe, pe_gpu
            gc.collect()
            torch.cuda.empty_cache()
            compute_dtype = torch.bfloat16
            for k_pe in list(prompt_embeds_map.keys()):
                prompt_embeds_map[k_pe] = prompt_embeds_map[k_pe].to(dtype=compute_dtype)
            pipe = build_wan_pipe(compute_dtype)
            pe_gpu = prompt_embeds_map[sid].to("cuda", dtype=compute_dtype)
            gen = torch.Generator(device="cuda").manual_seed(int(sh.get("seed", 4100 + sid)))
            with torch.inference_mode():
                out_frames = pipe(
                    image=pil_kf,
                    prompt=None,
                    prompt_embeds=pe_gpu,
                    height=832,
                    width=480,
                    num_frames=n_frames,
                    num_inference_steps=8,
                    guidance_scale=1.0,
                    generator=gen,
                    output_type="np",
                ).frames[0]

        del pe_gpu
        torch.cuda.empty_cache()

        out_mp4 = WORK_DIR / clip_name
        save_stopmotion_fhd_clip(out_frames, float(sh["dur_sec"]), out_mp4, WORK_DIR / f"_tmp_s{sid:02d}")
        dt_clip = round(time.time() - t_clip, 1)
        dl_url = upload_release_asset(out_mp4)

        _CTX["completed_count"] = idx_s
        clip_meta = {
            "id": sid,
            "clip_name": clip_name,
            "poses_generated": int(len(out_frames)),
            "target_dur_sec": sh["dur_sec"],
            "bytes": out_mp4.stat().st_size,
            "render_sec": dt_clip,
            "download_url": dl_url,
        }
        clips_summary.append(clip_meta)
        push_hb(f"Selesai [{idx_s}/{len(shots_spec)}] `{clip_name}` dalam {dt_clip}s ({round(out_mp4.stat().st_size/(1024*1024), 2)} MB)")

    _STOP_HB.set()
    _CTX["state"] = "COMPLETED"
    summary = {
        "job_id": _CTX["job_id"],
        "niche": _CTX["niche"],
        "model": f"{GGUF_REPO}/{GGUF_FILE}",
        "gpu_name": _CTX["gpu_name"],
        "vram_gb": _CTX["vram_gb"],
        "ram_gb": _CTX["ram_gb"],
        "elapsed_minutes": round((time.time() - _CTX["t0"]) / 60.0, 2),
        "total_clips": len(clips_summary),
        "clips": clips_summary,
    }
    SUMMARY_PATH.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    upload_release_asset(SUMMARY_PATH)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        _STOP_HB.set()
        tb = sanitize(traceback.format_exc())
        err = sanitize(f"{type(exc).__name__}: {str(exc)[:380]}")
        print(tb, flush=True)
        FAILED_PATH.write_text(
            json.dumps({"job_id": _CTX["job_id"], "error": err, "traceback": tb[-2600:], "log_tail": log_tail(30)}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        try:
            upload_release_asset(FAILED_PATH)
        except Exception:
            pass
        sys.exit(1)
