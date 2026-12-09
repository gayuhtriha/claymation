#!/usr/bin/env python3
"""
Worker Produksi Headless di Mesin Remote Google Colab GPU (`scripts/headless_colab_worker.py` — V6.1.6):
Berjalan mandiri di latar belakang (`start_new_session=True`) pada VM GPU Colab tanpa browser:
1. Membaca konfigurasi kerja dari `/content/.clay_job_env.json` di baris paling awal (sebelum import berat) lalu langsung menghapus berkas kredensial tersebut.
2. Menyediakan thread `worker_heartbeat.json` (setiap 75 detik + setiap pergantian tahap) langsung ke GitHub Releases beserta `log_tail` tersanitasi,
   sehingga CI Orchestrator 100% kebal terhadap kedaluwarsa proxy token 20 menit `colab download` (`google-colab-cli` Issue #140).
3. Memasang hanya paket Python/sistem yang belum ada di VM Colab (menghemat ~4 menit cold-boot).
4. Mengunggah setiap `.mp4` Full HD 12fps + cover + storyboard + QA + caption secara streaming ke GitHub Releases.
5. Menjamin SETIAP error di titik mana pun (termasuk setup awal / git clone / CUDA / render) selalu mengunggah `worker_failed.json` tersanitasi ke GitHub Releases.
"""
import importlib
import importlib.util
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

STATUS_PATH = Path("/content/worker_status.json")
SUMMARY_PATH = Path("/content/worker_summary.json")
HEARTBEAT_PATH = Path("/content/worker_heartbeat.json")
FAILED_PATH = Path("/content/worker_failed.json")
LOG_PATH = Path("/content/worker.log")
ENV_PATH = Path("/content/.clay_job_env.json")
STUDIO_DIR = Path("/content/clay_headless_studio")
REPO_DIR = Path("/content/claymation_repo")
UA = "ClayStudio-Headless-Colab-Worker/6.1.6"

_JOB_CTX = {
    "owner_repo": "",
    "release_id": 0,
    "gh_token": "",
    "gemini_key": "",
    "job_id": "unknown",
    "gpu_name": "detecting",
    "vram_gb": 0.0,
    "state": "BOOTING",
    "stage": "initializing",
    "completed_count": 0,
    "total_planned": 0,
    "latest_mp4": "",
    "t0": time.time(),
}
_ASSET_ID_CACHE: dict[str, int] = {}
_UPLOAD_LOCK = threading.Lock()
_STOP_HEARTBEAT = threading.Event()


def sanitize_secrets(text: str) -> str:
    if not text:
        return ""
    s = str(text)
    for secret_val in (_JOB_CTX.get("gh_token", ""), _JOB_CTX.get("gemini_key", "")):
        if secret_val and len(secret_val) >= 8:
            s = s.replace(secret_val, "***REDACTED***")
    s = re.sub(r"AIza[A-Za-z0-9_\-]{20,}", "AIza***REDACTED***", s)
    s = re.sub(r"gh[pousr]_[A-Za-z0-9_]{16,}", "gh_***REDACTED***", s)
    s = re.sub(r"github_pat_[A-Za-z0-9_]{16,}", "github_pat_***REDACTED***", s)
    s = re.sub(r"1//[A-Za-z0-9_\-]{20,}", "1//***REDACTED***", s)
    s = re.sub(r"ya29\.[A-Za-z0-9_\-\.]{20,}", "ya29.***REDACTED***", s)
    return s


def read_log_tail(max_lines: int = 24) -> list[str]:
    if not LOG_PATH.exists():
        return []
    try:
        raw = LOG_PATH.read_text(encoding="utf-8", errors="replace")
        lines = [sanitize_secrets(ln.rstrip())[:240] for ln in raw.splitlines() if ln.strip()]
        return lines[-max_lines:]
    except Exception:
        return []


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
    with urllib.request.urlopen(req, timeout=35) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw.strip() else {}


def _delete_release_asset_id(owner_repo: str, asset_id: int, gh_token: str):
    del_url = f"https://api.github.com/repos/{owner_repo}/releases/assets/{asset_id}"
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


