#!/usr/bin/env python3
"""
Jembatan Sinkronisasi Otomatis GitHub <-> Google Colab L4 (`colab_github_runner.py` — V6.1.6):
Membaca `production_spec.yaml` dan `jobs/active_batch_job.yaml` langsung dari repositori GitHub `claymation`,
menyinkronkan mesin terbaru ke `/content/drive/MyDrive/ClayStudio_V52`, menjalankan produksi Full HD 12fps,
membersihkan & mengunggah laporan `continuity_ledger.json` + `topic_inbox.json` + status job kembali ke GitHub,
dan opsional memutus runtime GPU L4 otomatis (`runtime.unassign()`) agar hemat Compute Unit Ultra!
"""
import base64
import importlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
import yaml


def sync_repo_to_drive(repo_dir: Path, studio_root: Path):
    studio_root.mkdir(parents=True, exist_ok=True)
    for fn in ("pabrik_clay_v6_1.py", "production_spec.yaml"):
        if (repo_dir / fn).exists():
            shutil.copy2(repo_dir / fn, studio_root / fn)

    src_skill = repo_dir / "claymation-film"
    dst_skill = studio_root / "claymation-film"
    if src_skill.exists():
        shutil.copytree(src_skill, dst_skill, dirs_exist_ok=True)

    q_ledger = repo_dir / "queue/continuity_ledger.json"
    d_ledger = studio_root / "continuity_ledger.json"
    if q_ledger.exists() and not d_ledger.exists():
        shutil.copy2(q_ledger, d_ledger)

    q_inbox = repo_dir / "queue/topic_inbox.json"
    d_inbox = studio_root / "topic_inbox.json"
    if q_inbox.exists():
        shutil.copy2(q_inbox, d_inbox)


def push_file_to_github(owner_repo: str, rel_path: str, local_file: Path, token: str, msg: str):
    if not token or not local_file.exists():
        return
    api_url = f"https://api.github.com/repos/{owner_repo}/contents/{rel_path}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "ClayStudio-Colab-Runner/6.1.6",
    }
    sha = None
    try:
        req_get = urllib.request.Request(api_url, headers=headers)
        with urllib.request.urlopen(req_get, timeout=15) as r:
            sha = json.loads(r.read().decode("utf-8")).get("sha")
    except Exception:
        pass

    body = {
        "message": msg,
        "content": base64.b64encode(local_file.read_bytes()).decode("ascii"),
    }
    if sha:
        body["sha"] = sha
    req_put = urllib.request.Request(
        api_url,
        data=json.dumps(body).encode("utf-8"),
        headers={**headers, "Content-Type": "application/json"},
        method="PUT",
    )
    try:
        with urllib.request.urlopen(req_put, timeout=20):
            print(f"[GitHub Sync OK] `{rel_path}` berhasil diperbarui di `{owner_repo}`.")
    except Exception as e:
        print(f"[GitHub Sync Skip `{rel_path}`]: {str(e)[:90]}")


