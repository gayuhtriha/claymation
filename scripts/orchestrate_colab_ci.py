#!/usr/bin/env python3
"""
Orkestrator GitHub Actions -> Google Colab CLI Headless (`scripts/orchestrate_colab_ci.py`):
1. Membaca & memulihkan otomatis `COLAB_ADC_JSON` dari berbagai format salinan terminal Cloud Shell:
   - JSON penuh `{ ... }` (termasuk baris panjang yang terpotong terminal),
   - Potongan isi JSON yang tidak sengaja tersalin tanpa kurung kurawal `{` atau `}`,
   - Base64 JSON, maupun
   - Baris `refresh_token` (`1//...`) saja (otomatis dilengkapi dengan OAuth client publik bawaan `google-colab-cli` / `gcloud`),
   serta memberikan diagnostik bentuk (tanpa pernah mencetak isi rahasia) bila yang tersimpan ternyata path file atau kode sekali pakai.
2. Membuat GitHub Release `render-<job_id>` secara idempoten.
3. Menyewa VM GPU L4 (`colab --auth=adc new -s <session> --gpu L4`, fallback A100/T4).
4. Menjalankan `headless_colab_worker.py` sebagai daemon (`start_new_session=True`) dengan polling 20 detik anti-timeout.
5. Menarik balik ledger & ringkasan, memverifikasi MP4 di GitHub Releases, dan SELALU mematikan GPU (`colab stop`) di `finally`.
"""
import base64
import importlib.resources
import json
import mimetypes
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
import yaml

UA = "ClayStudio-ColabCLI-Orchestrator/6.1.2"
DEFAULT_GCLOUD_CLIENT_ID = "764086051850-6qr4p6gpi6hn506pt8ejuq83di341hur.apps.googleusercontent.com"
DEFAULT_GCLOUD_CLIENT_SECRET = "d-FL95Q19q7MQmFpd7hHD0Ty"


def get_bundled_colab_oauth_client() -> tuple[str, str]:
    try:
        pkg_root = importlib.resources.files("colab_cli")
        for item in pkg_root.iterdir():
            if item.name.endswith(".json"):
                obj = json.loads(item.read_text(encoding="utf-8"))
                inst = obj.get("installed") or obj.get("web") or obj
                cid = inst.get("client_id")
                csec = inst.get("client_secret")
                if cid and csec:
                    return cid, csec
    except Exception:
        pass
    return DEFAULT_GCLOUD_CLIENT_ID, DEFAULT_GCLOUD_CLIENT_SECRET


def _heal_wrapped_json_strings(candidate: str) -> dict:
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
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


