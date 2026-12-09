#!/usr/bin/env python3
"""
Orkestrator GitHub Actions -> Google Colab CLI Headless (`scripts/orchestrate_colab_ci.py`):
1. Membaca `COLAB_ADC_JSON` dari GitHub Secrets (dengan auto-healer bila salinan terminal Cloud Shell terpotong baris),
   menyimpannya di `$RUNNER_TEMP/colab_adc.json` (`chmod 600`), dan menyetel `REQUEST_TIMEOUT=60`.
2. Membuat GitHub Release `render-<job_id>` di repositori `claymation` sebagai tempat pendaratan `.mp4`.
3. Menyewa VM GPU L4 (`colab --auth=adc new -s <session> --gpu L4`, dengan fallback otomatis ke A100/T4 bila stok L4 Google sedang penuh).
4. Mengunggah `headless_colab_worker.py` dan menjalankannya sebagai daemon (`start_new_session=True`), lalu melakukan
   polling ringan setiap 20 detik (`< 1 detik` per panggilan `colab exec`) agar bebas putus WebSocket & bebas timeout 30 detik.
5. Menarik balik `continuity_ledger.json`, `topic_inbox.json`, & setiap `.mp4` cadangan lewat `colab --auth=adc download`,
   memperbarui halaman GitHub Release lengkap dengan tabel tautan unduh langsung, dan **SELALU mematikan GPU (`colab stop`)**
   di blok `finally` sehingga 0 Compute Unit terbuang!
"""
import json
import mimetypes
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
import yaml

UA = "ClayStudio-ColabCLI-Orchestrator/6.1"


def parse_and_heal_adc_json(raw_txt: str) -> dict:
    s = (raw_txt or "").strip()
    if not s:
        raise ValueError("Secret COLAB_ADC_JSON kosong!")
    start = s.find("{")
    end = s.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("Format COLAB_ADC_JSON tidak mengandung objek JSON `{ ... }` yang valid.")
    candidate = s[start : end + 1]
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        # Auto-heal bila terminal Cloud Shell membungkus baris panjang di tengah string token
        healed = []
        in_str = False
        esc = False
        for ch in candidate:
            if esc:
                healed.append(ch)
                esc = False
                continue
            if ch == "\\":
                healed.append(ch)
                esc = True
                continue
            if ch == '"':
                in_str = not in_str
                healed.append(ch)
                continue
            if in_str and ch in ("\r", "\n"):
                continue
            healed.append(ch)
        return json.loads("".join(healed))


