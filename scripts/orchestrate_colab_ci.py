#!/usr/bin/env python3
"""
Orkestrator GitHub Actions -> Google Colab GPU untuk Tahap C Wan 2.1 I2V (`scripts/orchestrate_colab_ci.py`):
- Otentikasi ADC 4-scope dengan auto-healer.
- Alokasi cepat (`L4` 30s -> `A100` 30s -> `T4` 95s) & pembersih sesi lama `clay-*`.
- Peluncur daemon latar belakang bebas hang `colab exec` (Issue #183) & pemantau murni GitHub Releases bebas `colab download` (Issue #140).
- Pemutus ganda `finally: colab stop` agar saldo Compute Units selalu kembali ke `0.00 CU/jam`.
"""
import base64
import importlib.resources
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

UA = "ClayStudio-Wan21-ColabOrchestrator/1.0"
DEFAULT_GCLOUD_CLIENT_ID = "764086051850-6qr4p6gpi6hn506pt8ejuq83di341hur.apps.googleusercontent.com"
DEFAULT_GCLOUD_CLIENT_SECRET = "d-FL95Q19q7MQmFpd7hHD0Ty"


def get_bundled_colab_oauth_client() -> tuple[str, str]:
    try:
        pkg_root = importlib.resources.files("colab_cli")
        for item in pkg_root.iterdir():
            if item.name.endswith(".json"):
                obj = json.loads(item.read_text(encoding="utf-8"))
                inst = obj.get("installed") or obj.get("web") or obj
                if inst.get("client_id") and inst.get("client_secret"):
                    return inst["client_id"], inst["client_secret"]
    except Exception:
        pass
    return DEFAULT_GCLOUD_CLIENT_ID, DEFAULT_GCLOUD_CLIENT_SECRET


def _heal_wrapped_json_strings(candidate: str) -> dict:
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        healed, in_str, esc = [], False, False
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
    start, end = s.find("{"), s.rfind("}")
    if start >= 0 and end > start:
        try:
            obj = _heal_wrapped_json_strings(s[start : end + 1])
            if isinstance(obj, dict) and ("refresh_token" in obj or obj.get("type") == "service_account"):
                obj.setdefault("type", "authorized_user")
                return obj
        except Exception:
            pass
    squashed = re.sub(r"\r?\n\s*", "", s)
    m_rt = re.search(r'"refresh_token"\s*:\s*"([^"]+)"', squashed)
    rt_val = m_rt.group(1).strip() if m_rt else (re.search(r"(1//[A-Za-z0-9_\-]{25,})", squashed).group(1) if re.search(r"(1//[A-Za-z0-9_\-]{25,})", squashed) else "")
    if rt_val:
        m_cid = re.search(r'"client_id"\s*:\s*"([^"]+)"', squashed)
        m_csec = re.search(r'"client_secret"\s*:\s*"([^"]+)"', squashed)
        def_cid, def_csec = get_bundled_colab_oauth_client()
        return {
            "account": "",
            "client_id": m_cid.group(1).strip() if m_cid else def_cid,
            "client_secret": m_csec.group(1).strip() if m_csec else def_csec,
            "refresh_token": rt_val,
            "type": "authorized_user",
        }
    raise ValueError("COLAB_ADC_JSON tidak memuat refresh_token Google Colab yang valid.")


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
        except Exception:
            if attempt == 3:
                raise
            time.sleep(3 * attempt)


def download_release_asset_bytes(asset_obj: dict, token: str) -> bytes:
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
        raise subprocess.CalledProcessError(res.returncode, cmd, output=res.stdout, stderr=res.stderr)
    return res


