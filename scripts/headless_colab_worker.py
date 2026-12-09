#!/usr/bin/env python3
"""
Headless Google Colab L4 Worker (`scripts/headless_colab_worker.py` — Clean Base-Skill V1.0):
Menjalankan `claymation-film/scripts/colab_base_pipeline.py` dengan arsitektur zero-error Release-native heartbeat
(100% bebas bug `colab download` 20-menit Issue #140 & `colab exec` hang Issue #183).
"""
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

SUMMARY_PATH = Path("/content/worker_summary.json")
HEARTBEAT_PATH = Path("/content/worker_heartbeat.json")
FAILED_PATH = Path("/content/worker_failed.json")
LOG_PATH = Path("/content/worker.log")
ENV_PATH = Path("/content/.clay_job_env.json")
REPO_DIR = Path("/content/claymation_repo")
WORK_DIR = Path("/content/clay_base_work")
UA = "ClaymationBaseSkill-ColabWorker/1.0"

_CTX = {
    "owner_repo": "",
    "release_id": 0,
    "gh_token": "",
    "gemini_key": "",
    "job_id": "unknown",
    "gpu_name": "detecting",
    "vram_gb": 0.0,
    "state": "BOOTING",
    "stage": "initializing",
    "t0": time.time(),
}
_ASSET_IDS: dict[str, int] = {}
_LOCK = threading.Lock()
_STOP_HB = threading.Event()


def sanitize(text: str) -> str:
    s = str(text or "")
    for sec in (_CTX.get("gh_token", ""), _CTX.get("gemini_key", "")):
        if sec and len(sec) >= 8:
            s = s.replace(sec, "***REDACTED***")
    s = re.sub(r"AIza[A-Za-z0-9_\-]{20,}", "AIza***REDACTED***", s)
    s = re.sub(r"gh[pousr]_[A-Za-z0-9_]{16,}", "gh_***REDACTED***", s)
    s = re.sub(r"1//[A-Za-z0-9_\-]{20,}", "1//***REDACTED***", s)
    return s