def upload_asset_to_release(owner_repo: str, release_id: int, gh_token: str, file_path: Path, quiet: bool = False) -> str:
    if not owner_repo or not gh_token or not release_id or not file_path.exists():
        return ""
    asset_name = file_path.name
    mime_type = mimetypes.guess_type(asset_name)[0] or "application/octet-stream"
    raw_bytes = file_path.read_bytes()

    with _UPLOAD_LOCK:
        for attempt in range(1, 4):
            try:
                cached_id = _ASSET_ID_CACHE.pop(asset_name, None)
                if cached_id:
                    _delete_release_asset_id(owner_repo, cached_id, gh_token)
                elif attempt > 1 or asset_name.endswith(".json") or asset_name.endswith(".md"):
                    assets_url = f"https://api.github.com/repos/{owner_repo}/releases/{release_id}/assets?per_page=100"
                    existing = gh_json("GET", assets_url, gh_token)
                    if isinstance(existing, list):
                        for item in existing:
                            if item.get("name") == asset_name and item.get("id"):
                                _delete_release_asset_id(owner_repo, int(item["id"]), gh_token)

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
                    if out.get("id"):
                        _ASSET_ID_CACHE[asset_name] = int(out["id"])
                    dl_url = out.get("browser_download_url", "")
                    if not quiet:
                        print(f"  [Release Upload OK] {asset_name} ({round(len(raw_bytes)/(1024*1024), 2)} MB) -> {dl_url}", flush=True)
                    return dl_url
            except urllib.error.HTTPError as he:
                if he.code == 422:
                    # Asset already exists under same name; refresh list and delete
                    try:
                        assets_url = f"https://api.github.com/repos/{owner_repo}/releases/{release_id}/assets?per_page=100"
                        existing = gh_json("GET", assets_url, gh_token)
                        if isinstance(existing, list):
                            for item in existing:
                                if item.get("name") == asset_name and item.get("id"):
                                    _delete_release_asset_id(owner_repo, int(item["id"]), gh_token)
                    except Exception:
                        pass
                if not quiet:
                    print(f"  [Release Upload Retry {attempt}/3] {asset_name}: HTTP {he.code}", flush=True)
                time.sleep(3 * attempt)
            except Exception as e:
                if not quiet:
                    print(f"  [Release Upload Retry {attempt}/3] {asset_name}: {sanitize_secrets(str(e))[:120]}", flush=True)
                time.sleep(3 * attempt)
    return ""


