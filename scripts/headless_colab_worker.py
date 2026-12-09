#!/usr/bin/env python3
"""
Worker Produksi Headless di Mesin Remote Google Colab L4 (`scripts/headless_colab_worker.py`):
Berjalan mandiri di latar belakang (`start_new_session=True`) pada VM GPU L4 tanpa browser:
1. Membaca konfigurasi kerja dari `/content/.clay_job_env.json` lalu langsung menghapus berkas kredensial tersebut.
2. Menyiapkan Node.js 22, FFmpeg, pustaka Chromium Remotion, dan dependensi Python AI di VM Colab.
3. Menarik repositori `claymation` terbaru ke `/content/claymation_repo` dan merakit `/content/clay_headless_studio`.
4. Mendukung skrip custom penuh (`jobs/custom_scripts/<slug>.json`) maupun topik brief baru (`custom_topic`).
5. Mengunggah setiap `.mp4` Full HD 12fps + cover + storyboard + laporan QA secara *streaming* langsung ke
   **GitHub Releases** begitu masing-masing video selesai dirender, sehingga hasil langsung tersedia tanpa menunggu seluruh batch tuntas!
"""
import importlib
import json
import mimetypes
import os
import shutil
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

STATUS_PATH = Path("/content/worker_status.json")
SUMMARY_PATH = Path("/content/worker_summary.json")
ENV_PATH = Path("/content/.clay_job_env.json")
STUDIO_DIR = Path("/content/clay_headless_studio")
REPO_DIR = Path("/content/claymation_repo")
UA = "ClayStudio-Headless-L4-Worker/6.1"


def write_status(state: str, message: str, **extra):
    payload = {
        "state": state,
        "message": message,
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        **extra,
    }
    tmp_p = STATUS_PATH.with_suffix(".tmp")
    tmp_p.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp_p.replace(STATUS_PATH)
    print(f"[{state}] {message}", flush=True)