def gh_api(method: str, url: str, token: str, payload: dict | None = None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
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


def upload_release_file(owner_repo: str, release_id: int, token: str, local_p: Path) -> str:
    if not local_p.exists():
        return ""
    name = local_p.name
    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    raw = local_p.read_bytes()
    up_url = f"https://uploads.github.com/repos/{owner_repo}/releases/{release_id}/assets?name={urllib.parse.quote(name)}"
    req = urllib.request.Request(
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
    with urllib.request.urlopen(req, timeout=180) as resp:
        return json.loads(resp.read().decode("utf-8")).get("browser_download_url", "")


def run_colab(args: list, env: dict, check: bool = True, capture: bool = True) -> subprocess.CompletedProcess:
    cmd = ["colab", "--auth=adc"] + args
    return subprocess.run(cmd, env=env, text=True, capture_output=capture, check=check)


def main():
    repo_root = Path(__file__).resolve().parent.parent
    spec = yaml.safe_load((repo_root / "production_spec.yaml").read_text(encoding="utf-8"))
    job = yaml.safe_load((repo_root / "jobs/active_batch_job.yaml").read_text(encoding="utf-8"))
    job_id = job["job_id"]
    params = job.get("parameters", {})

    raw_adc = os.environ.get("COLAB_ADC_JSON", "").strip()
    if not raw_adc:
        print("[SKIP HEADLESS] Secret `COLAB_ADC_JSON` belum terdeteksi; tiket YAML tetap siap dijalankan.", flush=True)
        return

    adc_obj = parse_and_heal_adc_json(raw_adc)
    if "refresh_token" not in adc_obj and adc_obj.get("type") != "service_account":
        raise RuntimeError("COLAB_ADC_JSON tidak memiliki `refresh_token` OAuth yang sah.")

    runner_tmp = Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir())
    adc_path = runner_tmp / "colab_adc_credentials.json"
    fd = os.open(str(adc_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(adc_obj, f)

    colab_env = os.environ.copy()
    colab_env["GOOGLE_APPLICATION_CREDENTIALS"] = str(adc_path)
    colab_env["REQUEST_TIMEOUT"] = str(spec.get("headless_automation", {}).get("request_timeout_sec", 60))

    owner_repo = os.environ["GITHUB_REPOSITORY"]
    gh_token = os.environ["GITHUB_TOKEN"]
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()

    session_name = f"clay-{job_id[-13:]}".lower().replace("_", "-")
    session_file = runner_tmp / "active_colab_session.txt"
    session_file.write_text(session_name, encoding="utf-8")

    # 1. Cek saldo Compute Units Colab
    print("=== [1/6] Memeriksa Saldo Compute Units Akun Google Colab (`colab --auth=adc usage`) ===", flush=True)
    usage_res = run_colab(["usage"], colab_env, check=False)
    if usage_res.stdout:
        print(usage_res.stdout.strip(), flush=True)
    if usage_res.returncode != 0:
        print(usage_res.stderr or "", file=sys.stderr, flush=True)
        raise RuntimeError("Otentikasi `colab --auth=adc usage` gagal. Pastikan COLAB_ADC_JSON memiliki scope `colaboratory` dan `userinfo.email`.")

    # 2. Siapkan GitHub Release lebih dulu agar setiap MP4 bisa langsung di-stream begitu selesai render
    release_tag = f"render-{job_id}"
    channels = params.get("channels", "all")
    eps = int(params.get("episodes_per_channel", 3))
    rel_body_init = (
        f"### Produksi Headless Google Colab L4 Sedang Berjalan (`{job_id}`)\n"
        f"- **Target**: `{channels}` ({eps} video/niche, Full HD `1080x1920`, `12 fps` kadens `3:2`, 0 overlay)\n"
        f"- Setiap berkas `.mp4` otomatis muncul di bawah ini begitu masing-masing episode selesai dirender di GPU Colab.\n"
    )
    try:
        rel_obj = gh_api(
            "POST",
            f"https://api.github.com/repos/{owner_repo}/releases",
            gh_token,
            {
                "tag_name": release_tag,
                "name": f"ClayStudio V6.1 (12fps FHD) — {job_id}",
                "body": rel_body_init,
                "draft": False,
                "prerelease": False,
            },
        )
    except urllib.error.HTTPError as e:
        if e.code == 422:
            rel_obj = gh_api("GET", f"https://api.github.com/repos/{owner_repo}/releases/tags/{release_tag}", gh_token)
        else:
            raise
    release_id = int(rel_obj["id"])
    release_html_url = rel_obj["html_url"]
    print(f"=== [2/6] GitHub Release Dibuat: {release_html_url} (ID: {release_id}) ===", flush=True)

    # 3. Sewa VM GPU (prioritas L4, fallback A100 / T4 bila stok L4 regional penuh)
    gpu_order = [spec.get("headless_automation", {}).get("preferred_gpu", "L4")] + list(
        spec.get("headless_automation", {}).get("fallback_gpus", ["A100", "T4"])
    )
    allocated_gpu = None
    try:
        for gpu_type in gpu_order:
            for attempt in range(1, 3):
                print(f"=== [3/6] Menyewa Runtime Google Colab `--gpu {gpu_type}` (Percobaan {attempt}/2, Sesi: `{session_name}`) ===", flush=True)
                res_new = run_colab(["new", "-s", session_name, "--gpu", gpu_type], colab_env, check=False)
                if res_new.stdout:
                    print(res_new.stdout.strip(), flush=True)
                if res_new.returncode == 0:
                    allocated_gpu = gpu_type
                    break
                print(f"  [Info] Gagal alokasi {gpu_type}: {(res_new.stderr or '').strip()[:220]}", flush=True)
                run_colab(["stop", "-s", session_name], colab_env, check=False)
                time.sleep(10)
            if allocated_gpu:
                break

        if not allocated_gpu:
            raise RuntimeError(f"Tidak berhasil mendapatkan GPU Colab ({gpu_order}). Cek saldo Compute Units atau ketersediaan GPU.")

        # 4. Unggah konfigurasi rahasia (0600, sekali baca langsung dihapus) & skrip worker ke VM
        job_env_local = runner_tmp / "clay_job_env.json"
        fd_e = os.open(str(job_env_local), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd_e, "w", encoding="utf-8") as f_env:
            json.dump(
                {
                    "GEMINI_API_KEY": gemini_key,
                    "GITHUB_TOKEN": gh_token,
                    "OWNER_REPO": owner_repo,
                    "RELEASE_ID": release_id,
                    "JOB_ID": job_id,
                    "CHANNELS": channels,
                    "EPISODES_PER_CHANNEL": eps,
                    "EXPORT_SCALE": str(params.get("export_scale", "1")),
                    "CONCURRENCY": int(params.get("concurrency", 8)),
                },
                f_env,
            )

        run_colab(["upload", "-s", session_name, str(job_env_local), "/content/.clay_job_env.json"], colab_env, check=True)
        job_env_local.unlink(missing_ok=True)
        run_colab(
            ["upload", "-s", session_name, str(repo_root / "scripts/headless_colab_worker.py"), "/content/headless_colab_worker.py"],
            colab_env,
            check=True,
        )

        launcher_py = runner_tmp / "launch_daemon.py"
        launcher_py.write_text(
            "import os, subprocess, sys\n"
            "os.chmod('/content/.clay_job_env.json', 0o600)\n"
            "log_f = open('/content/worker.log', 'w', encoding='utf-8')\n"
            "p = subprocess.Popen([sys.executable, '-u', '/content/headless_colab_worker.py'], stdout=log_f, stderr=subprocess.STDOUT, start_new_session=True, close_fds=True)\n"
            "open('/content/worker.pid', 'w').write(str(p.pid))\n"
            "print(f'[Daemon Launched] PID={p.pid} di VM Colab GPU')\n",
            encoding="utf-8",
        )
        launch_res = run_colab(["exec", "-s", session_name, "-f", str(launcher_py)], colab_env, check=True)
        print(f"=== [4/6] Worker Latar Belakang Berjalan di GPU {allocated_gpu}: {(launch_res.stdout or '').strip()} ===", flush=True)

        # 5. Polling ringan setiap 20 detik (anti-putus WebSocket & live log streaming)
        poller_py = runner_tmp / "poll_daemon.py"
        offset = 0
        consecutive_poll_errors = 0
        poll_interval = int(spec.get("headless_automation", {}).get("poll_interval_sec", 20))

        while True:
            time.sleep(poll_interval)
            poller_py.write_text(
                "import json, os\n"
                f"off = {offset}\n"
                "chunk = ''\n"
                "if os.path.exists('/content/worker.log'):\n"
                "    with open('/content/worker.log', 'rb') as f:\n"
                "        f.seek(off)\n"
                "        data = f.read(65536)\n"
                "        off += len(data)\n"
                "        chunk = data.decode('utf-8', errors='replace')\n"
                "st = {}\n"
                "if os.path.exists('/content/worker_status.json'):\n"
                "    try:\n"
                "        st = json.loads(open('/content/worker_status.json', encoding='utf-8').read())\n"
                "    except Exception:\n"
                "        st = {}\n"
                "pid_alive = True\n"
                "if os.path.exists('/content/worker.pid'):\n"
                "    try:\n"
                "        os.kill(int(open('/content/worker.pid').read().strip()), 0)\n"
                "    except OSError:\n"
                "        pid_alive = False\n"
                "print('POLL_JSON:' + json.dumps({'offset': off, 'chunk': chunk, 'status': st, 'pid_alive': pid_alive}))\n",
                encoding="utf-8",
            )
            poll_res = run_colab(["exec", "-s", session_name, "-f", str(poller_py)], colab_env, check=False)
            if poll_res.returncode != 0:
                consecutive_poll_errors += 1
                print(f"  [Poll Retry {consecutive_poll_errors}/6] {(poll_res.stderr or '').strip()[:160]}", flush=True)
                if consecutive_poll_errors >= 6:
                    raise RuntimeError("Koneksi ke sesi Colab GPU terputus 6 kali berturut-turut.")
                continue

            consecutive_poll_errors = 0
            marker_line = ""
            for ln in (poll_res.stdout or "").splitlines():
                if ln.startswith("POLL_JSON:"):
                    marker_line = ln[len("POLL_JSON:") :]
            if not marker_line:
                continue

            pdata = json.loads(marker_line)
            offset = int(pdata.get("offset", offset))
            if pdata.get("chunk"):
                sys.stdout.write(pdata["chunk"])
                if not pdata["chunk"].endswith("\n"):
                    sys.stdout.write("\n")
                sys.stdout.flush()

            st = pdata.get("status") or {}
            state = st.get("state", "RUNNING")
            if state == "COMPLETED":
                print("=== [5/6] Worker Colab Melaporkan COMPLETED! Menarik Ledger & Ringkasan... ===", flush=True)
                break
            if state == "FAILED":
                raise RuntimeError(f"Produksi di VM Colab gagal: {st.get('message')}")
            if not pdata.get("pid_alive") and state != "COMPLETED":
                raise RuntimeError("Proses worker di VM Colab berhenti tak terduga sebelum COMPLETED.")

        # Tarik ledger, inbox, & summary terbaru dari VM sebelum VM dimatikan
        summary_local = runner_tmp / "worker_summary.json"
        run_colab(["download", "-s", session_name, "/content/clay_headless_studio/continuity_ledger.json", str(repo_root / "queue/continuity_ledger.json")], colab_env, check=True)
        run_colab(["download", "-s", session_name, "/content/clay_headless_studio/topic_inbox.json", str(repo_root / "queue/topic_inbox.json")], colab_env, check=True)
        run_colab(["download", "-s", session_name, "/content/worker_summary.json", str(summary_local)], colab_env, check=True)

        summary = json.loads(summary_local.read_text(encoding="utf-8"))
        # Cadangan: bila ada MP4 yang belum punya download_url, tarik via `colab download` & unggah ke Release
        for ep_item in summary.get("episodes", []):
            if not ep_item.get("mp4_download_url") and ep_item.get("mp4_remote_path"):
                fallback_mp4 = runner_tmp / ep_item["mp4_name"]
                dl_r = run_colab(["download", "-s", session_name, ep_item["mp4_remote_path"], str(fallback_mp4)], colab_env, check=False)
                if dl_r.returncode == 0 and fallback_mp4.exists():
                    ep_item["mp4_download_url"] = upload_release_file(owner_repo, release_id, gh_token, fallback_mp4)
                    fallback_mp4.unlink(missing_ok=True)

        # Susun catatan Release rapi dengan tabel tautan MP4
        md_rows = [
            f"## Hasil Produksi Otomatis ClayStudio V6.1 (`{job_id}`)",
            f"- **GPU Colab**: `{summary.get('gpu_name')}` (`{summary.get('vram_gb')} GB VRAM`) — **Durasi Total**: `{summary.get('elapsed_minutes')} menit`",
            f"- **Spesifikasi**: Full HD `1080x1920`, Stop-Motion `12 fps` (`3:2 pulldown`), `0` Teks/Stiker di Layar",
            "",
            "| # | Niche | Judul Episode | Shot (12fps) | QA Naskah | Isu Visual | Unduh MP4 |",
            "| :--- | :--- | :--- | :---: | :---: | :---: | :--- |",
        ]
        for idx, ep_item in enumerate(summary.get("episodes", []), 1):
            dl_link = f"[Unduh `{ep_item['mp4_name']}`]({ep_item['mp4_download_url']})" if ep_item.get("mp4_download_url") else ep_item["mp4_name"]
            md_rows.append(
                f"| {idx} | `{ep_item['channel']}` | {ep_item['title']} | {ep_item['shot_count']} | {ep_item['script_score']}/100 | {ep_item['visual_issues']} | {dl_link} |"
            )

        gh_api(
            "PATCH",
            f"https://api.github.com/repos/{owner_repo}/releases/{release_id}",
            gh_token,
            {"body": "\n".join(md_rows) + "\n"},
        )

        done_yaml = repo_root / "jobs/last_completed_job.yaml"
        done_yaml.write_text(
            yaml.safe_dump(
                {
                    "job_id": job_id,
                    "completed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "status": "COMPLETED_ON_GITHUB_RELEASES",
                    "release_tag": release_tag,
                    "release_url": release_html_url,
                    "gpu_used": summary.get("gpu_name"),
                    "elapsed_minutes": summary.get("elapsed_minutes"),
                    "total_videos": summary.get("total_videos"),
                },
                sort_keys=False,
                allow_unicode=True,
            ),
            encoding="utf-8",
        )
        print(f"=== [SELESAI PENUH] {summary.get('total_videos')} Video MP4 Tersedia di: {release_html_url} ===", flush=True)

    finally:
        print(f"=== [6/6 TEARDOWN WAJIB] Mematikan Runtime Colab `{session_name}` (`colab --auth=adc stop`) ===", flush=True)
        stop_res = run_colab(["stop", "-s", session_name], colab_env, check=False)
        if stop_res.stdout:
            print(stop_res.stdout.strip(), flush=True)
        usage_after = run_colab(["usage"], colab_env, check=False)
        if usage_after.stdout:
            print(usage_after.stdout.strip(), flush=True)
        adc_path.unlink(missing_ok=True)
        session_file.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
