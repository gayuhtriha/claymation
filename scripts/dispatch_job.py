#!/usr/bin/env python3
"""
Dispatcher & Auditor Otomatis GitHub Actions (`scripts/dispatch_job.py`):
1. Membaca & memvalidasi `production_spec.yaml`, `queue/topic_inbox.json`, dan `queue/continuity_ledger.json`.
2. Membersihkan topik yang sudah diproduksi di `recent_topics` agar tidak pernah terjadi duplikasi konten.
3. Mencetak tiket pemicu produksi baru ke `jobs/active_batch_job.yaml` yang langsung dieksekusi oleh Google Colab L4
   (baik dalam mode 1-Klik Auto-Run maupun mode Listener 24 Jam Colab Ultra!).
"""
import argparse
import json
import py_compile
import time
from pathlib import Path
import yaml


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--channels", default="all")
    ap.add_argument("--episodes-per-channel", type=int, default=3)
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

    # Validasi sintaks mesin utama
    py_compile.compile(str(repo_root / "pabrik_clay_v6_1.py"), doraise=True)

    ledger_p = repo_root / "queue/continuity_ledger.json"
    inbox_p = repo_root / "queue/topic_inbox.json"
    ledger = json.loads(ledger_p.read_text(encoding="utf-8"))
    inbox = json.loads(inbox_p.read_text(encoding="utf-8"))

    # Bersihkan antrean dari topik yang sudah masuk recent_topics
    cleaned_counts = {}
    for ch in spec["channels"]:
        slug = ch["slug"]
        seen = set(ledger.get(slug, {}).get("recent_topics", []))
        raw_q = inbox.get("queue", {}).get(slug, ["auto"])
        fresh_q = [t for t in raw_q if t == "auto" or t not in seen]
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
        "fresh_topics_available": cleaned_counts,
        "parameters": {
            "channels": args.channels,
            "episodes_per_channel": int(args.episodes_per_channel),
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
    print(f"[DISPATCH OK] Tiket produksi `{job_id}` siap dieksekusi Colab L4:", json.dumps(cleaned_counts))


if __name__ == "__main__":
    main()
