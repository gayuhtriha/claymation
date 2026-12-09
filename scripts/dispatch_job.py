#!/usr/bin/env python3
"""
Dispatcher & Auditor Otomatis GitHub Actions (`scripts/dispatch_job.py`):
1. Membaca & memvalidasi `production_spec.yaml`, `queue/topic_inbox.json`, `queue/continuity_ledger.json`,
   serta opsional `jobs/custom_brief.yaml` (bila ada brief/skrip baru yang dikirim lewat chat).
2. Membersihkan topik yang sudah diproduksi di `recent_topics` agar bebas duplikasi,
   dan menyisipkan `custom_topic` di urutan teratas bila diminta.
3. Mencetak tiket pemicu produksi baru ke `jobs/active_batch_job.yaml` untuk dieksekusi otomatis
   oleh `scripts/orchestrate_colab_ci.py` menggunakan `google-colab-cli` (`--auth=adc --gpu L4`).
"""
import argparse
import json
import py_compile
import time
from pathlib import Path
import yaml


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--channels", default="")
    ap.add_argument("--episodes-per-channel", default="")
    ap.add_argument("--custom-topic", default="")
    ap.add_argument("--export-scale", default="1")
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--auto-disconnect", default="true")
    ap.add_argument("--trigger-source", default="github_actions")
    args = ap.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    spec_path = repo_root / "production_spec.yaml"
    spec = yaml.safe_load(spec_path.read_text(encoding="utf-8"))

    assert spec["render_spec"]["stop_motion_fps"] == 12, "Wajib 12 fps sejati!"
    assert spec["render_spec"]["export_scale"] == "1", "Wajib Full HD 1080x1920!"
    assert spec["render_spec"]["screen_overlays"] is False, "Wajib tanpa overlay teks/stiker!"

    py_compile.compile(str(repo_root / "pabrik_clay_v6_1.py"), doraise=True)

    # Cek apakah pemicu berasal dari push `jobs/custom_brief.yaml`
    brief_file = repo_root / "jobs/custom_brief.yaml"
    brief_data = {}
    if args.trigger_source == "push" and brief_file.exists():
        brief_data = yaml.safe_load(brief_file.read_text(encoding="utf-8")) or {}

    channels = (args.channels or brief_data.get("channels") or spec["batch_default"]["channels"]).strip()
    eps_raw = args.episodes_per_channel or brief_data.get("episodes_per_channel") or spec["batch_default"]["episodes_per_channel"]
    eps = int(eps_raw)
    custom_topic = (args.custom_topic or brief_data.get("custom_topic") or "").strip()

    ledger_p = repo_root / "queue/continuity_ledger.json"
    inbox_p = repo_root / "queue/topic_inbox.json"
    ledger = json.loads(ledger_p.read_text(encoding="utf-8"))
    inbox = json.loads(inbox_p.read_text(encoding="utf-8"))

    all_slugs = [ch["slug"] for ch in spec["channels"]]
    target_slugs = all_slugs if channels == "all" else [s.strip() for s in channels.split(",") if s.strip() in all_slugs]
    if not target_slugs:
        raise ValueError(f"Channel tidak valid: {channels}. Pilihan: {all_slugs}")

    cleaned_counts = {}
    for slug in all_slugs:
        seen = set(ledger.get(slug, {}).get("recent_topics", []))
        raw_q = inbox.get("queue", {}).get(slug, ["auto"])
        fresh_q = [t for t in raw_q if t == "auto" or t not in seen]
        if custom_topic and slug in target_slugs:
            fresh_q = [custom_topic] + [t for t in fresh_q if t != custom_topic]
        if "auto" not in fresh_q:
            fresh_q.append("auto")
        inbox["queue"][slug] = fresh_q
        cleaned_counts[slug] = len([t for t in fresh_q if t != "auto"])

    inbox["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    inbox_p.write_text(json.dumps(inbox, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    ts_id = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    job_id = f"clay-v61-{ts_id}"
    job_payload = {
        "job_id": job_id,
        "triggered_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "triggered_by": args.trigger_source,
        "status": "READY_FOR_COLAB_L4",
        "spec_ref": "production_spec.yaml",
        "custom_topic": custom_topic,
        "fresh_topics_available": cleaned_counts,
        "parameters": {
            "channels": ",".join(target_slugs) if channels != "all" else "all",
            "episodes_per_channel": eps,
            "export_scale": str(args.export_scale),
            "resolution": "1080x1920" if str(args.export_scale) == "1" else "1440x2560",
            "stop_motion_fps": 12,
            "concurrency": int(args.concurrency),
            "auto_disconnect_on_complete": str(args.auto_disconnect).lower() == "true",
        },
    }

    job_file = repo_root / "jobs/active_batch_job.yaml"
    job_file.parent.mkdir(parents=True, exist_ok=True)
    job_file.write_text(yaml.safe_dump(job_payload, sort_keys=False, allow_unicode=True), encoding="utf-8")
    print(f"[DISPATCH OK] Tiket produksi `{job_id}` siap dieksekusi Headless Colab L4:", json.dumps(cleaned_counts))


if __name__ == "__main__":
    main()
