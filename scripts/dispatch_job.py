#!/usr/bin/env python3
import argparse
import json
import time
from pathlib import Path
import yaml


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--channels", default="all")
    ap.add_argument("--episodes-per-channel", default="1")
    ap.add_argument("--custom-topic", default="")
    ap.add_argument("--trigger-source", default="workflow_dispatch")
    args = ap.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    spec = yaml.safe_load((repo_root / "production_spec.yaml").read_text(encoding="utf-8"))
    all_slugs = [c["slug"] for c in spec["channels"]]
    ch_arg = (args.channels or "all").strip()
    target_slugs = all_slugs if ch_arg == "all" else [s.strip() for s in ch_arg.split(",") if s.strip() in all_slugs]
    if not target_slugs:
        raise ValueError(f"Channel tidak valid: {ch_arg}")
    eps = int(args.episodes_per_channel or 1)
    custom_topic = (args.custom_topic or "").strip()

    ledger = json.loads((repo_root / "queue/continuity_ledger.json").read_text(encoding="utf-8"))
    inbox = json.loads((repo_root / "queue/topic_inbox.json").read_text(encoding="utf-8"))
    for slug in all_slugs:
        seen = set(ledger.get(slug, {}).get("recent_topics", []))
        fresh_q = [t for t in inbox.get("queue", {}).get(slug, ["auto"]) if t == "auto" or t not in seen]
        if custom_topic and slug in target_slugs:
            fresh_q = [custom_topic] + [t for t in fresh_q if t != custom_topic]
        if "auto" not in fresh_q:
            fresh_q.append("auto")
        inbox.setdefault("queue", {})[slug] = fresh_q
    inbox["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    (repo_root / "queue/topic_inbox.json").write_text(json.dumps(inbox, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    job_id = f"clay-fhd-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}"
    payload = {
        "job_id": job_id,
        "triggered_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "triggered_by": args.trigger_source,
        "status": "READY_FOR_COLAB_L4",
        "custom_topic": custom_topic,
        "parameters": {
            "channels": "all" if ch_arg == "all" else ",".join(target_slugs),
            "episodes_per_channel": eps,
            "export_scale": "1",
            "resolution": "1080x1920",
        },
    }
    (repo_root / "jobs/active_batch_job.yaml").write_text(yaml.safe_dump(payload, sort_keys=False, allow_unicode=True), encoding="utf-8")
    print(f"[DISPATCH OK] `{job_id}` -> channels={payload['parameters']['channels']} ({eps} ep/niche, Full HD 1080x1920)", flush=True)


if __name__ == "__main__":
    main()