def main():
    repo_root = Path(__file__).resolve().parent.parent
    niche = (os.environ.get("TARGET_NICHE") or "kantor-plastisin").strip()
    ts_str = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    job_id = f"wan21-{niche}-{ts_str}"

    adc_obj = parse_and_heal_adc_json(os.environ["COLAB_ADC_JSON"])
    runner_tmp = Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir())
    runner_tmp.mkdir(parents=True, exist_ok=True)
    adc_path = runner_tmp / "colab_adc_credentials.json"
    fd = os.open(str(adc_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(adc_obj, f)

    colab_env = os.environ.copy()
    colab_env["GOOGLE_APPLICATION_CREDENTIALS"] = str(adc_path)
    colab_env["REQUEST_TIMEOUT"] = "60"

    owner_repo = os.environ["GITHUB_REPOSITORY"]
    gh_token = os.environ["GITHUB_TOKEN"]

    session_name = f"clay-{ts_str[-11:]}".lower().replace("_", "-")
    session_file = runner_tmp / "active_colab_session.txt"
    session_file.write_text(session_name, encoding="utf-8")

    sess_list_res = run_colab(["sessions"], colab_env, check=False, timeout_sec=45)
    sess_text = ((sess_list_res.stdout or "") + "\n" + (sess_list_res.stderr or ""))
    for m_old in sorted(set(re.findall(r"\b(clay-[a-z0-9\-]{5,})\b", sess_text))):
        if m_old != session_name:
            print(f"  [Cleanup Stale Session] Mematikan sesi lama `{m_old}`...", flush=True)
            run_colab(["stop", "-s", m_old], colab_env, check=False, timeout_sec=45)

    usage_res = run_colab(["usage"], colab_env, check=False, timeout_sec=45)
    if usage_res.stdout:
        print(usage_res.stdout.strip(), flush=True)
    if usage_res.returncode != 0:
        raise RuntimeError("Otentikasi `colab --auth=adc usage` gagal.")

    release_tag = f"stage-c-{job_id}"
    rel_obj = gh_api(
        "POST",
        f"https://api.github.com/repos/{owner_repo}/releases",
        gh_token,
        {
            "tag_name": release_tag,
            "name": f"Tahap C Wan 2.1 I2V Stop-Motion — {niche} ({ts_str})",
            "body": f"### Render Tahap C `Wan 2.1 I2V` Sedang Berjalan (`{job_id}`)\n- Niche: `{niche}` (6 klip `s01.mp4`..`s06.mp4`)\n",
            "draft": False,
            "prerelease": False,
        },
    )
    release_id = int(rel_obj["id"])
    release_html_url = rel_obj["html_url"]
    print(f"=== GitHub Release Siap: {release_html_url} (ID: {release_id}) ===", flush=True)

    gpu_plan = [("L4", 1, 32), ("A100", 1, 32), ("T4", 2, 95)]
    allocated_gpu = None
    try:
        for gpu_type, max_tries, alloc_timeout in gpu_plan:
            for attempt in range(1, max_tries + 1):
                print(f"=== Menyewa Google Colab `--gpu {gpu_type}` (Percobaan {attempt}/{max_tries}, Sesi: `{session_name}`) ===", flush=True)
                res_new = run_colab(["new", "-s", session_name, "--gpu", gpu_type], colab_env, check=False, timeout_sec=alloc_timeout)
                if res_new.returncode == 0:
                    allocated_gpu = gpu_type
                    break
                run_colab(["stop", "-s", session_name], colab_env, check=False, timeout_sec=35)
                time.sleep(4)
            if allocated_gpu:
                break

        if not allocated_gpu:
            raise RuntimeError("Tidak berhasil mendapatkan GPU Colab (L4/A100/T4).")

        job_env_local = runner_tmp / "clay_job_env.json"
        fd_e = os.open(str(job_env_local), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd_e, "w", encoding="utf-8") as f_env:
            json.dump(
                {
                    "GITHUB_TOKEN": gh_token,
                    "OWNER_REPO": owner_repo,
                    "RELEASE_ID": release_id,
                    "JOB_ID": job_id,
                    "NICHE": niche,
                },
                f_env,
            )

        run_colab(["upload", "-s", session_name, str(job_env_local), "/content/.clay_job_env.json"], colab_env, check=True, timeout_sec=60)
        job_env_local.unlink(missing_ok=True)
        run_colab(
            ["upload", "-s", session_name, str(repo_root / "scripts/wan21_stage_c_worker.py"), "/content/wan21_stage_c_worker.py"],
            colab_env,
            check=True,
            timeout_sec=60,
        )

        launcher_py = runner_tmp / "launch_daemon.py"
        launcher_py.write_text(
            "import os, subprocess, sys\n"
            "os.chmod('/content/.clay_job_env.json', 0o600)\n"
            "log_f = open('/content/worker.log', 'w', encoding='utf-8')\n"
            "p = subprocess.Popen([sys.executable, '-u', '/content/wan21_stage_c_worker.py'], stdout=log_f, stderr=subprocess.STDOUT, start_new_session=True, close_fds=True)\n"
            "open('/content/worker.pid', 'w').write(str(p.pid))\n"
            "print(f'[Daemon Launched] PID={p.pid} di GPU Colab')\n",
            encoding="utf-8",
        )
        launch_res = run_colab(["exec", "-s", session_name, "-f", str(launcher_py)], colab_env, check=True, timeout_sec=60)
        print(f"=== Worker Wan 2.1 I2V Aktif di GPU {allocated_gpu}: {(launch_res.stdout or '').strip()} ===", flush=True)

        keepalive_py = runner_tmp / "keepalive_ping.py"
        keepalive_py.write_text("import os; print('KEEPALIVE_OK', os.path.exists('/content/worker.pid'))\n", encoding="utf-8")

        seen_asset_ids: set[int] = set()
        printed_deliverables: set[str] = set()
        last_heartbeat_id = 0
        last_activity_ts = time.time()
        tick_no = 0

        while True:
            time.sleep(25)
            tick_no += 1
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
                    print(f"  [KLIP MENDARAT] {aname} ({round(aobj.get('size', 0)/(1024*1024), 2)} MB) -> {aobj.get('browser_download_url')}", flush=True)

            if "worker_heartbeat.json" in rel_assets:
                hb_asset = rel_assets["worker_heartbeat.json"]
                hb_id = int(hb_asset.get("id") or 0)
                if hb_id != last_heartbeat_id:
                    last_heartbeat_id = hb_id
                    last_activity_ts = time.time()
                    try:
                        hb_obj = json.loads(download_release_asset_bytes(hb_asset, gh_token).decode("utf-8"))
                        print(
                            f"  [Heartbeat +{int(hb_obj.get('elapsed_sec', 0))}s | {hb_obj.get('completed_count', 0)}/{hb_obj.get('total_planned', 0)} klip | {hb_obj.get('gpu_name')}] {hb_obj.get('stage', '')}",
                            flush=True,
                        )
                    except Exception:
                        pass

            if "worker_failed.json" in rel_assets:
                f_obj = json.loads(download_release_asset_bytes(rel_assets["worker_failed.json"], gh_token).decode("utf-8", errors="replace"))
                raise RuntimeError(f"Worker Colab gagal: {f_obj.get('error')}\n{f_obj.get('traceback', '')}")

            if "worker_summary.json" in rel_assets:
                summary = json.loads(download_release_asset_bytes(rel_assets["worker_summary.json"], gh_token).decode("utf-8"))
                md_lines = [
                    f"## Hasil Tahap C `Wan 2.1 I2V` Stop-Motion (`{job_id}`)",
                    f"- **GPU Colab**: `{summary.get('gpu_name')}` (`{summary.get('vram_gb')} GB VRAM`) — **Durasi**: `{summary.get('elapsed_minutes')} menit`",
                    f"- **Model**: `{summary.get('model')}`",
                    "",
                    "| Shot | Berkas Klip | Pose Unik | Durasi Target | Render (dtk) | Unduh |",
                    "| :---: | :--- | :---: | :---: | :---: | :--- |",
                ]
                for c in summary.get("clips", []):
                    md_lines.append(
                        f"| {c['id']} | `{c['clip_name']}` | {c['poses_generated']} | {c['target_dur_sec']}s | {c['render_sec']}s | [Unduh `{c['clip_name']}`]({c['download_url']}) |"
                    )
                gh_api("PATCH", f"https://api.github.com/repos/{owner_repo}/releases/{release_id}", gh_token, {"body": "\n".join(md_lines) + "\n"})
                print(f"=== [TAHAP C SELESAI] Seluruh {summary.get('total_clips')} klip Wan 2.1 I2V tersedia di {release_html_url} ===", flush=True)
                break

            if time.time() - last_activity_ts > 1500:
                raise RuntimeError("Timeout stall > 1500s pada sesi Colab.")

    finally:
        print(f"=== [TEARDOWN WAJIB] Mematikan sesi Colab `{session_name}` ===", flush=True)
        run_colab(["stop", "-s", session_name], colab_env, check=False, timeout_sec=45)
        adc_path.unlink(missing_ok=True)
        session_file.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