def execute_single_job(repo_dir: Path, studio_root: Path, owner_repo: str, gh_token: str):
    spec = yaml.safe_load((repo_dir / "production_spec.yaml").read_text(encoding="utf-8"))
    job = yaml.safe_load((repo_dir / "jobs/active_batch_job.yaml").read_text(encoding="utf-8"))
    params = job.get("parameters", {})

    sync_repo_to_drive(repo_dir, studio_root)
    if str(studio_root) not in sys.path:
        sys.path.insert(0, str(studio_root))

    import pabrik_clay_v6_1
    importlib.reload(pabrik_clay_v6_1)

    channels = params.get("channels", spec["batch_default"]["channels"])
    eps = int(params.get("episodes_per_channel", spec["batch_default"]["episodes_per_channel"]))
    scale = str(params.get("export_scale", spec["render_spec"]["export_scale"]))
    conc = int(params.get("concurrency", spec["render_spec"]["film_concurrency"]))
    auto_disc = bool(params.get("auto_disconnect_on_complete", spec["studio"].get("auto_disconnect_gpu_on_finish", True)))

    print(f"=== EKSEKUSI OTOMATIS JOB `{job.get('job_id')}` DARI YAML (`{channels}`, {eps} video/niche, Full HD 12fps) ===")
    pabrik_clay_v6_1.jalankan_pabrik_v6_1(
        studio_root=str(studio_root),
        channels=channels,
        episodes_per_channel=eps,
        export_scale=scale,
        concurrency=conc,
        require_gpu=True,
    )

    # Bersihkan topic_inbox.json agar konsisten 100% dengan headless_colab_worker.py
    d_ledger = studio_root / "continuity_ledger.json"
    d_inbox = studio_root / "topic_inbox.json"
    if d_ledger.exists() and d_inbox.exists():
        ledger_final = json.loads(d_ledger.read_text(encoding="utf-8"))
        inbox_final = json.loads(d_inbox.read_text(encoding="utf-8"))
        for slug_k, q_list in list(inbox_final.get("queue", {}).items()):
            seen_s = set(ledger_final.get(slug_k, {}).get("recent_topics", []))
            cleaned_q = [t for t in q_list if t == "auto" or t not in seen_s]
            if "auto" not in cleaned_q:
                cleaned_q.append("auto")
            inbox_final["queue"][slug_k] = cleaned_q
        inbox_final["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        d_inbox.write_text(json.dumps(inbox_final, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    done_report = repo_dir / "jobs/last_completed_job.yaml"
    done_report.write_text(
        yaml.safe_dump(
            {
                "job_id": job.get("job_id"),
                "completed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "status": "COMPLETED_SAVED_TO_GOOGLE_DRIVE",
                "channels": channels,
                "episodes_per_channel": eps,
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    push_file_to_github(owner_repo, "queue/continuity_ledger.json", d_ledger, gh_token, f"chore(ledger): update after {job.get('job_id')} [skip ci]")
    push_file_to_github(owner_repo, "queue/topic_inbox.json", d_inbox, gh_token, f"chore(inbox): clean after {job.get('job_id')} [skip ci]")
    push_file_to_github(owner_repo, "jobs/last_completed_job.yaml", done_report, gh_token, f"chore(job): complete {job.get('job_id')} [skip ci]")
    return job.get("job_id"), auto_disc


def run_from_colab(owner_repo: str, mode: str = "run_once_save_cu", poll_seconds: int = 90):
    studio_root = Path("/content/drive/MyDrive/ClayStudio_V52")
    repo_dir = Path("/content/claymation_repo")
    gh_token = os.environ.get("GITHUB_TOKEN", "").strip()
    clone_url = f"https://{gh_token}@github.com/{owner_repo}.git" if gh_token else f"https://github.com/{owner_repo}.git"

    if not repo_dir.exists():
        subprocess.run(["git", "clone", "--depth", "1", clone_url, str(repo_dir)], check=True)
    else:
        subprocess.run(["git", "-C", str(repo_dir), "pull", "--ff-only"], check=False)

    if mode == "watch_github_24h":
        print(f"=== MODE LISTENER 24 JAM AKTIF: Memantau pemicu GitHub Actions `{owner_repo}` setiap {poll_seconds} detik ===")
        last_job_id = None
        done_p = repo_dir / "jobs/last_completed_job.yaml"
        if done_p.exists():
            last_job_id = (yaml.safe_load(done_p.read_text(encoding="utf-8")) or {}).get("job_id")
        while True:
            subprocess.run(["git", "-C", str(repo_dir), "pull", "--ff-only"], check=False)
            cur_job = yaml.safe_load((repo_dir / "jobs/active_batch_job.yaml").read_text(encoding="utf-8"))
            cid = cur_job.get("job_id")
            if cid and cid != last_job_id:
                jid, _ = execute_single_job(repo_dir, studio_root, owner_repo, gh_token)
                last_job_id = jid
            time.sleep(poll_seconds)
    else:
        _, auto_disc = execute_single_job(repo_dir, studio_root, owner_repo, gh_token)
        if auto_disc:
            print("[Auto-Save Compute Unit] Batch selesai 100%! Memutus runtime GPU L4 dalam 5 detik agar kuota Ultra hemat...")
            time.sleep(5)
            try:
                from google.colab import runtime  # type: ignore
                runtime.unassign()
            except Exception:
                pass
