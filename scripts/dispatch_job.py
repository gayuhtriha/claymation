#!/usr/bin/env python3
import argparse
import time
from pathlib import Path
import yaml


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--topic", default="")
    ap.add_argument("--voice-name", default="Aoede")
    ap.add_argument("--trigger-source", default="workflow_dispatch")
    args = ap.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    spec = yaml.safe_load((repo_root / "production_spec.yaml").read_text(encoding="utf-8"))
    topic = (args.topic or spec["default_job"]["topic"]).strip()
    voice_name = (args.voice_name or spec["default_job"].get("voice_name", "Aoede")).strip()

    job_id = f"clay-base-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}"
    payload = {
        "job_id": job_id,
        "triggered_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "triggered_by": args.trigger_source,
        "status": "READY_FOR_COLAB_L4",
        "parameters": {
            "topic": topic,
            "voice_name": voice_name,
            "export_scale": "4/3",
        },
    }
    (repo_root / "jobs/active_batch_job.yaml").write_text(yaml.safe_dump(payload, sort_keys=False, allow_unicode=True), encoding="utf-8")
    print(f"[DISPATCH OK] `{job_id}` -> Topik: {topic} (Voice: {voice_name})", flush=True)


if __name__ == "__main__":
    main()