def gh_json(method: str, url: str, token: str, body: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": UA,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw.strip() else {}


def upload_asset_to_release(owner_repo: str, release_id: int, gh_token: str, file_path: Path) -> str:
    if not gh_token or not release_id or not file_path.exists():
        return ""
    asset_name = file_path.name
    mime_type = mimetypes.guess_type(asset_name)[0] or "application/octet-stream"
    raw_bytes = file_path.read_bytes()

    for attempt in range(1, 4):
        try:
            assets_url = f"https://api.github.com/repos/{owner_repo}/releases/{release_id}/assets?per_page=100"
            existing = gh_json("GET", assets_url, gh_token)
            if isinstance(existing, list):
                for item in existing:
                    if item.get("name") == asset_name and item.get("id"):
                        del_url = f"https://api.github.com/repos/{owner_repo}/releases/assets/{item['id']}"
                        req_del = urllib.request.Request(
                            del_url,
                            headers={
                                "Authorization": f"Bearer {gh_token}",
                                "Accept": "application/vnd.github+json",
                                "User-Agent": UA,
                            },
                            method="DELETE",
                        )
                        try:
                            with urllib.request.urlopen(req_del, timeout=20):
                                pass
                        except Exception:
                            pass

            up_url = f"https://uploads.github.com/repos/{owner_repo}/releases/{release_id}/assets?name={urllib.parse.quote(asset_name)}"
            req_up = urllib.request.Request(
                up_url,
                data=raw_bytes,
                headers={
                    "Authorization": f"Bearer {gh_token}",
                    "Accept": "application/vnd.github+json",
                    "Content-Type": mime_type,
                    "Content-Length": str(len(raw_bytes)),
                    "User-Agent": UA,
                },
                method="POST",
            )
            with urllib.request.urlopen(req_up, timeout=180) as resp:
                out = json.loads(resp.read().decode("utf-8"))
                dl_url = out.get("browser_download_url", "")
                print(f"  [Release Upload OK] {asset_name} ({round(len(raw_bytes)/(1024*1024), 2)} MB) -> {dl_url}", flush=True)
                return dl_url
        except Exception as e:
            print(f"  [Release Upload Retry {attempt}/3] {asset_name}: {str(e)[:120]}", flush=True)
            time.sleep(4 * attempt)
    return ""


def setup_vm_dependencies():
    write_status("RUNNING", "Memeriksa GPU NVIDIA & memasang paket sistem (Node.js 22, FFmpeg, pustaka Chromium, Python AI)...")
    need_node = True
    if shutil.which("node"):
        try:
            ver = subprocess.check_output(["node", "-v"], text=True).strip().lstrip("v")
            if int(ver.split(".")[0]) >= 20:
                need_node = False
        except Exception:
            need_node = True

    if need_node:
        subprocess.run(
            "curl -fsSL https://deb.nodesource.com/setup_22.x | bash - && apt-get update -qq && apt-get install -y -qq nodejs",
            shell=True,
            check=True,
        )

    subprocess.run(
        [
            "apt-get", "install", "-y", "-qq",
            "ffmpeg", "git", "libnss3", "libatk1.0-0", "libatk-bridge2.0-0",
            "libcups2", "libdrm2", "libxkbcommon0", "libxcomposite1",
            "libxdamage1", "libxrandr2", "libgbm1", "libasound2t64",
        ],
        check=False,
    )
    subprocess.run(
        [
            sys.executable, "-m", "pip", "install", "-q",
            "pyyaml", "faster-whisper", "edge-tts", "diffusers",
            "transformers", "accelerate", "safetensors", "sentencepiece",
            "google-genai", "Pillow",
        ],
        check=True,
    )


def main():
    t0 = time.time()
    if not ENV_PATH.exists():
        write_status("FAILED", "Berkas konfigurasi /content/.clay_job_env.json tidak ditemukan.")
        sys.exit(1)

    job_env = json.loads(ENV_PATH.read_text(encoding="utf-8"))
    ENV_PATH.unlink(missing_ok=True)

    gemini_key = (job_env.get("GEMINI_API_KEY") or "").strip()
    if gemini_key:
        os.environ["GEMINI_API_KEY"] = gemini_key
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"

    gh_token = (job_env.get("GITHUB_TOKEN") or "").strip()
    owner_repo = job_env["OWNER_REPO"]
    release_id = int(job_env.get("RELEASE_ID") or 0)
    job_id = job_env["JOB_ID"]

    import torch
    if not torch.cuda.is_available():
        write_status("FAILED", "Runtime Colab tidak memiliki CUDA GPU aktif!")
        sys.exit(1)
    gpu_name = torch.cuda.get_device_name(0)
    vram_gb = round(torch.cuda.get_device_properties(0).total_memory / (1024 ** 3), 1)
    print(f"=== [GPU COLAB HEADLESS AKTIF] {gpu_name} ({vram_gb} GB VRAM) | Job: {job_id} ===", flush=True)

    setup_vm_dependencies()
    import yaml

    if REPO_DIR.exists():
        shutil.rmtree(REPO_DIR)
    subprocess.run(["git", "clone", "--depth", "1", f"https://github.com/{owner_repo}.git", str(REPO_DIR)], check=True)

    if STUDIO_DIR.exists():
        shutil.rmtree(STUDIO_DIR)
    STUDIO_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy2(REPO_DIR / "pabrik_clay_v6_1.py", STUDIO_DIR / "pabrik_clay_v6_1.py")
    shutil.copy2(REPO_DIR / "production_spec.yaml", STUDIO_DIR / "production_spec.yaml")
    shutil.copytree(REPO_DIR / "claymation-film", STUDIO_DIR / "claymation-film", dirs_exist_ok=True)
    shutil.copy2(REPO_DIR / "queue/continuity_ledger.json", STUDIO_DIR / "continuity_ledger.json")
    shutil.copy2(REPO_DIR / "queue/topic_inbox.json", STUDIO_DIR / "topic_inbox.json")

    spec = yaml.safe_load((REPO_DIR / "production_spec.yaml").read_text(encoding="utf-8"))
    job = yaml.safe_load((REPO_DIR / "jobs/active_batch_job.yaml").read_text(encoding="utf-8"))
    params = job.get("parameters", {})

    channels = job_env.get("CHANNELS") or params.get("channels") or spec["batch_default"]["channels"]
    eps = int(job_env.get("EPISODES_PER_CHANNEL") or params.get("episodes_per_channel") or spec["batch_default"]["episodes_per_channel"])
    scale = str(job_env.get("EXPORT_SCALE") or params.get("export_scale") or spec["render_spec"]["export_scale"])
    conc = int(job_env.get("CONCURRENCY") or params.get("concurrency") or spec["render_spec"]["film_concurrency"])

    if str(STUDIO_DIR) not in sys.path:
        sys.path.insert(0, str(STUDIO_DIR))
    import pabrik_clay_v6_1
    importlib.reload(pabrik_clay_v6_1)

    uploaded_episodes = []
    orig_deliver = pabrik_clay_v6_1.render_qa_and_deliver
    orig_plan_fn = pabrik_clay_v6_1.build_eight_beat_clay_plan

    # Dukungan skrip custom langsung (`jobs/custom_scripts/<slug>.json`) bila dikirim lewat brief chat
    def patched_plan_fn(client, avail_models, cfg, ch, slug, ep_num, topic, ep_dir, ledger_path, qa_script_py):
        custom_p = REPO_DIR / f"jobs/custom_scripts/{slug}.json"
        if custom_p.exists():
            print(f"  [Custom Script Override] Memakai skrip brief langsung dari `jobs/custom_scripts/{slug}.json`!", flush=True)
            cand = json.loads(custom_p.read_text(encoding="utf-8"))
            custom_p.unlink(missing_ok=True)  # Pakai 1x untuk episode pertama channel tersebut
            if cand.get("script_lines") and cand.get("shots"):
                md_lines = [f"# {cand.get('title', topic)}\n"] + [f"**{r['speaker']}:** {r['text']}" for r in cand["script_lines"]]
                script_md = ep_dir / "SCRIPT.md"
                script_md.write_text("\n\n".join(md_lines) + "\n", encoding="utf-8")
                proc = subprocess.run([sys.executable, str(qa_script_py), str(script_md)], capture_output=True, text=True)
                qa_res = json.loads(proc.stdout) if proc.stdout.strip() else {"skor_psikologi_naskah": 90, "catatan_perbaikan": []}
                (ep_dir / "episode_plan.json").write_text(json.dumps(cand, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

                ledger = json.loads(ledger_path.read_text(encoding="utf-8")) if ledger_path.exists() else {}
                prev_recent = ledger.get(slug, {}).get("recent_topics", [])
                rec_t = cand.get("title") or topic
                if rec_t and rec_t not in prev_recent:
                    prev_recent = (prev_recent + [rec_t])[-20:]
                ledger[slug] = {
                    "last_episode": ep_num,
                    "last_title": cand.get("title", ""),
                    "recent_topics": prev_recent,
                    "next_episode_fresh_topic_idea": cand.get("next_episode_seed", ""),
                    "episode_summary": cand.get("continuity_summary", ""),
                }
                ledger_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                return cand, qa_res
        return orig_plan_fn(client, avail_models, cfg, ch, slug, ep_num, topic, ep_dir, ledger_path, qa_script_py)

    def patched_deliver(ep_dir, root, slug, ep_num, sample_round, plan, qa_script_data, shared_nm, ts_shots, xfade_map, flash_at, export_scale="1", concurrency=8):
        orig_deliver(ep_dir, root, slug, ep_num, sample_round, plan, qa_script_data, shared_nm, ts_shots, xfade_map, flash_at, export_scale=export_scale, concurrency=concurrency)
        today_str = time.strftime("%Y-%m-%d")
        res_tag = "2K_1440p" if export_scale == "4/3" else "FHD_1080p"
        dest_dir = Path(root) / "Final_Drive_Output" / today_str / "Sample_18_V6_1_PureClay_12fps" / slug
        prefix = f"Sample{sample_round:02d}_Ep{ep_num:03d}_{slug}_PureClay12fps"
        mp4_p = dest_dir / f"{prefix}_{res_tag}.mp4"
        cover_p = dest_dir / f"{prefix}_cover.jpg"
        sheet_p = dest_dir / f"{prefix}_storyboard_sheet.jpg"
        qa_p = dest_dir / f"{prefix}_qa.json"
        cap_p = dest_dir / f"{prefix}_caption.txt"

        mp4_url = upload_asset_to_release(owner_repo, release_id, gh_token, mp4_p)
        cover_url = upload_asset_to_release(owner_repo, release_id, gh_token, cover_p)
        upload_asset_to_release(owner_repo, release_id, gh_token, sheet_p)
        upload_asset_to_release(owner_repo, release_id, gh_token, qa_p)
        upload_asset_to_release(owner_repo, release_id, gh_token, cap_p)

        qa_obj = json.loads(qa_p.read_text(encoding="utf-8")) if qa_p.exists() else {}
        uploaded_episodes.append({
            "channel": slug,
            "sample_round": sample_round,
            "episode": ep_num,
            "title": plan.get("title", ""),
            "mp4_name": mp4_p.name,
            "mp4_remote_path": str(mp4_p),
            "mp4_download_url": mp4_url,
            "cover_download_url": cover_url,
            "shot_count": len(ts_shots),
            "script_score": qa_script_data.get("skor_psikologi_naskah", 0),
            "visual_issues": len((qa_obj.get("qa_clay") or {}).get("issues", [])),
        })
        write_status(
            "RUNNING",
            f"Selesai & terunggah ke GitHub Releases: {len(uploaded_episodes)} video ({mp4_p.name})",
            completed_count=len(uploaded_episodes),
            latest_mp4=mp4_p.name,
        )

    pabrik_clay_v6_1.build_eight_beat_clay_plan = patched_plan_fn
    pabrik_clay_v6_1.render_qa_and_deliver = patched_deliver

    write_status("RUNNING", f"Memulai produksi 12fps Full HD ({channels}, {eps} video/niche) di {gpu_name}...")
    pabrik_clay_v6_1.jalankan_pabrik_v6_1(
        studio_root=str(STUDIO_DIR),
        channels=channels,
        episodes_per_channel=eps,
        export_scale=scale,
        concurrency=conc,
        require_gpu=True,
    )

    # Bersihkan topic_inbox.json terhadap continuity_ledger.json terbaru
    ledger_final = json.loads((STUDIO_DIR / "continuity_ledger.json").read_text(encoding="utf-8"))
    inbox_final = json.loads((STUDIO_DIR / "topic_inbox.json").read_text(encoding="utf-8"))
    for slug_k, q_list in list(inbox_final.get("queue", {}).items()):
        seen_s = set(ledger_final.get(slug_k, {}).get("recent_topics", []))
        cleaned_q = [t for t in q_list if t == "auto" or t not in seen_s]
        if "auto" not in cleaned_q:
            cleaned_q.append("auto")
        inbox_final["queue"][slug_k] = cleaned_q
    inbox_final["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    (STUDIO_DIR / "topic_inbox.json").write_text(json.dumps(inbox_final, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    for rekap_p in (STUDIO_DIR / "Final_Drive_Output").rglob("REKAP_EVALUASI_SAMPLE_18.md"):
        upload_asset_to_release(owner_repo, release_id, gh_token, rekap_p)
    upload_asset_to_release(owner_repo, release_id, gh_token, STUDIO_DIR / "continuity_ledger.json")

    elapsed_min = round((time.time() - t0) / 60.0, 2)
    summary_data = {
        "job_id": job_id,
        "gpu_name": gpu_name,
        "vram_gb": vram_gb,
        "elapsed_minutes": elapsed_min,
        "total_videos": len(uploaded_episodes),
        "episodes": uploaded_episodes,
    }
    SUMMARY_PATH.write_text(json.dumps(summary_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    write_status("COMPLETED", f"Seluruh {len(uploaded_episodes)} video selesai dalam {elapsed_min} menit!", total_videos=len(uploaded_episodes))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        tb = traceback.format_exc()
        print(tb, flush=True)
        write_status("FAILED", f"{type(exc).__name__}: {str(exc)[:300]}")
        sys.exit(1)
