#!/usr/bin/env python3
"""
Orkestrator GitHub Actions -> Google Colab CLI Headless (`scripts/orchestrate_colab_ci.py` — V6.1.6):
1. Memulihkan otomatis `COLAB_ADC_JSON` dari segala format salinan Cloud Shell (JSON utuh, tanpa kurung kurawal luar, Base64, atau refresh_token).
2. Membersihkan sesi `clay-*` lama di server Colab (mendukung output tabel Rich `google-colab-cli` maupun bracket `[clay-*]`).
3. Menyewa VM GPU (`L4` -> `A100` -> `T4`), mengunggah `.clay_job_env.json` (lengkap dengan `CUSTOM_TOPIC`, `TOPIC_INBOX`, `CONTINUITY_LEDGER` segar)
   dan `headless_colab_worker.py`, lalu meluncurkan daemon latar belakang (`start_new_session=True`).
4. Memantau progres 100% melalui **GitHub Releases API** (`GET /repos/{owner_repo}/releases/{release_id}` + unduh aset via `/releases/assets/{id}`
   `Accept: application/octet-stream` bebas cache CDN) — **0 ketergantungan pada `colab download`**, sehingga 100% kebal terhadap bug kedaluwarsa
   proxy token 20 menit (`google-colab-cli` Issue #140) maupun hang `colab exec` (`Issue #183`)!
5. Mengirim ping keepalive non-fatal (`timeout=20s`, `check=False`) setiap 60 detik agar kernel Colab tidak diputus idle, dilengkapi detektor stall,
   dan SELALU mematikan runtime GPU (`colab stop`) di blok `finally:`.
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

UA = "ClayStudio-ColabCLI-Orchestrator/6.1.6"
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

    for attempt in range(1, 4):
        try:
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            with urllib.request.urlopen(req, timeout=35) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as he:
            if he.code in (500, 502, 503, 504) and attempt < 3:
                time.sleep(3 * attempt)
                continue
            raise
        except (urllib.error.URLError, TimeoutError) as ne:
            if attempt < 3:
                time.sleep(3 * attempt)
                continue
            raise ne


def download_release_asset_bytes(asset_obj: dict, token: str) -> bytes:
    """Unduh isi aset langsung via endpoint API `/releases/assets/{id}` (`Accept: application/octet-stream`) agar 100% bebas cache CDN!"""
    api_asset_url = asset_obj.get("url") or asset_obj.get("browser_download_url")
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/octet-stream",
        "User-Agent": UA,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    for attempt in range(1, 4):
        try:
            req = urllib.request.Request(api_asset_url, headers=headers, method="GET")
            with urllib.request.urlopen(req, timeout=45) as resp:
                return resp.read()
        except Exception:
            if attempt == 3:
                raise
            time.sleep(2 * attempt)
    return b""


def run_colab(args: list, env: dict, check: bool = True, capture: bool = True, timeout_sec: int = 90) -> subprocess.CompletedProcess:
    cmd = ["colab", "--auth=adc"] + args
    try:
        res = subprocess.run(cmd, env=env, text=True, capture_output=capture, check=False, timeout=timeout_sec)
    except subprocess.TimeoutExpired as te:
        print(f"[colab TIMEOUT after {timeout_sec}s] Menghentikan proses CLI lokal: {' '.join(args)}", flush=True)
        if check:
            raise
        out_str = te.stdout.decode("utf-8", errors="replace") if isinstance(te.stdout, (bytes, bytearray)) else (te.stdout or "")
        err_str = te.stderr.decode("utf-8", errors="replace") if isinstance(te.stderr, (bytes, bytearray)) else (te.stderr or "")
        return subprocess.CompletedProcess(cmd, returncode=124, stdout=out_str, stderr=f"TimeoutExpired({timeout_sec}s) {err_str}".strip())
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
    runner_tmp.mkdir(parents=True, exist_ok=True)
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

    # Bersihkan seluruh sesi `clay-*` lama (cocok baik untuk tabel Rich `│ clay-... │` maupun `[clay-...]`)
    sess_list_res = run_colab(["sessions"], colab_env, check=False, timeout_sec=45)
    sess_text = ((sess_list_res.stdout or "") + "\n" + (sess_list_res.stderr or ""))
    for m_old in sorted(set(re.findall(r"\b(clay-[a-z0-9\-]{6,})\b", sess_text))):
        if m_old != session_name:
            print(f"  [Cleanup Stale Session] Mematikan sesi lama `{m_old}`...", flush=True)
            run_colab(["stop", "-s", m_old], colab_env, check=False, timeout_sec=45)

    print("=== [1/6] Memeriksa Saldo Compute Units Akun Google Colab (`colab --auth=adc usage`) ===", flush=True)
    usage_res = run_colab(["usage"], colab_env, check=False, timeout_sec=45)
    if usage_res.stdout:
        print(usage_res.stdout.strip(), flush=True)
    if usage_res.returncode != 0:
        if usage_res.stderr:
            print(usage_res.stderr.strip(), file=sys.stderr, flush=True)
        raise RuntimeError("Otentikasi `colab --auth=adc usage` gagal. Pastikan COLAB_ADC_JSON berasal dari login 4 scope `colaboratory` & `userinfo.email`.")

    release_tag = f"render-{job_id}"
    channels = params.get("channels", "all")
    eps = int(params.get("episodes_per_channel", 3))
    custom_topic = (job.get("custom_topic") or "").strip()
    rel_body_init = (
        f"### Produksi Headless Google Colab GPU Sedang Berjalan (`{job_id}`)\n"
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
                "name": f"ClayStudio Base-Skill V1.2 (Full HD 1080p) — {job_id}",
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
            max_tries = 2 if gpu_type == "T4" else 1
            alloc_timeout = 110 if gpu_type == "T4" else 70
            for attempt in range(1, max_tries + 1):
                print(f"=== [3/6] Menyewa Runtime Google Colab `--gpu {gpu_type}` (Percobaan {attempt}/{max_tries}, Sesi: `{session_name}`) ===", flush=True)
                res_new = run_colab(["new", "-s", session_name, "--gpu", gpu_type], colab_env, check=False, timeout_sec=alloc_timeout)
                if res_new.stdout:
                    print(res_new.stdout.strip(), flush=True)
                if res_new.returncode == 0:
                    allocated_gpu = gpu_type
                    break
                combined_err = ((res_new.stdout or "") + " " + (res_new.stderr or "")).strip()
                print(f"  [Info] Gagal alokasi {gpu_type}: {combined_err[:280]}", flush=True)
                run_colab(["stop", "-s", session_name], colab_env, check=False, timeout_sec=40)
                time.sleep(8)
            if allocated_gpu:
                break

        if not allocated_gpu:
            raise RuntimeError(f"Tidak berhasil mendapatkan GPU Colab ({gpu_order}). Cek saldo Compute Units atau batas sesi aktif.")

        ledger_now = json.loads((repo_root / "queue/continuity_ledger.json").read_text(encoding="utf-8"))
        inbox_now = json.loads((repo_root / "queue/topic_inbox.json").read_text(encoding="utf-8"))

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
                    "CUSTOM_TOPIC": custom_topic,
                    "EXPORT_SCALE": str(params.get("export_scale", "1")),
                    "CONCURRENCY": int(params.get("concurrency", 8)),
                    "CONTINUITY_LEDGER": ledger_now,
                    "TOPIC_INBOX": inbox_now,
                },
                f_env,
            )

        run_colab(["upload", "-s", session_name, str(job_env_local), "/content/.clay_job_env.json"], colab_env, check=True, timeout_sec=60)
        job_env_local.unlink(missing_ok=True)
        run_colab(
            ["upload", "-s", session_name, str(repo_root / "scripts/headless_colab_worker.py"), "/content/headless_colab_worker.py"],
            colab_env,
            check=True,
            timeout_sec=60,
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
        launch_res = run_colab(["exec", "-s", session_name, "-f", str(launcher_py)], colab_env, check=True, timeout_sec=60)
        print(f"=== [4/6] Worker Latar Belakang Berjalan di GPU {allocated_gpu}: {(launch_res.stdout or '').strip()} ===", flush=True)

        poll_interval = int(spec.get("headless_automation", {}).get("poll_interval_sec", 25))
        max_stall_sec = int(spec.get("headless_automation", {}).get("max_stall_sec", 1200))
        keepalive_py = runner_tmp / "keepalive_ping.py"
        keepalive_py.write_text("import os; print('KEEPALIVE_OK', os.path.exists('/content/worker.pid'))\n", encoding="utf-8")

        seen_asset_ids: set[int] = set()
        printed_deliverables: set[str] = set()
        last_heartbeat_id = 0
        last_printed_log_line = ""
        last_activity_ts = time.time()
        summary = None
        tick_no = 0

        while True:
            time.sleep(poll_interval)
            tick_no += 1

            # Non-fatal kernel keepalive setiap ~75 detik agar kernel Colab tidak dianggap idle (timeout 20s memutus Issue #183)
            if tick_no % 3 == 0:
                run_colab(["exec", "-s", session_name, "-f", str(keepalive_py)], colab_env, check=False, timeout_sec=20)

            rel_state = gh_api("GET", f"https://api.github.com/repos/{owner_repo}/releases/{release_id}", gh_token)
            rel_assets = {a["name"]: a for a in rel_state.get("assets", [])}

            for aname, aobj in sorted(rel_assets.items()):
                aid = int(aobj.get("id") or 0)
                if aid and aid not in seen_asset_ids:
                    seen_asset_ids.add(aid)
                    last_activity_ts = time.time()
                if aname not in ("worker_heartbeat.json",) and aname not in printed_deliverables:
                    printed_deliverables.add(aname)
                    print(
                        f"  [ASET MENDARAT DI RELEASE] {aname} ({round(aobj.get('size', 0)/(1024*1024), 2)} MB) -> {aobj.get('browser_download_url')}",
                        flush=True,
                    )

            if "worker_heartbeat.json" in rel_assets:
                hb_asset = rel_assets["worker_heartbeat.json"]
                hb_id = int(hb_asset.get("id") or 0)
                if hb_id != last_heartbeat_id:
                    last_heartbeat_id = hb_id
                    last_activity_ts = time.time()
                    try:
                        hb_obj = json.loads(download_release_asset_bytes(hb_asset, gh_token).decode("utf-8"))
                        tail = hb_obj.get("log_tail") or []
                        print(
                            f"  [Heartbeat +{int(hb_obj.get('elapsed_sec', 0))}s | {hb_obj.get('completed_count', 0)}/{hb_obj.get('total_planned', 0)} MP4] {hb_obj.get('stage', '')}",
                            flush=True,
                        )
                        if tail and tail[-1] != last_printed_log_line:
                            last_printed_log_line = tail[-1]
                            print(f"    [VM Log] {last_printed_log_line}", flush=True)
                    except Exception:
                        pass

            if "worker_failed.json" in rel_assets:
                f_bytes = download_release_asset_bytes(rel_assets["worker_failed.json"], gh_token)
                f_obj = json.loads(f_bytes.decode("utf-8", errors="replace"))
                raise RuntimeError(f"Worker Colab melaporkan error: {f_obj.get('error')}\n{f_obj.get('traceback', '')}")

            if "worker_summary.json" in rel_assets:
                print("=== [5/6] `worker_summary.json` Mendarat di GitHub Release! Batch Selesai 100%! ===", flush=True)
                s_bytes = download_release_asset_bytes(rel_assets["worker_summary.json"], gh_token)
                summary = json.loads(s_bytes.decode("utf-8"))
                if "continuity_ledger.json" in rel_assets:
                    (repo_root / "queue/continuity_ledger.json").write_bytes(
                        download_release_asset_bytes(rel_assets["continuity_ledger.json"], gh_token)
                    )
                if "topic_inbox.json" in rel_assets:
                    (repo_root / "queue/topic_inbox.json").write_bytes(
                        download_release_asset_bytes(rel_assets["topic_inbox.json"], gh_token)
                    )
                break

            stall_elapsed = time.time() - last_activity_ts
            if stall_elapsed > max_stall_sec:
                raise RuntimeError(
                    f"VM Colab tidak mengirim pembaruan heartbeat/aset selama {int(stall_elapsed)} detik (> {max_stall_sec} dtk). Menghentikan sesi agar hemat Compute Unit."
                )

        md_rows = [
            f"## Hasil Produksi Otomatis ClayStudio Base-Skill V1.2 Full HD (`{job_id}`)",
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
        stop_res = run_colab(["stop", "-s", session_name], colab_env, check=False, timeout_sec=45)
        if stop_res.stdout:
            print(stop_res.stdout.strip(), flush=True)
        usage_after = run_colab(["usage"], colab_env, check=False, timeout_sec=45)
        if usage_after.stdout:
            print(usage_after.stdout.strip(), flush=True)
        adc_path.unlink(missing_ok=True)
        session_file.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