def log_tail(n: int = 24) -> list[str]:
    if not LOG_PATH.exists():
        return []
    lines = [sanitize(x.rstrip())[:240] for x in LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines() if x.strip()]
    return lines[-n:]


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
                    req_d = urllib.request.Request(
                        f"https://api.github.com/repos/{owner_repo}/releases/assets/{old_id}",
                        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "User-Agent": UA},
                        method="DELETE",
                    )
                    try:
                        urllib.request.urlopen(req_d, timeout=20).read()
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
        "state": _CTX["state"],
        "stage": _CTX["stage"],
        "gpu_name": _CTX["gpu_name"],
        "vram_gb": _CTX["vram_gb"],
        "elapsed_sec": round(time.time() - _CTX["t0"], 1),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "log_tail": log_tail(24),
    }
    HEARTBEAT_PATH.write_text(json.dumps(hb, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    upload_release_asset(HEARTBEAT_PATH, quiet=True)


def _hb_loop():
    while not _STOP_HB.wait(70.0):
        try:
            push_hb()
        except Exception:
            pass


def setup_ubuntu24_and_python_deps(template_pkg_dir: Path) -> Path:
    push_hb("Menyiapkan Node.js 22, pustaka Chromium Ubuntu 24.04 (`t64`), & paket Python AI...")
    need_node = True
    if shutil.which("node"):
        try:
            v = int(subprocess.check_output(["node", "-v"], text=True).strip().lstrip("v").split(".")[0])
            need_node = v < 20
        except Exception:
            need_node = True
    if need_node:
        subprocess.run("curl -fsSL https://deb.nodesource.com/setup_22.x | bash - && apt-get install -y -qq nodejs", shell=True, check=True)
    else:
        subprocess.run(["apt-get", "update", "-qq"], check=False)

    # Ubuntu 24.04 Noble exact package names (`t64`) so Remotion Headless Chrome runs without missing shared libs!
    subprocess.run(
        [
            "apt-get", "install", "-y", "-qq",
            "ffmpeg", "git", "libnss3", "libatk1.0-0t64", "libatk-bridge2.0-0t64",
            "libcups2t64", "libdrm2", "libxkbcommon0", "libxcomposite1", "libxdamage1",
            "libxrandr2", "libgbm1", "libasound2t64", "libxshmfence1", "libpango-1.0-0", "libcairo2",
        ],
        check=False,
    )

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
        "imageio_ffmpeg": "imageio[ffmpeg]",
    }
    missing = [pip_n for mod_n, pip_n in pkg_map.items() if importlib.util.find_spec(mod_n) is None]
    if missing:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q"] + missing, check=True)

    nm_cache = Path("/tmp/remotion_base_deps")
    if not (nm_cache / "node_modules/@remotion/renderer").exists():
        nm_cache.mkdir(parents=True, exist_ok=True)
        shutil.copy2(template_pkg_dir / "package.json", nm_cache / "package.json")
        subprocess.run(["npm", "install", "--include=dev", "--silent", "--no-audit", "--no-fund"], cwd=nm_cache, check=True)
    return nm_cache / "node_modules"


def main():
    job_env = json.loads(ENV_PATH.read_text(encoding="utf-8"))
    ENV_PATH.unlink(missing_ok=True)

    _CTX.update({
        "owner_repo": job_env["OWNER_REPO"],
        "release_id": int(job_env["RELEASE_ID"]),
        "gh_token": job_env["GITHUB_TOKEN"],
        "gemini_key": job_env.get("GEMINI_API_KEY", ""),
        "job_id": job_env["JOB_ID"],
        "state": "RUNNING",
    })
    if _CTX["gemini_key"]:
        os.environ["GEMINI_API_KEY"] = _CTX["gemini_key"]
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"

    threading.Thread(target=_hb_loop, daemon=True).start()
    push_hb("Memeriksa GPU CUDA...")

    import torch
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA GPU tidak aktif di sesi Colab!")
    _CTX["gpu_name"] = torch.cuda.get_device_name(0)
    _CTX["vram_gb"] = round(torch.cuda.get_device_properties(0).total_memory / (1024 ** 3), 1)
    print(f"=== [COLAB GPU AKTIF] {_CTX['gpu_name']} ({_CTX['vram_gb']} GB VRAM) ===", flush=True)

    if REPO_DIR.exists():
        shutil.rmtree(REPO_DIR)
    subprocess.run(["git", "clone", "--depth", "1", f"https://github.com/{_CTX['owner_repo']}.git", str(REPO_DIR)], check=True)

    skill_dir = REPO_DIR / "claymation-film"
    shared_nm = setup_ubuntu24_and_python_deps(skill_dir / "templates/project")

    sys.path.insert(0, str(skill_dir / "scripts"))
    import colab_base_pipeline

    topic = job_env.get("TOPIC") or "Mengapa Ratu Lebah Baru Dikurung dengan Sumbat Gula di Kotak Kayu Kecil Sebelum Diterima Koloni"
    voice_name = job_env.get("VOICE_NAME") or "Aoede"

    push_hb(f"Memproduksi film claymation 2K: {topic[:70]}")
    res = colab_base_pipeline.produce_single_claymation_film(
        skill_dir=skill_dir,
        work_root=WORK_DIR,
        topic=topic,
        voice_name=voice_name,
        shared_nm=shared_nm,
    )

    url_2k = upload_release_asset(res["mp4_2k"])
    url_drive = upload_release_asset(res["mp4_drive_fhd"])
    url_sheet = upload_release_asset(res["contact_sheet"])
    url_cover = upload_release_asset(res["cover_jpg"])
    upload_release_asset(res["qa_json"])
    grid_urls = [upload_release_asset(gp) for gp in res["storyboard_grids"]]
    for doc_n in ("SCRIPT.md", "VISUAL_BIBLE.md", "PROMPTS.md"):
        upload_release_asset(res["project_dir"] / doc_n)

    _STOP_HB.set()
    _CTX["state"] = "COMPLETED"
    summary = {
        "job_id": _CTX["job_id"],
        "gpu_name": _CTX["gpu_name"],
        "vram_gb": _CTX["vram_gb"],
        "elapsed_minutes": round((time.time() - _CTX["t0"]) / 60.0, 2),
        "slug": res["slug"],
        "title": res["title"],
        "shot_count": res["shot_count"],
        "video_clip_count": res["video_clip_count"],
        "qa_issues": res["qa_issues"],
        "mp4_2k_url": url_2k,
        "mp4_drive_fhd_url": url_drive,
        "contact_sheet_url": url_sheet,
        "cover_url": url_cover,
        "storyboard_grid_urls": grid_urls,
    }
    SUMMARY_PATH.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    upload_release_asset(SUMMARY_PATH)
    print("=== [PRODUKSI BASE SKILL SELESAI 100%] ===", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        _STOP_HB.set()
        tb = sanitize(traceback.format_exc())
        err = sanitize(f"{type(exc).__name__}: {str(exc)[:380]}")
        print(tb, flush=True)
        FAILED_PATH.write_text(
            json.dumps({"job_id": _CTX["job_id"], "error": err, "traceback": tb[-2400:], "log_tail": log_tail(30)}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        try:
            upload_release_asset(FAILED_PATH)
        except Exception:
            pass
        sys.exit(1)