def parse_and_heal_adc_json(raw_txt: str) -> dict:
    s = (raw_txt or "").strip()
    if not s:
        raise ValueError("Secret COLAB_ADC_JSON kosong!")

    compact = re.sub(r"\s+", "", s)
    if "{" not in s and "1//" not in s and len(compact) > 40:
        try:
            padded = compact + ("=" * ((4 - len(compact) % 4) % 4))
            decoded = base64.b64decode(padded, validate=False).decode("utf-8", errors="strict")
            if "{" in decoded or "refresh_token" in decoded or "1//" in decoded:
                s = decoded.strip()
        except Exception:
            pass

    start = s.find("{")
    end = s.rfind("}")
    if start >= 0 and end > start:
        try:
            obj = _heal_wrapped_json_strings(s[start : end + 1])
            if isinstance(obj, dict) and ("refresh_token" in obj or obj.get("type") == "service_account"):
                if "type" not in obj:
                    obj["type"] = "authorized_user"
                print("[ADC Parser] Format JSON utuh `{ ... }` berhasil dibaca.", flush=True)
                return obj
        except Exception:
            pass

    if '"refresh_token"' in s or '"client_id"' in s:
        body = s.strip().lstrip("{").rstrip("}").strip().rstrip(",")
        try:
            obj = _heal_wrapped_json_strings("{\n" + body + "\n}")
            if isinstance(obj, dict) and "refresh_token" in obj:
                def_cid, def_csec = get_bundled_colab_oauth_client()
                obj.setdefault("client_id", def_cid)
                obj.setdefault("client_secret", def_csec)
                obj.setdefault("type", "authorized_user")
                print("[ADC Auto-Healer] Potongan JSON tanpa kurung kurawal luar berhasil dipulihkan otomatis!", flush=True)
                return obj
        except Exception:
            pass

    squashed = re.sub(r"\r?\n\s*", "", s)
    m_rt = re.search(r'"refresh_token"\s*:\s*"([^"]+)"', squashed)
    if not m_rt:
        m_bare = re.search(r"(1//[A-Za-z0-9_\-]{25,})", squashed)
        rt_val = m_bare.group(1) if m_bare else ""
    else:
        rt_val = m_rt.group(1).strip()

    if rt_val:
        m_cid = re.search(r'"client_id"\s*:\s*"([^"]+)"', squashed)
        m_csec = re.search(r'"client_secret"\s*:\s*"([^"]+)"', squashed)
        def_cid, def_csec = get_bundled_colab_oauth_client()
        reconstructed = {
            "account": "",
            "client_id": m_cid.group(1).strip() if m_cid else def_cid,
            "client_secret": m_csec.group(1).strip() if m_csec else def_csec,
            "refresh_token": rt_val,
            "type": "authorized_user",
        }
        print("[ADC Auto-Healer] Kredensial ADC berhasil direkonstruksi otomatis dari refresh_token!", flush=True)
        return reconstructed

    pat_prefix = "ghp" + "_"
    diag = {
        "char_length": len(s),
        "line_count": len(s.splitlines()),
        "has_open_brace": "{" in s,
        "has_close_brace": "}" in s,
        "has_client_id_key": "client_id" in s,
        "has_refresh_token_key": "refresh_token" in s,
        "looks_like_filepath": ("/tmp/" in s or "application_default_credentials.json" in s),
        "looks_like_shell_command": (s.startswith("cat ") or "gcloud " in s),
        "looks_like_one_time_oauth_code_4_slash": bool(re.match(r"^4/[A-Za-z0-9_\-]+$", compact)),
        "looks_like_short_lived_ya29_access_token": compact.startswith("ya29."),
        "looks_like_gemini_api_key": compact.startswith("AIza"),
        "looks_like_github_pat": (compact.startswith(pat_prefix) or compact.startswith("github_pat_")),
    }
    hint = "Pastikan yang disimpan ke COLAB_ADC_JSON adalah OUTPUT JSON dari perintah `cat /tmp/.../application_default_credentials.json` (yang memuat `\"refresh_token\": \"1//...\"`)."
    if diag["looks_like_filepath"] or diag["looks_like_shell_command"]:
        hint = "Terdeteksi PATH FILE atau PERINTAH SHELL di dalam COLAB_ADC_JSON, bukan isi berkas JSON-nya! Jalankan `cat /tmp/.../application_default_credentials.json` di Cloud Shell lalu salin isi `{ ... }`-nya."
    elif diag["looks_like_one_time_oauth_code_4_slash"]:
        hint = "Terdeteksi KODE VERIFIKASI SEKALI PAKAI (`4/...`) di dalam COLAB_ADC_JSON, bukan berkas `application_default_credentials.json` hasil akhirnya!"
    elif diag["looks_like_gemini_api_key"]:
        hint = "Terdeteksi GEMINI_API_KEY (`AIza...`) tertukar masuk ke dalam secret COLAB_ADC_JSON!"
    elif diag["looks_like_github_pat"]:
        hint = "Terdeteksi GitHub Token tertukar masuk ke dalam secret COLAB_ADC_JSON!"

    raise ValueError(f"COLAB_ADC_JSON belum berisi refresh_token OAuth Google Colab. Diagnostik aman: {json.dumps(diag)} | Solusi: {hint}")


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
    res = subprocess.run(cmd, env=env, text=True, capture_output=capture, check=False)
    if check and res.returncode != 0:
        print(f"[colab ERROR exit={res.returncode}] cmd={' '.join(args)}", flush=True)
        if res.stdout:
            print(f"[colab stdout]:\n{res.stdout.strip()}", flush=True)
        if res.stderr:
            print(f"[colab stderr]:\n{res.stderr.strip()}", file=sys.stderr, flush=True)
        raise subprocess.CalledProcessError(res.returncode, cmd, output=res.stdout, stderr=res.stderr)
    return res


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

    # Bersihkan sesi `clay-*` lama bila masih ada yang aktif di server Colab
    sess_list_res = run_colab(["sessions"], colab_env, check=False)
    if sess_list_res.stdout:
        for m_old in re.findall(r"\[(clay-[a-z0-9\-]+)\]", sess_list_res.stdout):
            if m_old != session_name:
                print(f"  [Cleanup Stale Session] Mematikan sesi lama `{m_old}`...", flush=True)
                run_colab(["stop", "-s", m_old], colab_env, check=False)

    print("=== [1/6] Memeriksa Saldo Compute Units Akun Google Colab (`colab --auth=adc usage`) ===", flush=True)
    usage_res = run_colab(["usage"], colab_env, check=False)
    if usage_res.stdout:
        print(usage_res.stdout.strip(), flush=True)
    if usage_res.returncode != 0:
        if usage_res.stderr:
            print(usage_res.stderr.strip(), file=sys.stderr, flush=True)
        raise RuntimeError("Otentikasi `colab --auth=adc usage` gagal. Pastikan COLAB_ADC_JSON berasal dari login 4 scope `colaboratory` & `userinfo.email`.")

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
    print(f"=== [2/6] GitHub Release Siap: {release_html_url} (ID: {release_id}) ===", flush=True)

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
                combined_err = ((res_new.stdout or "") + " " + (res_new.stderr or "")).strip()
                print(f"  [Info] Gagal alokasi {gpu_type}: {combined_err[:280]}", flush=True)
                run_colab(["stop", "-s", session_name], colab_env, check=False)
                time.sleep(10)
            if allocated_gpu:
                break

        if not allocated_gpu:
            raise RuntimeError(f"Tidak berhasil mendapatkan GPU Colab ({gpu_order}). Cek saldo Compute Units atau batas sesi aktif.")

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
                err_txt = ((poll_res.stdout or "") + " " + (poll_res.stderr or "")).strip()
                print(f"  [Poll Retry {consecutive_poll_errors}/6] {err_txt[:180]}", flush=True)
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

        summary_local = runner_tmp / "worker_summary.json"
        run_colab(["download", "-s", session_name, "/content/clay_headless_studio/continuity_ledger.json", str(repo_root / "queue/continuity_ledger.json")], colab_env, check=True)
        run_colab(["download", "-s", session_name, "/content/clay_headless_studio/topic_inbox.json", str(repo_root / "queue/topic_inbox.json")], colab_env, check=True)
        run_colab(["download", "-s", session_name, "/content/worker_summary.json", str(summary_local)], colab_env, check=True)

        summary = json.loads(summary_local.read_text(encoding="utf-8"))
        for ep_item in summary.get("episodes", []):
            if not ep_item.get("mp4_download_url") and ep_item.get("mp4_remote_path"):
                fallback_mp4 = runner_tmp / ep_item["mp4_name"]
                dl_r = run_colab(["download", "-s", session_name, ep_item["mp4_remote_path"], str(fallback_mp4)], colab_env, check=False)
                if dl_r.returncode == 0 and fallback_mp4.exists():
                    ep_item["mp4_download_url"] = upload_release_file(owner_repo, release_id, gh_token, fallback_mp4)
                    fallback_mp4.unlink(missing_ok=True)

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