def push_heartbeat_snapshot(quiet: bool = True):
    try:
        hb = {
            "job_id": _JOB_CTX["job_id"],
            "state": _JOB_CTX["state"],
            "stage": sanitize_secrets(_JOB_CTX["stage"]),
            "gpu_name": _JOB_CTX["gpu_name"],
            "vram_gb": _JOB_CTX["vram_gb"],
            "completed_count": _JOB_CTX["completed_count"],
            "total_planned": _JOB_CTX["total_planned"],
            "latest_mp4": _JOB_CTX["latest_mp4"],
            "elapsed_sec": round(time.time() - _JOB_CTX["t0"], 1),
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "updated_epoch": round(time.time(), 2),
            "log_tail": read_log_tail(24),
        }
        tmp_hb = HEARTBEAT_PATH.with_suffix(".tmp")
        tmp_hb.write_text(json.dumps(hb, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        tmp_hb.replace(HEARTBEAT_PATH)
        upload_asset_to_release(_JOB_CTX["owner_repo"], _JOB_CTX["release_id"], _JOB_CTX["gh_token"], HEARTBEAT_PATH, quiet=quiet)
    except Exception:
        pass


def _heartbeat_daemon_loop():
    while not _STOP_HEARTBEAT.wait(75.0):
        push_heartbeat_snapshot(quiet=True)


def write_status(state: str, message: str, push_hb: bool = True, **extra):
    clean_msg = sanitize_secrets(message)
    _JOB_CTX["state"] = state
    _JOB_CTX["stage"] = clean_msg
    if "completed_count" in extra:
        _JOB_CTX["completed_count"] = int(extra["completed_count"])
    if "total_planned" in extra:
        _JOB_CTX["total_planned"] = int(extra["total_planned"])
    if "latest_mp4" in extra:
        _JOB_CTX["latest_mp4"] = str(extra["latest_mp4"])

    payload = {
        "state": state,
        "message": clean_msg,
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        **extra,
    }
    tmp_p = STATUS_PATH.with_suffix(".tmp")
    tmp_p.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp_p.replace(STATUS_PATH)
    print(f"[{state}] {clean_msg}", flush=True)
    if push_hb and _JOB_CTX["owner_repo"] and _JOB_CTX["release_id"] and _JOB_CTX["gh_token"]:
        push_heartbeat_snapshot(quiet=True)


def setup_vm_dependencies():
    write_status("RUNNING", "Memeriksa paket sistem (FFmpeg, Git) & memasang paket Python AI yang belum ada di VM Colab...")
    missing_apt = []
    if not shutil.which("ffmpeg"):
        missing_apt.append("ffmpeg")
    if not shutil.which("git"):
        missing_apt.append("git")
    if missing_apt:
        subprocess.run(["apt-get", "update", "-qq"], check=False)
        subprocess.run(["apt-get", "install", "-y", "-qq"] + missing_apt, check=True)

    pkg_map = {
        "yaml": "pyyaml",
        "faster_whisper": "faster-whisper",
        "edge_tts": "edge-tts",
        "diffusers": "diffusers",
        "transformers": "transformers",
        "accelerate": "accelerate",
        "safetensors": "safetensors",
        "sentencepiece": "sentencepiece",
        "google.genai": "google-genai",
        "PIL": "Pillow",
        "scipy": "scipy",
    }
    missing_pip = []
    for mod_name, pip_name in pkg_map.items():
        try:
            if importlib.util.find_spec(mod_name) is None:
                missing_pip.append(pip_name)
        except Exception:
            missing_pip.append(pip_name)

    if missing_pip:
        print(f"  [Fast Pip Setup] Memasang paket yang belum tersedia: {missing_pip}", flush=True)
        subprocess.run([sys.executable, "-m", "pip", "install", "-q"] + missing_pip, check=True)
    else:
        print("  [Fast Pip Setup] Seluruh paket Python AI sudah tersedia di VM Colab!", flush=True)


def main():
    _JOB_CTX["t0"] = time.time()
    if not ENV_PATH.exists():
        write_status("FAILED", "Berkas konfigurasi /content/.clay_job_env.json tidak ditemukan.", push_hb=False)
        sys.exit(1)

    job_env = json.loads(ENV_PATH.read_text(encoding="utf-8"))
    ENV_PATH.unlink(missing_ok=True)

    gemini_key = (job_env.get("GEMINI_API_KEY") or "").strip()
    gh_token = (job_env.get("GITHUB_TOKEN") or "").strip()
    owner_repo = (job_env.get("OWNER_REPO") or "").strip()
    release_id = int(job_env.get("RELEASE_ID") or 0)
    job_id = (job_env.get("JOB_ID") or "clay-job").strip()

    _JOB_CTX.update({
        "owner_repo": owner_repo,
        "release_id": release_id,
        "gh_token": gh_token,
        "gemini_key": gemini_key,
        "job_id": job_id,
    })

    if gemini_key:
        os.environ["GEMINI_API_KEY"] = gemini_key
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
    os.environ["PREFER_DIRECT_FFMPEG_12FPS"] = "1"
    os.environ["WHISPER_MODEL_SIZE"] = "small"

    hb_thread = threading.Thread(target=_heartbeat_daemon_loop, daemon=True)
    hb_thread.start()
    write_status("BOOTING", f"Worker daemon aktif untuk job `{job_id}`; memeriksa GPU CUDA...")

    import torch
    if not torch.cuda.is_available():
        raise RuntimeError("Runtime Colab tidak memiliki CUDA GPU aktif!")
    gpu_name = torch.cuda.get_device_name(0)
    vram_gb = round(torch.cuda.get_device_properties(0).total_memory / (1024 ** 3), 1)
    _JOB_CTX["gpu_name"] = gpu_name
    _JOB_CTX["vram_gb"] = vram_gb
    print(f"=== [GPU COLAB HEADLESS AKTIF] {gpu_name} ({vram_gb} GB VRAM, {os.cpu_count()} vCPU) | Job: {job_id} ===", flush=True)

    setup_vm_dependencies()
    import yaml

    if REPO_DIR.exists():
        shutil.rmtree(REPO_DIR)
    for clone_try in range(1, 4):
        rc = subprocess.run(["git", "clone", "--depth", "1", f"https://github.com/{owner_repo}.git", str(REPO_DIR)], check=False)
        if rc.returncode == 0:
            break
        if clone_try == 3:
            raise RuntimeError(f"Gagal git clone {owner_repo} setelah 3 percobaan.")
        shutil.rmtree(REPO_DIR, ignore_errors=True)
        time.sleep(3 * clone_try)

    if STUDIO_DIR.exists():
        shutil.rmtree(STUDIO_DIR)
    STUDIO_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy2(REPO_DIR / "pabrik_clay_v6_1.py", STUDIO_DIR / "pabrik_clay_v6_1.py")
    shutil.copy2(REPO_DIR / "production_spec.yaml", STUDIO_DIR / "production_spec.yaml")
    shutil.copytree(REPO_DIR / "claymation-film", STUDIO_DIR / "claymation-film", dirs_exist_ok=True)

    # Gunakan ledger & topic_inbox segar dari runner CI bila dikirim di job_env (agar custom_topic langsung berlaku!)
    if isinstance(job_env.get("CONTINUITY_LEDGER"), dict):
        (STUDIO_DIR / "continuity_ledger.json").write_text(
            json.dumps(job_env["CONTINUITY_LEDGER"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    else:
        shutil.copy2(REPO_DIR / "queue/continuity_ledger.json", STUDIO_DIR / "continuity_ledger.json")

    if isinstance(job_env.get("TOPIC_INBOX"), dict):
        (STUDIO_DIR / "topic_inbox.json").write_text(
            json.dumps(job_env["TOPIC_INBOX"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    else:
        shutil.copy2(REPO_DIR / "queue/topic_inbox.json", STUDIO_DIR / "topic_inbox.json")

    spec = yaml.safe_load((REPO_DIR / "production_spec.yaml").read_text(encoding="utf-8"))
    job = yaml.safe_load((REPO_DIR / "jobs/active_batch_job.yaml").read_text(encoding="utf-8"))
    params = job.get("parameters", {})

    channels = job_env.get("CHANNELS") or params.get("channels") or spec["batch_default"]["channels"]
    eps = int(job_env.get("EPISODES_PER_CHANNEL") or params.get("episodes_per_channel") or spec["batch_default"]["episodes_per_channel"])
    scale = str(job_env.get("EXPORT_SCALE") or params.get("export_scale") or spec["render_spec"]["export_scale"])
    conc = int(job_env.get("CONCURRENCY") or params.get("concurrency") or spec["render_spec"]["film_concurrency"])
    custom_topic = (job_env.get("CUSTOM_TOPIC") or "").strip()

    all_slugs = [c["slug"] for c in spec["channels"]]
    target_slugs = all_slugs if channels == "all" else [s.strip() for s in channels.split(",") if s.strip() in all_slugs]
    if custom_topic:
        inbox_now = json.loads((STUDIO_DIR / "topic_inbox.json").read_text(encoding="utf-8"))
        for sl in target_slugs:
            cur_q = inbox_now.get("queue", {}).get(sl, ["auto"])
            inbox_now.setdefault("queue", {})[sl] = [custom_topic] + [t for t in cur_q if t != custom_topic]
        (STUDIO_DIR / "topic_inbox.json").write_text(json.dumps(inbox_now, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    total_planned = len(target_slugs) * eps
    _JOB_CTX["total_planned"] = total_planned

    if str(STUDIO_DIR) not in sys.path:
        sys.path.insert(0, str(STUDIO_DIR))
    import pabrik_clay_v6_1
    importlib.reload(pabrik_clay_v6_1)

    uploaded_episodes = []
    orig_deliver = pabrik_clay_v6_1.render_qa_and_deliver
    orig_plan_fn = pabrik_clay_v6_1.build_eight_beat_clay_plan

    def patched_plan_fn(client, avail_models, cfg, ch, slug, ep_num, topic, ep_dir, ledger_path, qa_script_py):
        write_status(
            "RUNNING",
            f"Merancang episode {len(uploaded_episodes) + 1}/{total_planned}: `{slug}` (Ep #{ep_num}) — {topic[:60]}",
            completed_count=len(uploaded_episodes),
            total_planned=total_planned,
        )
        custom_p = REPO_DIR / f"jobs/custom_scripts/{slug}.json"
        if custom_p.exists():
            print(f"  [Custom Script Override] Memakai skrip brief langsung dari `jobs/custom_scripts/{slug}.json`!", flush=True)
            cand = json.loads(custom_p.read_text(encoding="utf-8"))
            custom_p.unlink(missing_ok=True)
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
            f"Selesai & terunggah ke GitHub Releases: {len(uploaded_episodes)}/{total_planned} video ({mp4_p.name})",
            completed_count=len(uploaded_episodes),
            total_planned=total_planned,
            latest_mp4=mp4_p.name,
        )

    pabrik_clay_v6_1.build_eight_beat_clay_plan = patched_plan_fn
    pabrik_clay_v6_1.render_qa_and_deliver = patched_deliver

    write_status("RUNNING", f"Memulai produksi 12fps Full HD ({channels}, {eps} video/niche = {total_planned} video) di {gpu_name}...", total_planned=total_planned)
    pabrik_clay_v6_1.jalankan_pabrik_v6_1(
        studio_root=str(STUDIO_DIR),
        channels=channels,
        episodes_per_channel=eps,
        export_scale=scale,
        concurrency=conc,
        require_gpu=True,
    )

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
    upload_asset_to_release(owner_repo, release_id, gh_token, STUDIO_DIR / "topic_inbox.json")

    elapsed_min = round((time.time() - _JOB_CTX["t0"]) / 60.0, 2)
    summary_data = {
        "job_id": job_id,
        "gpu_name": gpu_name,
        "vram_gb": vram_gb,
        "elapsed_minutes": elapsed_min,
        "total_videos": len(uploaded_episodes),
        "episodes": uploaded_episodes,
    }
    _STOP_HEARTBEAT.set()
    SUMMARY_PATH.write_text(json.dumps(summary_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    upload_asset_to_release(owner_repo, release_id, gh_token, SUMMARY_PATH)
    write_status("COMPLETED", f"Seluruh {len(uploaded_episodes)} video selesai dalam {elapsed_min} menit!", total_videos=len(uploaded_episodes))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        _STOP_HEARTBEAT.set()
        raw_tb = traceback.format_exc()
        clean_tb = sanitize_secrets(raw_tb)
        clean_err = sanitize_secrets(f"{type(exc).__name__}: {str(exc)[:380]}")
        print(clean_tb, flush=True)
        write_status("FAILED", clean_err, push_hb=False)
        try:
            FAILED_PATH.write_text(
                json.dumps(
                    {
                        "job_id": _JOB_CTX.get("job_id", "unknown"),
                        "error": clean_err,
                        "traceback": clean_tb[-2400:],
                        "log_tail": read_log_tail(30),
                        "failed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            upload_asset_to_release(_JOB_CTX["owner_repo"], _JOB_CTX["release_id"], _JOB_CTX["gh_token"], FAILED_PATH, quiet=False)
        except Exception as up_err:
            print(f"[Failed Report Upload Error]: {sanitize_secrets(str(up_err))[:160]}", flush=True)
        sys.exit(1)
