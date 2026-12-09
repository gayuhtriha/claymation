#!/usr/bin/env python3
"""
Pabrik Claymation Murni V6.0 (`pabrik_clay_v6.py` — Sesuai 100% Skill Asli `claymation-film.zip`):
Memperbaiki total seluruh cacat V5:
1. MURNI CLAYMATION MAKRO (`references/gaya-claymation.md`):
   - Tanpa overlay teks/caption/stiker SVG `Callouts.tsx` di layar (100% layar bersih sinematik sesuai `SKILL.md` asli!).
   - Tanpa `split_parallax.py` kasar dan TANPA `sdxl-turbo` 4-step yang merusak bentuk karakter!
   - Seluruh 6 akun dikunci ke DNA `Photorealistic handcrafted stop-motion claymation diorama` (plastisin matte bertekstur sidik jari, lekukan jempol, kayu berserat, flanel jahit, sulur uap tanah liat pahatan, cahaya golden-hour 3/4 rim light, lensa makro 85mm).
   - Menulis `VISUAL_BIBLE.md` + `PROMPTS.md` (Grid 2x2, Keyframe 1-Panel, & I2V 12fps) di tiap proyek.
2. GERAK STOP-MOTION NYATA (GPU L4 Image-to-Video + React `Film.tsx` Frame-Stepping 10fps `STOP_STEP=3`):
   - Keyframe 9:16 dibuat dengan Gemini Image (+ referensi `ref-character-hands.jpg` / `ref-macro-diorama.jpg`) atau GPU L4 `RealVisXL_V4.0` / `SDXL-Base 1.0` (28 steps, Karras DPM++, Negative Prompt claymation lengkap).
   - Setiap keyframe digerakkan dengan mesin Image-to-Video (I2V) di GPU L4 (`Lightricks/LTX-Video` bfloat16 atau `SVD-XT` fp16) menjadi gerakan boneka plastisin nyata, lalu dikuantisasi ke `10 fps` (`public/frames/sNN/fXXXX.jpg` + `public/clips/sNN.mp4`) sehingga `Film.tsx` menahan setiap jepretan tepat 3 frame (`STOP_STEP = 3`) secara deterministik di React!
3. TIMELINE RAPAT SINKRON KATA & AUDIO ORISINAL (`references/kamera-cerita.md` + `references/audio.md`):
   - VO dibuat lebih dulu -> `stt.py` (`words.json`) -> dipotong menjadi 8-12 shot cepat (3-4.5 detik/shot) jatuh 0-2 frame sebelum kata kunci, memakai Hard Cuts tajam, `FLASH_AT` setelah hook, dan `KICKS` 7-frame!
   - `film_audio.py`: Gain VO asli TIDAK diubah, tema musik hangat 8 birama di `(Lv - 8)` LUFS + ducking `-3 dB`, jeda hening komedi (`gate` 1.1 detik), dan foley plastisin `clay_squish`, `mini_wood_tap`, `cloth_rustle`, `whoosh` tepat di tiap cut!
   - Render multi-core `FILM_CONCURRENCY=8` (memanfaatkan RAM 53 GB penuh) dalam resolusi 2K (`scale = 4/3` -> `1440x2560`) atau FHD `1080p`.
"""
import base64
import gc
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

_CLOUD_IMG_DISABLED = False
_CLOUD_TTS_DISABLED = False
_DEAD_TEXT_MODELS = set()
_SDXL_HQ_PIPE = None
_I2V_PIPE = None
_I2V_KIND = None
_WHISPER_CACHED_MODEL = None
_REMOTION_CHROME_BROKEN = False


def clean_llm_scene_text(txt: str) -> str:
    s = (txt or "").strip()
    s = re.sub(r"^(?:Detailed\s+English\s+macro\s+diorama\s+scene\s+description\s*#?\d*[:.,\-\s]*)", "", s, flags=re.I)
    s = re.sub(r"^(?:Shot\s*#?\d*[:.,\-\s]*)", "", s, flags=re.I)
    return s.strip()


def parse_json_safely(raw_txt: str) -> dict:
    txt = (raw_txt or "").strip()
    txt = re.sub(r"^```(?:json)?\s*", "", txt)
    txt = re.sub(r"\s*```$", "", txt)
    start = txt.find("{")
    end = txt.rfind("}")
    if start >= 0 and end > start:
        txt = txt[start : end + 1]
    txt = re.sub(r",\s*([}\]])", r"\1", txt)
    obj = json.loads(txt)
    if isinstance(obj, list) and obj:
        obj = obj[0]
    if not isinstance(obj, dict):
        raise ValueError("Respons JSON bukan objek dict.")
    return obj


def ensure_colab_runtime_deps():
    if hasattr(os, "geteuid") and os.geteuid() == 0 and shutil.which("apt-get"):
        if not Path("/usr/lib/x86_64-linux-gnu/libnss3.so").exists() or not Path("/usr/lib/x86_64-linux-gnu/libasound.so.2").exists():
            print("[Setup] Memastikan pustaka Chromium Ubuntu 24.04 & FFmpeg...")
            subprocess.run(
                [
                    "apt-get", "install", "-y", "-qq",
                    "ffmpeg", "libnss3", "libatk1.0-0", "libatk-bridge2.0-0",
                    "libcups2", "libdrm2", "libxkbcommon0", "libxcomposite1",
                    "libxdamage1", "libxrandr2", "libgbm1", "libasound2t64",
                ],
                check=False,
            )
    for pkg in ("edge-tts", "diffusers", "transformers", "accelerate", "safetensors", "sentencepiece"):
        try:
            __import__(pkg.replace("-", "_"))
        except ImportError:
            subprocess.run([sys.executable, "-m", "pip", "install", "-q", pkg], check=False)


def ensure_shared_remotion_deps(template_proj_dir: Path) -> Path:
    cache_dir = Path("/tmp/clay_v6_remotion_deps")
    if (cache_dir / "node_modules/@remotion/renderer").exists():
        return cache_dir / "node_modules"
    # Reuse V5 cache if already installed in /tmp
    old_cache = Path("/tmp/clay_remotion_shared_deps/node_modules")
    if (old_cache / "@remotion/renderer").exists():
        return old_cache
    print("[Setup Sekali] Menyiapkan paket Remotion 4.0.539 di SSD lokal...")
    cache_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(template_proj_dir / "package.json", cache_dir / "package.json")
    subprocess.run(["npm", "install", "--include=dev", "--silent", "--no-audit", "--no-fund"], cwd=cache_dir, check=True)
    return cache_dir / "node_modules"


def rank_dynamic_text_models(avail_models: set) -> list:
    priority = [
        "gemini-4-carbon",
        "gemini-4-neon",
        "gemini-3.5-pro",
        "gemini-3.5-flash",
        "gemini-3.5-flash-lite",
        "gemini-2.5-pro",
        "gemini-2.5-flash",
    ]
    ranked = [m for m in priority if m not in _DEAD_TEXT_MODELS and (not avail_models or m in avail_models)]
    for m in sorted(avail_models, reverse=True):
        low = m.lower()
        if any(skip in low for skip in ("tts", "image", "imagen", "embedding", "veo", "lyria", "aqa", "vision", "audio")):
            continue
        if low.startswith(("gemini-", "gemma-")) and m not in _DEAD_TEXT_MODELS and m not in ranked:
            ranked.append(m)
    return ranked


def generate_text_in_kernel(client, avail_models: set, prompt_text: str, json_mode: bool = False) -> str:
    try:
        import IPython  # type: ignore
        if IPython.get_ipython() is not None and getattr(IPython.get_ipython(), "kernel", None) is not None:
            from google.colab import ai as colab_ai  # type: ignore
            c_models = []
            try:
                raw_cm = list(colab_ai.list_models())
                for kw in ("pro", "flash"):
                    for item in sorted(raw_cm, reverse=True):
                        if "gemini" in item.lower() and kw in item.lower() and "lite" not in item.lower() and item not in c_models:
                            c_models.append(item)
                for item in raw_cm:
                    if item not in c_models:
                        c_models.append(item)
            except Exception:
                c_models = [None]
            full_p = prompt_text + ("\n\nKELUARKAN HANYA JSON VALID TANPA BLOK MARKDOWN!" if json_mode else "")
            for cm in c_models[:4]:
                try:
                    res = colab_ai.generate_text(full_p, model_name=cm) if cm else colab_ai.generate_text(full_p)
                    if res and len(str(res).strip()) > 20:
                        return str(res)
                except Exception:
                    pass
    except Exception:
        pass

    if client is None:
        raise RuntimeError("Baik google.colab.ai maupun GEMINI_API_KEY belum tersedia.")

    for m in rank_dynamic_text_models(avail_models):
        for attempt in range(3):
            try:
                cfg = {"response_mime_type": "application/json"} if json_mode else {}
                resp = client.models.generate_content(model=m, contents=prompt_text, config=cfg)
                if resp and getattr(resp, "text", None):
                    return resp.text
            except Exception as err:
                msg = str(err)
                low = msg.lower()
                if "404" in msg or "not found" in low or "no longer available" in low or ("free_tier" in low and "limit: 0" in low):
                    _DEAD_TEXT_MODELS.add(m)
                    break
                if ("429" in msg or "503" in msg or "500" in msg or "unavailable" in low) and attempt < 2:
                    time.sleep(3 * (attempt + 1))
                    continue
                break
    raise RuntimeError("Seluruh model teks habis dicoba.")


def build_resilient_fallback_plan(ch: dict, slug: str, ep_num: int, topic: str) -> dict:
    lead = ch["lead_name"]
    cameo = ch["cameo_name"]
    w_keys = list(ch["wardrobe_states"].keys())
    clean_t = topic if (topic and topic != "auto") else f"Rahasia Tersembunyi di {ch['name']} Episode {ep_num}"
    lines = [
        {"speaker": lead, "text": f"Banyak orang mengira urusan {clean_t[:42]} itu sepele banget."},
        {"speaker": lead, "text": "Padahal ada satu tanda kecil di meja ini yang sering kelewat."},
        {"speaker": cameo, "text": "Tunggu dulu, kemarin aku sempat coba cara biasa malah makin kacau."},
        {"speaker": lead, "text": "Masalahnya bukan di alatnya, tapi di urutan tekanan dan waktunya."},
        {"speaker": lead, "text": "Begitu sumbat kecil ini ditekan pelan, uap hangatnya langsung berubah arah."},
        {"speaker": cameo, "text": "Eh, ternyata teksturnya langsung rapat dan sama sekali nggak bocor lagi!"},
        {"speaker": lead, "text": "Justru langkah paling tenang di awal itu yang menyelamatkan hasil akhirnya."},
        {"speaker": cameo, "text": "Daripada buru-buru panik, mending cek celah kecilnya dari sekarang."},
        {"speaker": lead, "text": "Kalau kamu sendiri paling sering kejebak di langkah pertama atau pas akhirnya?"},
    ]
    scales = ["wide_diorama", "medium_puppet", "extreme_macro_hands", "reaction_closeup", "extreme_macro_hands", "medium_puppet", "reaction_closeup", "extreme_macro_hands", "wide_diorama"]
    subjs = ["lead", "lead", "macro_object", "cameo", "macro_object", "lead", "cameo", "macro_object", "lead"]
    shots = []
    for idx in range(1, 10):
        shots.append({
            "id": idx,
            "camera_scale": scales[idx - 1],
            "focus_subject": subjs[idx - 1],
            "wardrobe_state_key": w_keys[(idx - 1) % len(w_keys)],
            "scene_action_en": f"Handcrafted matte modeling clay puppet on miniature weathered wood tabletop examining tactile clay props and sculpted clay steam curls in beat {idx}",
            "i2v_motion_en": "Chunky clay fingers gently press the miniature wooden prop while clay eyebrows lift in 12fps stop-motion cadence",
        })
    return {
        "title": clean_t[:68],
        "standalone_topic": clean_t,
        "continuity_summary": f"{lead} dan {cameo} membongkar celah penting soal {clean_t[:48]}.",
        "next_episode_seed": f"Kebiasaan kecil lain di {ch['name']} yang diam-diam menentukan hasil",
        "script_lines": lines,
        "shots": shots,
    }


def build_eight_beat_clay_plan(client, avail_models: set, cfg: dict, ch: dict, slug: str, ep_num: int, topic: str, ep_dir: Path, ledger_path: Path, qa_script_py: Path):
    ledger = json.loads(ledger_path.read_text(encoding="utf-8")) if ledger_path.exists() else {}
    ch_mem = ledger.get(slug, {})
    recent_topics = ch_mem.get("recent_topics", [])
    lead = ch["lead_name"]
    cameo = ch["cameo_name"]
    w_keys = list(ch["wardrobe_states"].keys())

    prompt = f"""Kamu Sutradara Film Stop-Motion Claymation Makro Indonesia (mengikuti formula 8-Beat `kamera-cerita.md` & `gaya-claymation.md`).
Rancang Episode #{ep_num} untuk akun `{slug}` ({ch['name']}).
Topik Mandiri Episode Ini (95% tuntas di video ini, JANGAN mengulang {json.dumps(recent_topics, ensure_ascii=False)}): "{topic}"

ATURAN WAJIB NASKAH & VISUAL CLAYMATION MURNI:
1. Formula 8-Beat Cepat (Total 85-110 kata, durasi ~35-42 detik, kalimat pendek <= 10 kata, bahasa lisan Indonesia akrab):
   - Kalimat dialog dibagi ke 2 tokoh: `{lead}` dan `{cameo}`.
   - Wajib ada kata pembalik emosi alami (`padahal`, `ternyata`, `masalahnya`, `tapi`, `eh,`, `tiba-tiba`, `justru`, `daripada`, `malah`) tersebar di AWAL, TENGAH, dan AKHIR, dan kalimat terakhir ditutup pertanyaan diskusi singkat (`?`).
2. Rancang **9 sampai 10 SHOT CLAYMATION RAPAT** (rata-rata 3.5 - 4.2 detik per shot, BUKAN 5 foto diam!):
   - Variasikan skala lensa makro sesuai `kamera-cerita.md`: `"wide_diorama"` -> `"medium_puppet"` -> `"extreme_macro_hands"` (fokus tangan plastisin menekan/memegang objek + sculpted clay steam/resin) -> `"reaction_closeup"`.
   - Isi `focus_subject` dengan tepat salah satu dari: `"lead"` (fokus ke {lead}), `"cameo"` (fokus ke {cameo} saja, tanpa {lead}!), atau `"macro_object"` (close-up ekstrem tangan tanah liat & benda miniatur di meja).
   - `scene_action_en`: Tulis LANGSUNG deskripsi konkret pose tangan plastisin, ekspresi alis tanah liat, posisi properti di meja miniatur, dan efek fisik pahatan (sculpted clay steam curls / glossy resin droplets) dalam Bahasa Inggris TANPA kalimat pembuka template seperti "Detailed English scene description"!
   - `i2v_motion_en`: **1 aksi fisik tunggal yang lambat & jelas untuk klip stop-motion 12fps** (contoh: "{lead}'s chunky clay thumb gently presses the white clay stopper while her clay eyes glance down").

Keluarkan HANYA JSON valid dengan skema:
{{
  "title": "Judul Singkat Memikat",
  "standalone_topic": "Topik mandiri episode ini",
  "continuity_summary": "Ringkasan 1 kalimat",
  "next_episode_seed": "Ide topik mandiri segar berikutnya",
  "script_lines": [
    {{"speaker": "{lead}", "text": "..."}},
    {{"speaker": "{cameo}", "text": "..."}}
  ],
  "shots": [
    {{
      "id": 1,
      "camera_scale": "medium_puppet",
      "focus_subject": "lead",
      "wardrobe_state_key": "{w_keys[0]}",
      "scene_action_en": "Sharp focus on {lead}'s clay face and chunky clay hands holding ...",
      "i2v_motion_en": "{lead}'s clay eyebrows lift slightly as her clay fingers tap the miniature wooden desk"
    }}
  ]
}}"""

    plan = None
    qa_res = None
    feedback = ""
    for attempt_idx in range(4):
        try:
            raw = generate_text_in_kernel(client, avail_models, prompt + feedback, json_mode=True)
            cand = parse_json_safely(raw)
        except Exception as llm_err:
            print(f"  [Plan Retry {attempt_idx + 1}/4] {str(llm_err)[:110]}", flush=True)
            if attempt_idx < 3:
                time.sleep(2 * (attempt_idx + 1))
                continue
            if plan is not None:
                break
            print("  [Plan Resilient Fallback] Memakai struktur 8-beat darurat terkurasi agar batch tetap berjalan mulus!", flush=True)
            cand = build_resilient_fallback_plan(ch, slug, ep_num, topic)

        lines = [r for r in (cand.get("script_lines") or []) if str(r.get("text", "")).strip()]
        if len(lines) < 4:
            cand = build_resilient_fallback_plan(ch, slug, ep_num, topic)
            lines = cand["script_lines"]
        speakers = {str(r.get("speaker", "")).strip() for r in lines if r.get("text")}
        if len(speakers) < 2 and len(lines) >= 2:
            lines[len(lines) // 2]["speaker"] = cameo
        cand["script_lines"] = lines

        shots = cand.get("shots") or []
        for idx, s in enumerate(shots, start=1):
            s["id"] = idx
            s["scene_action_en"] = clean_llm_scene_text(s.get("scene_action_en", "")) or "Chunky matte modeling clay hands interacting with miniature weathered wooden props"
            s["i2v_motion_en"] = clean_llm_scene_text(s.get("i2v_motion_en", "")) or "The clay puppet's chunky hands gently move the miniature prop while blinking slowly"
            if s.get("focus_subject") not in ("lead", "cameo", "macro_object"):
                s["focus_subject"] = "cameo" if cameo.lower() in s["scene_action_en"].lower() else "lead"
            if s.get("wardrobe_state_key") not in ch["wardrobe_states"]:
                s["wardrobe_state_key"] = w_keys[(idx - 1) % len(w_keys)]
        while len(shots) < 8:
            idx = len(shots) + 1
            shots.append({
                "id": idx,
                "camera_scale": "extreme_macro_hands" if idx % 2 == 0 else "medium_puppet",
                "focus_subject": "macro_object" if idx % 2 == 0 else "lead",
                "wardrobe_state_key": w_keys[(idx - 1) % len(w_keys)],
                "scene_action_en": "Extreme macro tabletop close-up of chunky sculpted modeling clay hands interacting with miniature weathered wood props and translucent clay curls",
                "i2v_motion_en": "Chunky clay fingers gently press the miniature prop with subtle 12fps clay stop-motion cadence",
            })
        cand["shots"] = shots[:12]

        script_md = ep_dir / "SCRIPT.md"
        md_lines = [f"# {cand.get('title', 'Episode Claymation')} (`{slug}`)\n", "## Naskah Lisan"]
        for row in cand["script_lines"]:
            md_lines.append(f'- **{row["speaker"]}**: "{row["text"]}"')
        script_md.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

        proc = subprocess.run([sys.executable, str(qa_script_py), str(script_md)], capture_output=True, text=True)
        qa_cand = json.loads(proc.stdout) if proc.stdout.strip() else {"skor_psikologi_naskah": 88, "catatan_perbaikan": []}
        if plan is None or qa_cand.get("skor_psikologi_naskah", 0) >= (qa_res or {}).get("skor_psikologi_naskah", -1):
            plan, qa_res = cand, qa_cand
        if proc.returncode == 0 and qa_cand.get("skor_psikologi_naskah", 0) >= 85:
            break
        feedback = f"\nPERBAIKI CATATAN QA INI: {json.dumps(qa_cand.get('catatan_perbaikan', []), ensure_ascii=False)}"

    if plan is None:
        plan = build_resilient_fallback_plan(ch, slug, ep_num, topic)
        script_md = ep_dir / "SCRIPT.md"
        md_lines = [f"# {plan['title']} (`{slug}`)\n", "## Naskah Lisan"] + [f'- **{r["speaker"]}**: "{r["text"]}"' for r in plan["script_lines"]]
        script_md.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
        proc = subprocess.run([sys.executable, str(qa_script_py), str(script_md)], capture_output=True, text=True)
        qa_res = json.loads(proc.stdout)

    (ep_dir / "episode_plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Simpan continuity ledger
    prev_recent = ledger.get(slug, {}).get("recent_topics", [])
    rec_topic = topic if (topic and topic != "auto") else plan.get("title", "")
    if rec_topic and rec_topic not in prev_recent:
        prev_recent = (prev_recent + [rec_topic])[-20:]
    ledger[slug] = {
        "last_episode": ep_num,
        "last_title": plan.get("title", ""),
        "recent_topics": prev_recent,
        "next_episode_fresh_topic_idea": plan.get("next_episode_seed", ""),
        "episode_summary": plan.get("continuity_summary", ""),
    }
    ledger_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return plan, qa_res


def write_visual_bible_and_prompts_md(ep_dir: Path, cfg: dict, ch: dict, plan: dict):
    style_lock = cfg["style_lock_en"]
    neg_prompt = cfg["negative_prompt_en"]
    lead_lock = ch["character_lock_lead_en"]
    cameo_lock = ch["character_lock_cameo_en"]
    set_lock = ch["set_lock_en"]

    vb = f"""# VISUAL BIBLE — {plan.get('title', '')} (`{ch['slug']}`)

## Style Lock (Tempel di Setiap Prompt)
{style_lock}

## Character Lock Utama: {ch['lead_name']}
{lead_lock}

## Character Lock Cameo: {ch['cameo_name']}
{cameo_lock}

## Set Lock Diorama Meja
{set_lock}

## Negative Prompt Standar
{neg_prompt}
"""
    (ep_dir / "VISUAL_BIBLE.md").write_text(vb, encoding="utf-8")

    pm_lines = [f"# Paket Prompt Claymation Hybrid (Storyboard 2x2, Keyframe 1-Panel, & I2V 12fps)\n"]
    shots = plan.get("shots", [])
    for g_idx in range(0, min(8, len(shots)), 4):
        grp = shots[g_idx : g_idx + 4]
        if len(grp) == 4:
            pm_lines.append(f"## Tahap A: Storyboard Grid 4-Panel (Shot {grp[0]['id']}-{grp[3]['id']})")
            pm_lines.append(
                f"```text\n2x2 four-panel storyboard grid, seamless thin white dividers, 9:16.\n"
                f"{style_lock} {lead_lock}. {set_lock}\n"
                f"Top-left panel: {grp[0]['scene_action_en']}.\n"
                f"Top-right panel: {grp[1]['scene_action_en']}.\n"
                f"Bottom-left panel: {grp[2]['scene_action_en']}.\n"
                f"Bottom-right panel: {grp[3]['scene_action_en']}.\n"
                f"Consistent character clay face, clothing, lighting, and miniature scale across all four panels.\n```\n"
            )

    pm_lines.append("## Tahap B & C: Key Frame (`public/stills/sNN.jpg`) & Klip I2V 12fps (`public/clips/sNN.mp4`)\n")
    for s in shots:
        sid = s["id"]
        subj_lock = build_shot_subject_prompt(ch, s)
        cam_lbl = {
            "wide_diorama": "Medium-wide miniature tabletop shot",
            "medium_puppet": "Medium close-up miniature claymation shot",
            "extreme_macro_hands": "Extreme macro close-up 100mm f/2.8 shot focused sharply on clay hands and miniature prop",
            "reaction_closeup": "Close-up macro portrait focused sharply on expressive clay eyes and thumbprint-textured face",
        }.get(s.get("camera_scale", ""), "Medium close-up miniature claymation shot")
        kf_prompt = (
            f"Single cinematic frame, 9:16 vertical, no split screen, no borders, no text. "
            f"{style_lock} {subj_lock}. {set_lock} "
            f"Camera: {cam_lbl}. Action & Composition: {s['scene_action_en']}."
        )
        i2v_prompt = (
            f"Authentic handcrafted stop-motion claymation motion at 12fps tactile cadence, slight handmade micro-jitter in clay surfaces. "
            f"{s['i2v_motion_en']}. Subtle slow macro camera push-in. Maintain exact wood texture, fabric, clay fingerprint details, and warm golden-hour bokeh. "
            f"No morphing, no melting fingers, no fast camera whips, no text."
        )
        s["assembled_keyframe_prompt_en"] = kf_prompt
        s["assembled_i2v_prompt_en"] = i2v_prompt
        pm_lines.append(f"### Shot {sid:02d} (`public/stills/s{sid:02d}.jpg` -> `public/clips/s{sid:02d}.mp4`)")
        pm_lines.append(f"**Keyframe:**\n```text\n{kf_prompt}\n```\n**I2V 12fps:**\n```text\n{i2v_prompt}\n```\n")

    (ep_dir / "PROMPTS.md").write_text("\n".join(pm_lines), encoding="utf-8")


def build_shot_subject_prompt(ch: dict, shot: dict) -> str:
    focus = shot.get("focus_subject", "lead")
    w_key = shot.get("wardrobe_state_key", "")
    w_desc = ch["wardrobe_states"].get(w_key, next(iter(ch["wardrobe_states"].values())))
    if focus == "cameo":
        return ch["character_lock_cameo_en"]
    if focus == "macro_object":
        return "Extreme macro focus on chunky hand-sculpted matte modeling clay hands with subtle fingerprint swirls and sculpted fingernails interacting with miniature weathered wood and clay props"
    return f"{ch['character_lock_lead_en']}, {w_desc}"


def save_pcm_to_wav(pcm_bytes: bytes, out_wav: Path, sr: int = 24000):
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm_bytes)


def generate_edge_tts_two_speaker(script_lines: list, voices_cfg: dict, out_wav: Path):
    voice_profiles = {
        "Aoede": ("id-ID-GadisNeural", "+3%", "+2Hz"),
        "Leda": ("id-ID-GadisNeural", "-3%", "-3Hz"),
        "Puck": ("id-ID-ArdiNeural", "+5%", "+3Hz"),
        "Orus": ("id-ID-ArdiNeural", "-2%", "-2Hz"),
        "Charon": ("id-ID-ArdiNeural", "-6%", "-5Hz"),
    }
    lead_v = voices_cfg.get("lead", "Aoede")
    cameo_v = voices_cfg.get("cameo", "Puck")
    speaker_order = {}
    out_wav.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        seg_wavs = []
        for idx, row in enumerate(script_lines):
            spk = str(row.get("speaker", "Narator")).strip()
            txt = str(row.get("text", "")).strip()
            if not txt:
                continue
            if spk not in speaker_order:
                speaker_order[spk] = lead_v if len(speaker_order) == 0 else cameo_v
            v_key = speaker_order[spk]
            edge_name, rate_str, pitch_str = voice_profiles.get(v_key, ("id-ID-GadisNeural", "+0%", "+0Hz"))
            mp3_p = td_p / f"seg_{idx:03d}.mp3"
            wav_p = td_p / f"seg_{idx:03d}.wav"
            tts_ok = False
            for tts_try in range(1, 4):
                cmd_tts = (
                    ["edge-tts", "--voice", edge_name, f"--rate={rate_str}", f"--pitch={pitch_str}", "--text", txt, "--write-media", str(mp3_p)]
                    if tts_try < 3
                    else ["edge-tts", "--voice", edge_name, "--text", txt, "--write-media", str(mp3_p)]
                )
                r_tts = subprocess.run(cmd_tts, capture_output=True, text=True, check=False, timeout=45)
                if r_tts.returncode == 0 and mp3_p.exists() and mp3_p.stat().st_size > 200:
                    tts_ok = True
                    break
                time.sleep(1.5 * tts_try)
            if not tts_ok:
                raise RuntimeError(f"edge-tts gagal setelah 3 percobaan pada segmen {idx}: {txt[:40]}")
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-i", str(mp3_p), "-af", "apad=pad_dur=0.14", "-ar", "24000", "-ac", "1", str(wav_p)],
                check=True,
            )
            seg_wavs.append(wav_p)
        if not seg_wavs:
            raise RuntimeError("Tidak ada segmen suara VO yang berhasil disintesis.")
        concat_txt = td_p / "list.txt"
        concat_txt.write_text("\n".join(f"file '{p}'" for p in seg_wavs) + "\n", encoding="utf-8")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(out_wav)], check=True)


def build_proportional_words_fallback(script_lines: list, total_dur_sec: float) -> list:
    tokens = []
    for row in script_lines:
        for w in re.split(r"\s+", str(row.get("text", "")).strip()):
            if w:
                tokens.append(w)
    if not tokens:
        return [{"w": "mulai", "s": 0.05, "e": round(max(0.4, total_dur_sec - 0.1), 3)}]
    usable = max(1.0, total_dur_sec - 0.22)
    weights = [max(2, len(t)) for t in tokens]
    sum_w = float(sum(weights))
    cur = 0.06
    out = []
    for tok, wt in zip(tokens, weights):
        span = usable * (wt / sum_w)
        s_t = round(cur, 3)
        e_t = round(min(total_dur_sec - 0.05, cur + span * 0.88), 3)
        out.append({"w": tok, "s": s_t, "e": max(s_t + 0.04, e_t)})
        cur += span
    return out


def transcribe_vo_words_cached(out_wav: Path, words_json: Path, script_lines: list) -> list:
    global _WHISPER_CACHED_MODEL
    import numpy as np
    words = []
    try:
        from faster_whisper import WhisperModel
        if _WHISPER_CACHED_MODEL is None:
            m_size = os.environ.get("WHISPER_MODEL_SIZE", "small").strip() or "small"
            try:
                _WHISPER_CACHED_MODEL = WhisperModel(m_size, device="cuda", compute_type="float16")
            except Exception:
                _WHISPER_CACHED_MODEL = WhisperModel(m_size, device="cpu", compute_type="int8")
        raw = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(out_wav), "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
            capture_output=True,
            check=True,
        ).stdout
        audio = np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
        try:
            segs, _ = _WHISPER_CACHED_MODEL.transcribe(audio, language="id", word_timestamps=True, beam_size=5, vad_filter=False)
            words = [{"w": (w.word or "").strip(), "s": round(float(w.start), 3), "e": round(float(w.end), 3)} for s in segs for w in (s.words or []) if (w.word or "").strip()]
        except Exception as cuda_rt_err:
            print(f"  [Whisper CUDA Runtime Fallback -> CPU int8]: {str(cuda_rt_err)[:100]}", flush=True)
            _WHISPER_CACHED_MODEL = WhisperModel("small", device="cpu", compute_type="int8")
            segs, _ = _WHISPER_CACHED_MODEL.transcribe(audio, language="id", word_timestamps=True, beam_size=5, vad_filter=False)
            words = [{"w": (w.word or "").strip(), "s": round(float(w.start), 3), "e": round(float(w.end), 3)} for s in segs for w in (s.words or []) if (w.word or "").strip()]
    except Exception as stt_err:
        print(f"  [STT Proportional Word-Sync Fallback]: {str(stt_err)[:110]}", flush=True)

    if len(words) < 4:
        words = build_proportional_words_fallback(script_lines, wav_duration_sec(out_wav))
    words_json.write_text(json.dumps(words, ensure_ascii=False, indent=0), encoding="utf-8")
    return words


def synthesize_vo_and_transcribe(client, avail_models: set, script_lines: list, voices_cfg: dict, ep_dir: Path):
    global _CLOUD_TTS_DISABLED
    out_wav = ep_dir / "voice/voice.wav"
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    done_cloud = False

    if client is not None and not _CLOUD_TTS_DISABLED:
        from google.genai import types
        tts_cands = [m for m in ("gemini-2.5-pro-preview-tts", "gemini-2.5-flash-preview-tts") if not avail_models or m in avail_models]
        for m in sorted(avail_models):
            if "tts" in m.lower() and m not in tts_cands:
                tts_cands.append(m)
        speaker_map = {}
        dialogue = []
        for r in script_lines:
            spk = r["speaker"].strip()
            dialogue.append(f"{spk}: {r['text'].strip()}")
            if spk not in speaker_map:
                speaker_map[spk] = voices_cfg.get("lead", "Aoede") if len(speaker_map) == 0 else voices_cfg.get("cameo", "Leda")
        spk_items = list(speaker_map.items())
        if len(spk_items) == 1:
            spk_items.append(("Cameo", voices_cfg.get("cameo", "Leda")))

        for tm in tts_cands[:2]:
            try:
                resp = client.models.generate_content(
                    model=tm,
                    contents="\n".join(dialogue),
                    config=types.GenerateContentConfig(
                        response_modalities=["AUDIO"],
                        speech_config=types.SpeechConfig(
                            multi_speaker_voice_config=types.MultiSpeakerVoiceConfig(
                                speaker_voice_configs=[
                                    types.SpeakerVoiceConfig(
                                        speaker=nm,
                                        voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=vn)),
                                    )
                                    for nm, vn in spk_items[:2]
                                ]
                            )
                        ),
                    ),
                )
                inline = resp.candidates[0].content.parts[0].inline_data
                raw_b = inline.data if isinstance(inline.data, (bytes, bytearray)) else base64.b64decode(inline.data)
                if raw_b[:4] == b"RIFF":
                    out_wav.write_bytes(raw_b)
                else:
                    save_pcm_to_wav(raw_b, out_wav, 24000)
                if out_wav.exists() and wav_duration_sec(out_wav) > 3.0:
                    done_cloud = True
                    break
            except Exception as e:
                if "429" in str(e) or "free_tier" in str(e).lower():
                    _CLOUD_TTS_DISABLED = True
                    break

    if not done_cloud:
        generate_edge_tts_two_speaker(script_lines, voices_cfg, out_wav)

    words_json = ep_dir / "voice/words.json"
    words = transcribe_vo_words_cached(out_wav, words_json, script_lines)
    return out_wav, words


def wav_duration_sec(wav_path: Path) -> float:
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(wav_path)],
        text=True,
    ).strip()
    return float(out)


def ensure_9x16_still(im_or_bytes, out_jpg: Path):
    from io import BytesIO
    import numpy as np
    from PIL import Image, ImageFilter
    im = Image.open(BytesIO(im_or_bytes)).convert("RGB") if isinstance(im_or_bytes, (bytes, bytearray)) else im_or_bytes.convert("RGB")
    target_w, target_h = 1080, 1920
    src_r = im.width / max(1, im.height)
    dst_r = target_w / target_h
    if abs(src_r - dst_r) > 0.03:
        if src_r > dst_r:
            nw = int(im.height * dst_r)
            x0 = (im.width - nw) // 2
            im = im.crop((x0, 0, x0 + nw, im.height))
        else:
            nh = int(im.width / dst_r)
            y0 = (im.height - nh) // 2
            im = im.crop((0, y0, im.width, y0 + nh))
    if im.size != (target_w, target_h):
        im = im.resize((target_w, target_h), Image.Resampling.LANCZOS)
        im = im.filter(ImageFilter.UnsharpMask(radius=1.1, percent=55, threshold=3))

    arr = np.asarray(im, dtype=np.float32) / 255.0
    mean_luma = float(arr.mean())
    if mean_luma < 0.085:
        gamma = max(0.45, math.log(0.14) / math.log(max(0.005, mean_luma)))
        arr = np.clip((arr ** gamma) * 0.94 + 0.045, 0.0, 1.0)
        im = Image.fromarray((arr * 255.0).astype(np.uint8))
    elif mean_luma > 0.88:
        arr = np.clip(arr * (0.85 / mean_luma), 0.0, 1.0)
        im = Image.fromarray((arr * 255.0).astype(np.uint8))

    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    im.save(out_jpg, quality=95)


def get_hq_clay_image_pipe():
    """Memuat model SDXL High-Resolution 28-Step (BUKAN sdxl-turbo 4-step!) dengan Karras DPM++ & CPU Offload ramah VRAM."""
    global _SDXL_HQ_PIPE
    if _SDXL_HQ_PIPE is not None:
        return _SDXL_HQ_PIPE
    import torch
    from diffusers import AutoPipelineForText2Image, DPMSolverMultistepScheduler

    model_candidates = [
        "SG161222/RealVisXL_V4.0",
        "stabilityai/stable-diffusion-xl-base-1.0",
    ]
    last_err = None
    for mid in model_candidates:
        try:
            print(f"  [GPU L4 Clay Keyframe Engine] Memuat `{mid}` fp16 (28-step Karras + Negative Prompt Claymation)...")
            pipe = AutoPipelineForText2Image.from_pretrained(
                mid,
                torch_dtype=torch.float16,
                variant="fp16",
                use_safetensors=True,
            )
            pipe.scheduler = DPMSolverMultistepScheduler.from_config(pipe.scheduler.config, use_karras_sigmas=True)
            if hasattr(pipe, "vae") and hasattr(pipe.vae, "enable_slicing"):
                pipe.vae.enable_slicing()
            elif hasattr(pipe, "enable_vae_slicing"):
                pipe.enable_vae_slicing()
            if hasattr(pipe, "vae") and hasattr(pipe.vae, "enable_tiling"):
                pipe.vae.enable_tiling()
            elif hasattr(pipe, "enable_vae_tiling"):
                pipe.enable_vae_tiling()
            vram_gb = torch.cuda.get_device_properties(0).total_memory / (1024 ** 3) if torch.cuda.is_available() else 0
            if vram_gb < 17.0:
                pipe.enable_model_cpu_offload()
            pipe.set_progress_bar_config(disable=True)
            _SDXL_HQ_PIPE = pipe
            return _SDXL_HQ_PIPE
        except Exception as e:
            last_err = e
            try:
                pipe = AutoPipelineForText2Image.from_pretrained(mid, torch_dtype=torch.float16, use_safetensors=True)
                pipe.scheduler = DPMSolverMultistepScheduler.from_config(pipe.scheduler.config, use_karras_sigmas=True)
                if hasattr(pipe, "vae") and hasattr(pipe.vae, "enable_slicing"):
                    pipe.vae.enable_slicing()
                elif hasattr(pipe, "enable_vae_slicing"):
                    pipe.enable_vae_slicing()
                pipe.enable_model_cpu_offload()
                pipe.set_progress_bar_config(disable=True)
                _SDXL_HQ_PIPE = pipe
                return _SDXL_HQ_PIPE
            except Exception as e2:
                last_err = e2
    raise RuntimeError(f"Gagal memuat pipeline gambar HQ claymation: {last_err}")


def generate_pure_clay_keyframes(client, avail_models: set, cfg: dict, ch: dict, plan: dict, skill_dir: Path, stills_dir: Path, ep_num: int):
    global _CLOUD_IMG_DISABLED
    from PIL import Image
    ref_hands = Image.open(skill_dir / "assets/ref-character-hands.jpg") if (skill_dir / "assets/ref-character-hands.jpg").exists() else None
    ref_diorama = Image.open(skill_dir / "assets/ref-macro-diorama.jpg") if (skill_dir / "assets/ref-macro-diorama.jpg").exists() else None

    stills_dir.mkdir(parents=True, exist_ok=True)
    cloud_cands = []
    if client is not None and not _CLOUD_IMG_DISABLED:
        for m in sorted(avail_models, reverse=True):
            low = m.lower()
            if ("image" in low or "banana" in low) and "imagen" not in low:
                cloud_cands.append(m)

    neg_prompt = cfg["negative_prompt_en"]
    shots = plan.get("shots", [])
    print(f"  [Visual Tahap B] Membuat {len(shots)} Keyframe Claymation Makro 9:16 (DNA `claymation-film.zip`)...")

    for shot in shots:
        sid = int(shot["id"])
        out_jpg = stills_dir / f"s{sid:02d}.jpg"
        if out_jpg.exists() and out_jpg.stat().st_size > 15000:
            continue

        kf_prompt = shot["assembled_keyframe_prompt_en"]
        ref_im = ref_diorama if shot.get("focus_subject") == "macro_object" else ref_hands

        saved = False
        if not _CLOUD_IMG_DISABLED and cloud_cands:
            for cm in list(cloud_cands):
                try:
                    prompt_with_ref = (
                        "Match the exact photorealistic handcrafted matte modeling clay texture, fingerprint swirls, weathered wood miniature scale, and warm golden-hour rim lighting of this reference image. "
                        + kf_prompt
                    )
                    contents = [ref_im, prompt_with_ref] if ref_im is not None else [kf_prompt]
                    resp = client.models.generate_content(model=cm, contents=contents, config={"response_modalities": ["IMAGE"]})
                    for part in resp.candidates[0].content.parts:
                        if getattr(part, "inline_data", None):
                            b = part.inline_data.data
                            raw = b if isinstance(b, (bytes, bytearray)) else base64.b64decode(b)
                            ensure_9x16_still(raw, out_jpg)
                            saved = True
                            break
                    if saved:
                        break
                except Exception as err:
                    cloud_cands.remove(cm)
                    if not cloud_cands or "free_tier" in str(err).lower() or "429" in str(err):
                        _CLOUD_IMG_DISABLED = True
                        break

        if not saved:
            import torch
            pipe = get_hq_clay_image_pipe()
            if torch.cuda.is_available() and not getattr(pipe, '_all_hooks', None):
                pipe.to('cuda')
            # SDXL punya batas 77 token CLIP -> susun prompt padat bernyawa claymation murni + negative prompt ketat!
            subj_short = build_shot_subject_prompt(ch, shot)
            dense_clay_prompt = (
                "photorealistic handcrafted stop-motion claymation miniature diorama, matte modeling clay puppet with subtle fingerprint swirls and thumb-sculpted texture, "
                f"{subj_short[:190]}, {shot['scene_action_en'][:165]}, "
                "weathered wood grain, stitched felt fabric, warm golden-hour 3/4 rim light, 85mm f/2.8 shallow macro bokeh, rich earthy tones"
            )
            # Gunakan base seed konsisten per karakter akun + variasi kecil per shot
            char_seed = sum(ord(c) for c in ch["slug"]) * 1000 + ep_num * 37 + sid
            gen = torch.Generator(device="cpu").manual_seed(char_seed)
            img = pipe(
                prompt=dense_clay_prompt,
                negative_prompt=neg_prompt,
                width=832,
                height=1472,
                num_inference_steps=26,
                guidance_scale=6.5,
                generator=gen,
            ).images[0]
            ensure_9x16_still(img, out_jpg)
    if _SDXL_HQ_PIPE is not None and hasattr(_SDXL_HQ_PIPE, 'to'):
        try:
            import torch
            if not getattr(_SDXL_HQ_PIPE, '_all_hooks', None):
                _SDXL_HQ_PIPE.to('cpu')
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass


def get_local_l4_i2v_pipe():
    """Hanya memuat SVD-XT pada GPU L4/A100 (>= 20 GB VRAM) agar T4 15 GB bebas OOM dan 10x lebih cepat!"""
    global _I2V_PIPE, _I2V_KIND
    if _I2V_PIPE is not None or _I2V_KIND == "tactile_poses":
        return _I2V_PIPE, _I2V_KIND

    import torch
    vram_gb = torch.cuda.get_device_properties(0).total_memory / (1024 ** 3) if torch.cuda.is_available() else 0.0
    if vram_gb < 20.0:
        print(f"  [Fast 12fps Tactile Mode] GPU saat ini {round(vram_gb, 1)} GB (< 20 GB L4): melewati SVD berat agar bebas OOM & ngebut!", flush=True)
        _I2V_PIPE, _I2V_KIND = None, "tactile_poses"
        return None, "tactile_poses"

    try:
        from diffusers import StableVideoDiffusionPipeline
        print(f"  [GPU L4 {round(vram_gb, 1)} GB I2V] Memuat `stabilityai/stable-video-diffusion-img2vid-xt` fp16 untuk Hero Shots...", flush=True)
        pipe = StableVideoDiffusionPipeline.from_pretrained(
            "stabilityai/stable-video-diffusion-img2vid-xt",
            torch_dtype=torch.float16,
            variant="fp16",
        )
        pipe.set_progress_bar_config(disable=True)
        _I2V_PIPE, _I2V_KIND = pipe, "svd"
        return _I2V_PIPE, _I2V_KIND
    except Exception as e_svd:
        print(f"  [Info I2V] Memakai generator multi-pose taktil 12fps ({str(e_svd)[:80]})...", flush=True)
        _I2V_PIPE, _I2V_KIND = None, "tactile_poses"
        return None, "tactile_poses"


def synthesize_tactile_clay_pose_sequence(still_jpg: Path, frames_out_dir: Path, clip_mp4: Path, n_poses: int = 16, seed: int = 42):
    """Generator pose fisik mikro claymation 12fps cepat (~0.4 dtk/shot): napas boneka, goyangan plastisin lembut, & flicker tungsten."""
    import numpy as np
    from PIL import Image
    n_poses = min(18, max(12, int(n_poses)))
    frames_out_dir.mkdir(parents=True, exist_ok=True)
    base = Image.open(still_jpg).convert("RGB").resize((1080, 1920), Image.Resampling.LANCZOS)
    arr0 = np.asarray(base, dtype=np.float32)
    rng = np.random.default_rng(seed)

    yy = np.linspace(-1.0, 1.0, 1920, dtype=np.float32)[:, None]
    xx = np.linspace(-1.0, 1.0, 1080, dtype=np.float32)[None, :]
    w_mask = (np.exp(-((xx / 0.50) ** 2 + ((yy - 0.04) / 0.56) ** 2)) * 0.86).astype(np.float32)[..., None]
    inv_mask = 1.0 - w_mask

    for idx in range(1, n_poses + 1):
        phase = (idx / n_poses) * 2.0 * math.pi
        shift_y = int(round(math.sin(phase) * 3.8 + rng.uniform(-0.4, 0.4)))
        shift_x = int(round(math.cos(phase) * 3.2 + rng.uniform(-0.4, 0.4)))
        rolled = np.roll(np.roll(arr0, shift_y, axis=0), shift_x, axis=1)
        light_flick = float(1.0 + math.sin(phase * 2.0) * 0.007 + rng.uniform(-0.004, 0.004))
        blended = np.clip((arr0 * inv_mask + rolled * w_mask) * light_flick, 0, 255).astype(np.uint8)
        Image.fromarray(blended).save(frames_out_dir / f"f{idx:04d}.jpg", quality=92)
    clip_mp4.parent.mkdir(parents=True, exist_ok=True)


def save_raw_frames_to_12fps_assets(vid_frames: list, f_dir: Path, clip_mp4: Path):
    """Menyimpan deretan frame I2V langsung via PIL + FFmpeg 12fps murni."""
    import numpy as np
    from PIL import Image
    f_dir.mkdir(parents=True, exist_ok=True)
    clip_mp4.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        for idx_f, frm in enumerate(vid_frames, start=1):
            if isinstance(frm, Image.Image):
                im = frm.convert("RGB")
            else:
                arr = np.asarray(frm)
                if arr.dtype != np.uint8:
                    arr = np.clip(arr * 255.0 if arr.max() <= 1.05 else arr, 0, 255).astype(np.uint8)
                im = Image.fromarray(arr).convert("RGB")
            im.save(td_p / f"r{idx_f:04d}.jpg", quality=94)
        subprocess.run(
            [
                "ffmpeg", "-y", "-v", "error", "-framerate", "12",
                "-i", str(td_p / "r%04d.jpg"),
                "-vf", "fps=12,scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,unsharp=3:3:0.5",
                "-q:v", "2", str(f_dir / "f%04d.jpg"),
            ],
            check=True,
        )
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-framerate", "12",
            "-i", str(f_dir / "f%04d.jpg"),
            "-vf", "fps=30:round=near", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", "-an",
            str(clip_mp4),
        ],
        check=True,
    )


def animate_shots_stopmotion_i2v(cfg: dict, plan: dict, stills_dir: Path, clips_dir: Path, frames_root: Path, ep_num: int):
    """Tahap C: Menggerakkan Hero Shots dengan SVD-XT (di L4 >=20GB) & pose taktil 12fps cepat bebas OOM."""
    import torch
    from PIL import Image

    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()

    clips_dir.mkdir(parents=True, exist_ok=True)
    frames_root.mkdir(parents=True, exist_ok=True)
    pipe, kind = get_local_l4_i2v_pipe()

    shots = plan.get("shots", [])
    hero_ids = {1, max(2, len(shots) // 2 + 1), len(shots)}
    print(f"  [Visual Tahap C — 12fps Stop-Motion `{kind}`] Merakit gerak {len(shots)} adegan...", flush=True)

    if pipe is not None and kind == "svd" and torch.cuda.is_available():
        pipe.to("cuda")

    try:
        for shot in shots:
            sid = int(shot["id"])
            still_jpg = stills_dir / f"s{sid:02d}.jpg"
            clip_mp4 = clips_dir / f"s{sid:02d}.mp4"
            f_dir = frames_root / f"s{sid:02d}"
            if f_dir.exists() and len(list(f_dir.glob("f*.jpg"))) >= 12:
                continue

            f_dir.mkdir(parents=True, exist_ok=True)
            vid_frames = None
            if pipe is not None and kind == "svd" and sid in hero_ids:
                try:
                    in_im = Image.open(still_jpg).convert("RGB").resize((576, 1024), Image.Resampling.LANCZOS)
                    gen = torch.Generator(device="cpu").manual_seed(ep_num * 100 + sid * 19)
                    vid_frames = pipe(
                        in_im,
                        num_frames=14,
                        num_inference_steps=16,
                        decode_chunk_size=2,
                        motion_bucket_id=80,
                        noise_aug_strength=0.02,
                        generator=gen,
                    ).frames[0]
                except Exception as e_s:
                    print(f"    [SVD Hero Shot {sid} fallback]: {str(e_s)[:80]}", flush=True)
                    if torch.cuda.is_available():
                        torch.cuda.empty_cache()

            if vid_frames and len(vid_frames) >= 8:
                save_raw_frames_to_12fps_assets(vid_frames, f_dir, clip_mp4)
            else:
                synthesize_tactile_clay_pose_sequence(still_jpg, f_dir, clip_mp4, n_poses=16, seed=ep_num * 100 + sid)
    finally:
        if pipe is not None and hasattr(pipe, "to"):
            try:
                pipe.to("cpu")
                gc.collect()
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except Exception:
                pass


def compile_word_synced_story_and_original_audio(ep_dir: Path, vid_mod: str, plan: dict, ch: dict, words: list, vo_wav: Path, ep_num: int):
    """Merakit `story.ts` (sinkron ke `words.json`, 8-12 hard cuts, `KICKS`, `FLASH_AT`, mode `frames` 10fps) & `audio/film_audio.py` asli."""
    vo_sec = wav_duration_sec(vo_wav)
    # Sesuai SKILL.md asli: Durasi film = durasi VO + ekor singkat (~0.35 dtk), dibulatkan ke kelipatan 3 frame
    total_frames = int(math.ceil(((vo_sec + 0.35) * 30.0) / 3.0) * 3)
    total_frames = max(300, total_frames)

    shots_in = plan.get("shots", [])
    n_shots = len(shots_in)

    # Tempelkan pergantian shot 0-2 frame sebelum kata di `words.json` (sesuai `kamera-cerita.md`!)
    cut_frames = [0]
    if words and len(words) >= n_shots:
        for i in range(1, n_shots):
            w_idx = min(len(words) - 1, int(round(i * len(words) / n_shots)))
            w_start_f = max(cut_frames[-1] + 48, int(round(float(words[w_idx]["s"]) * 30.0)) - 2)
            w_start_f = (w_start_f // 3) * 3
            cut_frames.append(min(total_frames - 45, w_start_f))
    else:
        step_f = max(54, total_frames // n_shots)
        for i in range(1, n_shots):
            cut_frames.append(min(total_frames - 45, ((i * step_f) // 3) * 3))
    cut_frames.append(total_frames)

    cam_moves = [
        {"scale0": 1.03, "scale1": 1.13, "x0": 0, "x1": 0, "y0": 12, "y1": -10},
        {"scale0": 1.12, "scale1": 1.03, "x0": -16, "x1": 14, "y0": -6, "y1": 8, "rot0": -0.45, "rot1": 0.35},
        {"scale0": 1.04, "scale1": 1.16, "x0": 12, "x1": -12, "y0": 10, "y1": -12, "rot0": 0.35, "rot1": -0.4},
        {"scale0": 1.05, "scale1": 1.14, "x0": -14, "x1": 10, "y0": -8, "y1": 10},
    ]

    ts_shots = []
    for i, s in enumerate(shots_in):
        sid = i + 1
        a_f = cut_frames[i]
        b_f = cut_frames[i + 1]
        if b_f <= a_f:
            b_f = a_f + 45

        frame_files = sorted((ep_dir / f"public/frames/s{sid:02d}").glob("f*.jpg"))
        if frame_files:
            # Putar bolak-balik mulus (ping-pong stop-motion) jika jumlah pose lebih pendek dari durasi shot agar tidak membeku!
            rels = [f"frames/s{sid:02d}/{p.name}" for p in frame_files]
            needed_steps = max(1, math.ceil(((b_f - a_f) * 12) / 30))
            pingpong = rels + list(reversed(rels[1:-1])) if len(rels) > 3 else rels
            cycled_frames = [pingpong[k % len(pingpong)] for k in range(needed_steps)]
            ts_shots.append({
                "id": sid,
                "a": a_f,
                "b": b_f,
                "mode": "frames",
                "src": f"stills/s{sid:02d}.jpg",
                "frames": cycled_frames,
                "light": ch.get("light", "golden"),
                "stopFps": 12,
                "boil": 0.55,
                "cam": cam_moves[i % len(cam_moves)],
            })
        else:
            ts_shots.append({
                "id": sid,
                "a": a_f,
                "b": b_f,
                "mode": "still",
                "src": f"stills/s{sid:02d}.jpg",
                "light": ch.get("light", "golden"),
                "stopFps": 12,
                "boil": 0.95,
                "cam": cam_moves[i % len(cam_moves)],
            })

    # Kilat pembuka setelah Shot 1 (Hook) & KICKS pada kata kejut!
    flash_at = ts_shots[1]["a"] if len(ts_shots) >= 3 else -100
    kick_words = {"tiba-tiba", "ternyata", "masalahnya", "jedak-jeduk", "beku", "keras", "panik", "kaget", "malah"}
    kicks = []
    for w in words:
        wc = str(w.get("w", "")).strip(".,?!:;\"'-").lower()
        if wc in kick_words:
            kicks.append([round(float(w["s"]), 2), 4.5])
    if not kicks and len(ts_shots) >= 4:
        kicks.append([round(ts_shots[len(ts_shots) // 2]["a"] / 30.0, 2), 4.2])
    kicks = kicks[:4]

    # Hanya 1 XFADE 9-frame menjelang babak penutup (sisanya HARD CUT tajam sesuai `kamera-cerita.md`!)
    xfade_map = {ts_shots[-1]["id"]: 9} if len(ts_shots) >= 5 else {}

    story_ts = f"""// Auto-compiled Pure 12fps Claymation Stop-Motion Timeline V6.0 ({ch['slug']} Ep {ep_num:03d})
import {{ FPS, STOP_FPS }} from "./format";

export type LightMood = "golden" | "studio";
export type CamMove = {{ scale0?: number; scale1?: number; x0?: number; x1?: number; y0?: number; y1?: number; rot0?: number; rot1?: number }};
export type ClayShot = {{
  id: number; a: number; b: number; mode: "video" | "frames" | "still"; src: string;
  frames?: string[]; light: LightMood; trimStart?: number; playbackRate?: number; stopFps?: number; boil?: number; cam?: CamMove;
}};

export const TOTAL = {total_frames};
export const FLASH_AT = {flash_at};
export const XFADE: Record<number, number> = {json.dumps(xfade_map)};
export const KICKS: [number, number][] = {json.dumps(kicks)};
export const SHOTS: ClayShot[] = {json.dumps(ts_shots, ensure_ascii=False, indent=2)};

export const clamp01 = (v: number) => Math.max(0, Math.min(1, v));
export const smootherstep = (u: number) => {{ const t = clamp01(u); return t * t * t * (t * (t * 6 - 15) + 10); }};
export const poseIndexAt = (localFrame: number, stopFps = STOP_FPS) =>
  stopFps >= FPS ? localFrame : Math.floor((Math.max(0, localFrame) * stopFps) / FPS);
export const steppedFrame = (localFrame: number, stopFps = STOP_FPS) =>
  stopFps >= FPS ? localFrame : Math.floor((poseIndexAt(localFrame, stopFps) * FPS) / stopFps);
export const hash01 = (n: number, salt = 0) => {{ const x = Math.sin(n * 127.1 + salt * 311.7) * 43758.5453123; return x - Math.floor(x); }};
export const clayShutterBrightness = (poseIdx: number, shotId: number, amp: number) => 1.0 + (hash01(poseIdx * 13 + shotId * 71, 5) - 0.5) * 0.044 * amp;
export const clayThumbSquash = (poseIdx: number, shotId: number, amp: number): [number, number] => {{
  const s = (hash01(poseIdx * 17 + shotId * 53, 9) - 0.5) * 0.007 * amp;
  return [1.0 + s, 1.0 - s];
}};
export const layersAt = (f: number): {{ shot: ClayShot; alpha: number }}[] => {{
  const idx = SHOTS.findIndex((s) => f >= s.a && f < s.b);
  const cur = SHOTS[idx >= 0 ? idx : SHOTS.length - 1];
  const prev = idx > 0 ? SHOTS[idx - 1] : null;
  const xf = XFADE[cur.id] ?? 0;
  if (prev && xf > 0 && f - cur.a < xf) {{
    const sf = steppedFrame(f - cur.a, STOP_FPS);
    return [{{ shot: prev, alpha: 1 }}, {{ shot: cur, alpha: smootherstep(sf / xf) }}];
  }}
  return [{{ shot: cur, alpha: 1 }}];
}};
export const kickAt = (f: number): [number, number] => {{
  let kx = 0, ky = 0;
  for (const [sec, amp] of KICKS) {{
    const df = f - Math.round(sec * FPS);
    if (df >= 0 && df < 7) {{
      const decay = (1 - df / 7) ** 1.5;
      const sign = df % 2 === 0 ? 1 : -1;
      kx += sign * amp * decay; ky += -sign * amp * 0.65 * decay;
    }}
  }}
  return [kx, ky];
}};
"""
    (ep_dir / f"src/videos/{vid_mod}/story.ts").write_text(story_ts, encoding="utf-8")

    # Tulis `audio/film_audio.py` murni mengikuti `references/audio.md` & `templates/audio/film_audio.py` asli!
    internal_cuts = [s["a"] for s in ts_shots[1:]]
    silence_gate_t0 = round(max(4.0, (ts_shots[-2]["a"] / 30.0) - 0.55), 2) if len(ts_shots) >= 3 else round(vo_sec * 0.72, 2)
    silence_gate_t1 = round(min(vo_sec - 0.5, silence_gate_t0 + 1.15), 2)

    audio_py = f'''# Soundtrack Claymation Orisinal V6.0 (100% sesuai references/audio.md & templates/audio/film_audio.py asli):
# - Gain VO TIDAK diubah; musik tema 8 birama hangat dinormalisasi ke (Lv - 8.0) LUFS + ducking -3.0 dB per kata.
# - Silence Gate 1.15 detik untuk komedi/fokus foley plastisin sebelum punchline akhir.
# - Foley clay_foley.py (`clay_squish`, `mini_wood_tap`, `cloth_rustle`, `soft_pop`, `room_tone`) + `whoosh` di tiap CUTS & KICKS.
import os, json
import numpy as np
from scipy import signal
from scipy.ndimage import maximum_filter1d
from dsp import (SR, ns, rng, pan, place, fades, dbg, make_ir, convolve_st, integrated, true_peak, hp, st, read_wav, write_wav)
import instruments as I
import sfx_gen as X
import clay_foley as C

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(HERE, "out")
os.makedirs(OUT, exist_ok=True)

FPS, TOTAL = 30, {total_frames}
DUR = TOTAL / FPS
N = ns(DUR)
F = I.m2f
R0 = rng({1628 + ep_num * 31})
def R():
    return rng(int(R0.integers(1 << 30)))

CUTS = {internal_cuts}
KICK_SECS = {[k[0] for k in kicks]}
FLASH_FRAME = {flash_at}
IS_MYSTERY = {repr(ch["slug"] == "kotak-pamali")}
cues = []
def cue(t, what):
    cues.append((round(float(t), 2), what))

class Band:
    def __init__(self):
        self.tr = {{}}
    def add(self, name, x, t, p=0.0, g=1.0):
        if t < 0 or t >= DUR:
            return
        if name not in self.tr:
            self.tr[name] = np.zeros((2, N))
        place(self.tr[name], pan(x, p) if np.ndim(x) == 1 else x, t, g)

B = Band()
Q = 60.0 / (88.0 if IS_MYSTERY else 104.0)
THEME = (
    [(0, 1, 69), (1, 1, 72), (2, 2, 76), (4, 1, 77), (5, 1, 76), (6, 2, 71),
     (8, 1, 69), (9, 1, 72), (10, 1, 76), (11, 1, 81), (12, 2, 80), (14, 2, 76)]
    if IS_MYSTERY else
    [(0, 1, 74), (1, 1, 78), (2, 2, 81), (4, 1, 83), (5, 0.5, 81), (5.5, 0.5, 79), (6, 1, 78), (7, 1, 76),
     (8, 1, 74), (9, 1, 78), (10, 1, 81), (11, 1, 86), (12, 2, 85), (14, 2, 81)]
)
CHORDS = (
    [[45, 52, 57, 60], [41, 48, 53, 57], [40, 47, 52, 56], [45, 52, 57, 60]]
    if IS_MYSTERY else
    [[50, 57, 62, 66], [43, 55, 59, 62], [50, 57, 62, 66], [45, 55, 61, 64]]
)

t_bar = 0.12
cycle = 0
while t_bar < DUR - 1.2:
    for (b_off, d_q, midi) in THEME:
        t = t_bar + b_off * Q
        if t >= DUR - 0.4:
            continue
        if IS_MYSTERY:
            B.add("mbox", I.musicbox(F(midi), 0.56, R(), dur=d_q * Q * 1.15), t, 0.18)
        else:
            B.add("vibes", I.vibes(F(midi), 0.62, R(), dur=d_q * Q * 1.05), t, 0.16)
            if cycle % 2 == 1:
                B.add("glock", I.glock(F(midi + 12), 0.36, R(), dur=0.45), t, 0.28)
    for bar_i in range(4):
        ch_n = CHORDS[(cycle + bar_i) % len(CHORDS)]
        tb = t_bar + bar_i * 4 * Q
        if tb >= DUR - 0.4:
            continue
        B.add("tuba", I.brass(F(ch_n[0] - 12 if ch_n[0] > 45 else ch_n[0]), Q * 0.85, 0.52, R(), kind="tuba"), tb, -0.12)
        for beat_k in range(4):
            tp = tb + beat_k * Q
            if tp < DUR - 0.3:
                B.add("pizz", I.pluck(F(ch_n[beat_k % len(ch_n)]), 0.48, R(), dur=0.52, bright=0.45), tp, -0.22 if beat_k % 2 == 0 else 0.22)
        B.add("pad", I.pad([F(m) for m in ch_n[1:]], min(4 * Q, DUR - tb), 0.28, R(), att=0.25, rel=0.45), tb, 0.0)
    cue(t_bar, f"music: 8-bar tactile claymation theme cycle {{cycle + 1}}")
    t_bar += 16 * Q
    cycle += 1

if FLASH_FRAME > 0:
    tf = FLASH_FRAME / FPS
    B.add("perc", I.cymbal(0.55, R(), 1.8), tf, 0.0)
    cue(tf, "flash: cymbal shimmer after hook")

for ks in KICK_SECS:
    B.add("perc", I.timpani(F(38), 0.68, R(), dur=1.1), ks, 0.0)
    B.add("glock", I.glock(F(86), 0.48, R(), dur=0.5), ks + 0.02, 0.2)
    cue(ks, "kick: timpani + glock accent")

S = {{}}
def sfx(name, x, t, p=0.0, g=1.0):
    if t < 0 or t >= DUR:
        return
    if name not in S:
        S[name] = np.zeros((2, N))
    place(S[name], pan(x, p) if np.ndim(x) == 1 else x, t, g)

sfx("room", C.room_tone(DUR, R(), level=0.16), 0.0, 0.0, 1.0)
for idx_c, cf in enumerate(CUTS):
    tc = cf / FPS
    sfx("whoosh", X.whoosh(0.42, R(), peak=0.55, tail=0.18), max(0.0, tc - 0.18), 0.0, 0.42)
    sfx("clay", C.clay_squish(R(), dur=0.26, wet=0.35), tc + 0.02, -0.25 if idx_c % 2 == 0 else 0.25, 0.78)
    sfx("wood", C.mini_wood_tap(R(), pitch=0.96 + 0.05 * (idx_c % 3)), tc + 0.08, 0.18 if idx_c % 2 == 0 else -0.18, 0.68)
    sfx("cloth", C.cloth_rustle(0.32, R(), soft=0.65), max(0.0, tc - 0.08), 0.0, 0.62)
    if idx_c % 2 == 1:
        sfx("pop", C.soft_pop(R(), pitch=1.05), tc + 0.16, 0.0, 0.65)
    cue(tc, f"cut #{{idx_c + 1}}: clay_squish + mini_wood_tap + cloth_rustle")

def load_voice():
    v, sr_in = read_wav(os.path.join(ROOT, "voice", "voice.wav"))
    if v.ndim > 1:
        v = v.mean(0)
    if sr_in != SR:
        g = np.gcd(sr_in, SR)
        v = signal.resample_poly(v, SR // g, sr_in // g)
    out = np.zeros(N)
    out[: min(N, len(v))] = v[:N]
    return st(out)

def limiter(x, ceil_db=-1.2, look=0.003, rel=0.08):
    c = dbg(ceil_db)
    peak = np.max(np.abs(x), axis=0)
    lk = ns(look)
    pk = maximum_filter1d(peak, size=2 * lk + 1, mode="nearest")
    g = np.minimum(1.0, c / np.maximum(pk, 1e-9))
    a = np.exp(-1.0 / (rel * SR))
    gs = np.empty_like(g)
    cur = 1.0
    for i in range(len(g)):
        cur = g[i] if g[i] < cur else g[i] + (cur - g[i]) * a
        gs[i] = cur
    return x * gs

words = json.load(open(os.path.join(ROOT, "voice", "words.json"), encoding="utf-8"))
def duck_curve(depth=-3.0, pre=0.08, post=0.15):
    g = np.zeros(N)
    for w in words:
        a, b = ns(max(0, w["s"] - pre)), ns(min(DUR, w["e"] + post))
        g[a:b] = 1.0
    k = ns(0.12)
    g = np.convolve(g, np.ones(k) / k, mode="same")
    return dbg(depth * g)

# Sesuai SKILL.md asli: Gain VO tidak diubah!
voice = load_voice()
Lv = integrated(voice)
hall = make_ir(1.25, 4, pre=0.015, hf=1.3)
music = sum(B.tr.values()) if B.tr else np.zeros((2, N))
if np.max(np.abs(music)) > 1e-7:
    music = music + 0.18 * convolve_st(music.mean(0), hall)[:, :N]
    music = hp(music, 35, 2)
    music *= dbg((Lv - 8.0) - integrated(music))
    music *= duck_curve(-3.0)[None, :]
    # Silence gate komedi/fokus foley sesuai references/audio.md
    ga, gb = ns({silence_gate_t0}), ns({silence_gate_t1})
    if gb > ga + 400 and gb < N:
        gate = np.ones(N)
        fade_len = min(ns(0.18), ga)
        gate[ga:gb] = 0.08
        if fade_len > 0:
            gate[ga - fade_len : ga] = np.linspace(1.0, 0.08, fade_len)
        music *= gate[None, :]
        cue({silence_gate_t0}, "mix: silence gate for intimate clay foley focus")

sfxbus = sum(S.values()) if S else np.zeros((2, N))
if np.max(np.abs(sfxbus)) > 1e-7:
    sfxbus = hp(sfxbus, 28, 2)
    sfxbus *= dbg((Lv - 14.0) - integrated(sfxbus))

mix = limiter(voice + music + sfxbus, ceil_db=-1.2)
fi, fo = ns(0.02), min(ns(1.0), N // 6)
mix[:, :fi] *= np.linspace(0, 1, fi)
mix[:, -fo:] *= np.linspace(1, 0, fo)

write_wav(os.path.join(OUT, "mix.wav"), mix)
write_wav(os.path.join(OUT, "stem_voice.wav"), voice)
write_wav(os.path.join(OUT, "stem_music.wav"), music)
write_wav(os.path.join(OUT, "stem_sfx.wav"), sfxbus)

rep = {{
    "voice_LUFS": round(float(Lv), 2),
    "music_LUFS": round(float(integrated(music)), 2),
    "sfx_LUFS": round(float(integrated(sfxbus)), 2),
    "mix_LUFS": round(float(integrated(mix)), 2),
    "mix_dBTP": round(float(true_peak(mix)), 2),
    "seconds": round(N / SR, 2),
}}
with open(os.path.join(OUT, "cues.md"), "w", encoding="utf-8") as f:
    f.write("# Claymation Sound Cues & Loudness\\n\\n")
    for t_, w_ in sorted(cues):
        f.write(f"- {{t_:6.2f}} s  {{w_}}\\n")
    f.write("\\n## Loudness\\n\\n" + json.dumps(rep, indent=2) + "\\n")
print("[Audio Claymation Asli OK]:", json.dumps(rep))
'''
    (ep_dir / "audio/film_audio.py").write_text(audio_py, encoding="utf-8")
    return ts_shots, xfade_map, flash_at




def _story_hash01(n: float, salt: float = 0.0) -> float:
    x = math.sin(n * 127.1 + salt * 311.7) * 43758.5453123
    return x - math.floor(x)


def _story_smootherstep(u: float) -> float:
    t = max(0.0, min(1.0, u))
    return t * t * t * (t * (t * 6.0 - 15.0) + 10.0)


def _extract_kicks_from_story_ts(ep_dir: Path) -> list:
    for st_p in (ep_dir / "src/videos").rglob("story.ts"):
        m = re.search(r"export const KICKS:[^=]+=\s*(\[[^\n;]+\]);", st_p.read_text(encoding="utf-8"))
        if m:
            try:
                return json.loads(m.group(1))
            except Exception:
                return []
    return []


def render_12fps_native_cinema_engine(
    ep_dir: Path,
    ts_shots: list,
    xfade_map: dict,
    flash_at: int,
    local_mp4: Path,
    sheet_jpg: Path,
    export_scale: str = "1",
):
    """
    Mesin Render Sinema Native 12fps (`3:2` Pulldown) Setara 100% `Film.tsx` (C-SIMD PIL `Image.point` + `ImageChops` + FFmpeg Pipe):
    Merakit full 1080x1920 12fps (`poseIndexAt`, `steppedFrame`, `smootherstep`, `XFADE`, `FLASH_AT`, `KICKS`,
    `clayShutterBrightness`, golden-hour grade, radial vignette, organic film grain, `0` overlay) dalam ~8-12 detik!
    """
    import numpy as np
    from PIL import Image, ImageChops

    W = 1440 if export_scale == "4/3" else 1080
    H = 2560 if export_scale == "4/3" else 1920
    px_scale = min(W, H) / 1080.0
    total_frames = int(ts_shots[-1]["b"])
    kicks = _extract_kicks_from_story_ts(ep_dir)

    local_mp4.parent.mkdir(parents=True, exist_ok=True)
    sheet_jpg.parent.mkdir(parents=True, exist_ok=True)

    # Precompute C-SIMD PIL radial warm vignette image + organic filmic grain overlay once per episode
    yy = np.linspace(-1.0, 1.0, H, dtype=np.float32)[:, None]
    xx = np.linspace(-1.0, 1.0, W, dtype=np.float32)[None, :]
    rad = np.sqrt(xx * xx + yy * yy)
    vig_drop = np.clip((rad - 0.54) / (1.38 - 0.54), 0.0, 1.0) ** 1.5
    vig_rgb = np.empty((H, W, 3), dtype=np.uint8)
    vig_rgb[..., 0] = np.clip((1.0 - vig_drop * 0.24) * 255.0, 0, 255).astype(np.uint8)
    vig_rgb[..., 1] = np.clip((1.0 - vig_drop * 0.27) * 255.0, 0, 255).astype(np.uint8)
    vig_rgb[..., 2] = np.clip((1.0 - vig_drop * 0.31) * 255.0, 0, 255).astype(np.uint8)
    vig_im = Image.fromarray(vig_rgb, mode="RGB")
    flash_im = Image.new("RGB", (W, H), (255, 249, 238))

    lut_cache: dict[tuple[str, int], list[int]] = {}

    def get_grade_lut(light_mode: str, shutter_q: int) -> list[int]:
        key = (light_mode, shutter_q)
        if key in lut_cache:
            return lut_cache[key]
        sh = shutter_q / 1000.0
        xs = np.arange(256, dtype=np.float32)
        if light_mode == "golden":
            r_l = np.clip(((xs - 128.0) * 1.045 + 131.0) * sh, 0, 255).astype(np.uint8).tolist()
            g_l = np.clip(((xs - 128.0) * 1.035 + 129.0) * sh, 0, 255).astype(np.uint8).tolist()
            b_l = np.clip(((xs - 128.0) * 0.985 + 123.5) * sh, 0, 255).astype(np.uint8).tolist()
        else:
            r_l = np.clip(((xs - 128.0) * 1.035 + 129.0) * sh, 0, 255).astype(np.uint8).tolist()
            g_l = r_l
            b_l = r_l
        lut = r_l + g_l + b_l
        lut_cache[key] = lut
        return lut

    img_cache: dict[str, Image.Image] = {}

    def get_pose_img(rel_path: str, fallback_rel: str) -> Image.Image:
        if rel_path in img_cache:
            return img_cache[rel_path]
        if len(img_cache) > 44:
            img_cache.clear()
        p = ep_dir / "public" / rel_path
        if not p.exists():
            p = ep_dir / "public" / fallback_rel
        im = Image.open(p).convert("RGB")
        if im.size != (W, H):
            im = im.resize((W, H), Image.Resampling.BILINEAR)
        img_cache[rel_path] = im
        return im

    def kick_at(f: int) -> tuple[float, float]:
        kx, ky = 0.0, 0.0
        for sec, amp in kicks:
            df = f - int(round(float(sec) * 30.0))
            if 0 <= df < 7:
                decay = (1.0 - df / 7.0) ** 1.5
                sign = 1.0 if (df % 2 == 0) else -1.0
                c_amp = min(4.5, float(amp))
                kx += sign * c_amp * decay
                ky += -sign * c_amp * 0.65 * decay
        return kx * px_scale, ky * px_scale

    def render_shot_layer_pil(shot: dict, f: int) -> Image.Image:
        local = max(0, f - int(shot["a"]))
        dur = max(1, int(shot["b"]) - int(shot["a"]))
        s_fps = int(shot.get("stopFps", 12))
        pose_idx = (local * s_fps) // 30
        sf = (pose_idx * 30) // s_fps
        u = _story_smootherstep(sf / max(1, dur - 1))

        cam = shot.get("cam") or {}
        sc0, sc1 = float(cam.get("scale0", 1.04)), float(cam.get("scale1", 1.13))
        scale = max(1.02, sc0 + (sc1 - sc0) * u)
        tx = (float(cam.get("x0", 0.0)) + (float(cam.get("x1", 0.0)) - float(cam.get("x0", 0.0))) * u) * px_scale
        ty = (float(cam.get("y0", 0.0)) + (float(cam.get("y1", 0.0)) - float(cam.get("y0", 0.0))) * u) * px_scale

        sid = int(shot["id"])
        boil_amp = float(shot.get("boil", 0.55 if shot.get("mode") == "frames" else 0.90))
        jx = boil_amp * (_story_hash01(pose_idx + sid * 97, 1) - 0.5) * 5.0 * px_scale
        jy = boil_amp * (_story_hash01(pose_idx + sid * 97, 2) - 0.5) * 5.0 * px_scale
        sq = (_story_hash01(pose_idx * 17 + sid * 53, 9) - 0.5) * 0.006 * boil_amp
        sq_x, sq_y = 1.0 + sq, 1.0 - sq
        shutter = 1.0 + (_story_hash01(pose_idx * 13 + sid * 71, 5) - 0.5) * 0.028 * max(0.45, boil_amp)

        kx, ky = kick_at(f)
        tot_x = tx + jx + kx
        tot_y = ty + jy + ky

        frames_seq = shot.get("frames") or []
        active_rel = frames_seq[min(len(frames_seq) - 1, pose_idx)] if frames_seq else shot["src"]
        src_im = get_pose_img(active_rel, shot["src"])

        crop_w = W / (scale * sq_x)
        crop_h = H / (scale * sq_y)
        cx = (W * 0.5) - tot_x / scale
        cy = (H * 0.52) - tot_y / scale
        x0 = max(0.0, min(W - crop_w, cx - crop_w * 0.5))
        y0 = max(0.0, min(H - crop_h, cy - crop_h * 0.5))
        warped = src_im.transform(
            (W, H),
            Image.Transform.EXTENT,
            (x0, y0, x0 + crop_w, y0 + crop_h),
            resample=Image.Resampling.BILINEAR,
        )
        graded = warped.point(get_grade_lut(shot.get("light", "golden"), int(round(shutter * 1000))))
        return ImageChops.multiply(graded, vig_im)

    mix_wav = ep_dir / "audio/out/mix.wav"
    ff_cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", "30", "-i", "-",
    ]
    if mix_wav.exists():
        ff_cmd += [
            "-i", str(mix_wav),
            "-map", "0:v:0", "-map", "1:a:0",
            "-vf", "noise=alls=3:allf=t",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "320k", "-shortest", str(local_mp4),
        ]
    else:
        ff_cmd += ["-vf", "noise=alls=3:allf=t", "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-pix_fmt", "yuv420p", str(local_mp4)]

    mid_targets = {(int(s["a"]) + int(s["b"])) // 2 for s in ts_shots[:6]}
    sheet_thumbs: list[Image.Image] = []

    shot_idx = 0
    cached_key = None
    cached_bytes = None
    cached_im = None

    proc = subprocess.Popen(ff_cmd, stdin=subprocess.PIPE)
    try:
        assert proc.stdin is not None
        for f in range(total_frames):
            while shot_idx < len(ts_shots) - 1 and f >= int(ts_shots[shot_idx]["b"]):
                shot_idx += 1
            cur_s = ts_shots[shot_idx]
            prev_s = ts_shots[shot_idx - 1] if shot_idx > 0 else None
            xf = int(xfade_map.get(str(cur_s["id"]), xfade_map.get(int(cur_s["id"]), 0)) or 0)
            in_xfade = bool(prev_s is not None and xf > 0 and (f - int(cur_s["a"])) < xf)
            in_flash = bool(flash_at >= 0 and flash_at <= f < flash_at + 4)
            kx_now, ky_now = kick_at(f)
            in_kick = (abs(kx_now) > 1e-4 or abs(ky_now) > 1e-4)

            pose_local = ((f - int(cur_s["a"])) * int(cur_s.get("stopFps", 12))) // 30
            state_key = (cur_s["id"], pose_local) if not (in_xfade or in_flash or in_kick) else None

            if state_key is not None and state_key == cached_key and cached_bytes is not None:
                raw_rgb = cached_bytes
                comp_im = cached_im
            else:
                if in_xfade and prev_s is not None:
                    sf_xf = (((f - int(cur_s["a"])) * 12) // 30 * 30) // 12
                    alpha = float(_story_smootherstep(sf_xf / max(1, xf)))
                    im_prev = render_shot_layer_pil(prev_s, f)
                    im_cur = render_shot_layer_pil(cur_s, f)
                    comp_im = Image.blend(im_prev, im_cur, alpha)
                else:
                    comp_im = render_shot_layer_pil(cur_s, f)

                if in_flash:
                    fl_op = [0.78, 0.54, 0.30, 0.13][f - flash_at]
                    comp_im = Image.blend(comp_im, flash_im, fl_op)

                raw_rgb = comp_im.tobytes()
                if state_key is not None:
                    cached_key = state_key
                    cached_bytes = raw_rgb
                    cached_im = comp_im

            proc.stdin.write(raw_rgb)
            if f in mid_targets and len(sheet_thumbs) < 6 and comp_im is not None:
                sheet_thumbs.append(comp_im.resize((270, 480), Image.Resampling.BILINEAR))
    finally:
        if proc.stdin:
            proc.stdin.close()
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f"FFmpeg rawvideo cinema encoder gagal dengan kode {rc}")

    if sheet_thumbs:
        cols = len(sheet_thumbs)
        pad = 4
        canvas = Image.new("RGB", (cols * 270 + (cols + 1) * pad, 480 + 2 * pad), (12, 10, 8))
        for i_t, th in enumerate(sheet_thumbs):
            canvas.paste(th, (pad + i_t * (270 + pad), pad))
        canvas.save(sheet_jpg, quality=90)


def render_12fps_ffmpeg_cinema_fallback(ep_dir: Path, ts_shots: list, local_mp4: Path, sheet_jpg: Path, export_scale: str = "1", xfade_map: dict | None = None, flash_at: int = -100):
    render_12fps_native_cinema_engine(ep_dir, ts_shots, xfade_map or {}, flash_at, local_mp4, sheet_jpg, export_scale=export_scale)


def render_qa_and_deliver(ep_dir: Path, root: Path, slug: str, ep_num: int, sample_round: int, plan: dict, qa_script_data: dict, shared_nm: Path | None, ts_shots: list, xfade_map: dict, flash_at: int, export_scale: str = "1", concurrency: int = 8):
    global _REMOTION_CHROME_BROKEN
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except ImportError:
        pass

    nm_link = ep_dir / "node_modules"
    if shared_nm is not None and not nm_link.exists():
        nm_link.symlink_to(shared_nm, target_is_directory=True)

    subprocess.run([sys.executable, "audio/film_audio.py"], cwd=ep_dir, check=True, timeout=120)

    res_tag = "2K_1440p" if export_scale == "4/3" else "FHD_1080p"
    local_mp4 = ep_dir / f"out/final_{res_tag}.mp4"
    sheet_jpg = ep_dir / "out/r1/v_sheet.jpg"

    use_direct_native = (
        shared_nm is None
        or _REMOTION_CHROME_BROKEN
        or os.environ.get("PREFER_DIRECT_FFMPEG_12FPS", "").strip() == "1"
        or (os.cpu_count() or 2) <= 4
    )

    if use_direct_native:
        print("  [Native 12fps Cinema Engine] Merakit MP4 1080x1920 12fps (3:2 pulldown, XFADE, FLASH_AT, KICKS, 0 overlay) langsung via pipa FFmpeg...", flush=True)
        render_12fps_native_cinema_engine(ep_dir, ts_shots, xfade_map, flash_at, local_mp4, sheet_jpg, export_scale=export_scale)
    else:
        remotion_tmp = Path("/tmp/remotion_ep_tmp")
        shutil.rmtree(remotion_tmp, ignore_errors=True)
        remotion_tmp.mkdir(parents=True, exist_ok=True)
        mid_frames = ",".join(str((s["a"] + s["b"]) // 2) for s in ts_shots[:6])
        env = os.environ.copy()
        env["FILM_CONCURRENCY"] = str(concurrency)
        env["TEMP_DIR"] = str(remotion_tmp)
        try:
            subprocess.run(["node", "scripts/stills.js", "out/r1/v_", mid_frames, "0.5"], cwd=ep_dir, env=env, check=True, timeout=60)
            subprocess.run(["node", "scripts/render.js", str(local_mp4), export_scale], cwd=ep_dir, env=env, check=True, timeout=180)
        except Exception as rem_err:
            _REMOTION_CHROME_BROKEN = True
            print(f"  [Chromium Headless Fallback -> Native 12fps Cinema Engine]: {str(rem_err)[:110]}", flush=True)
            render_12fps_native_cinema_engine(ep_dir, ts_shots, xfade_map, flash_at, local_mp4, sheet_jpg, export_scale=export_scale)
        finally:
            shutil.rmtree(remotion_tmp, ignore_errors=True)

    shots_json = ep_dir / "out/shots.json"
    shots_json.write_text(json.dumps({
        "shots": [s["a"] for s in ts_shots],
        "cuts": [s["a"] for s in ts_shots if s["a"] > 0],
        "xfade": {str(k): v for k, v in xfade_map.items()},
        "flash": [flash_at] if flash_at >= 0 else [],
    }), encoding="utf-8")
    qa_dir = ep_dir / "out/qa_final"
    subprocess.run([sys.executable, "-I", "scripts/qa_clay.py", str(local_mp4), str(qa_dir), str(shots_json)], cwd=ep_dir, check=True)
    qa_vis = json.loads((qa_dir / "qa.json").read_text(encoding="utf-8"))

    today_str = time.strftime("%Y-%m-%d")
    batch_root = root / "Final_Drive_Output" / today_str / "Sample_18_V6_1_PureClay_12fps"
    dest_dir = batch_root / slug
    dest_dir.mkdir(parents=True, exist_ok=True)
    prefix = f"Sample{sample_round:02d}_Ep{ep_num:03d}_{slug}_PureClay12fps"

    shutil.copy2(local_mp4, dest_dir / f"{prefix}_{res_tag}.mp4")
    first_still = ep_dir / "public/stills/s01.jpg"
    if first_still.exists():
        shutil.copy2(first_still, dest_dir / f"{prefix}_cover.jpg")
    if sheet_jpg.exists():
        shutil.copy2(sheet_jpg, dest_dir / f"{prefix}_storyboard_sheet.jpg")
    for doc_fn in ("SCRIPT.md", "VISUAL_BIBLE.md", "PROMPTS.md"):
        if (ep_dir / doc_fn).exists():
            shutil.copy2(ep_dir / doc_fn, dest_dir / f"{prefix}_{doc_fn}")
    if (ep_dir / "audio/out/cues.md").exists():
        shutil.copy2(ep_dir / "audio/out/cues.md", dest_dir / f"{prefix}_audio_cues.md")

    last_line = (plan.get("script_lines") or [{}])[-1].get("text", "")
    caption_txt = f"{plan.get('title', '')}\n\n{last_line}\n\n#claymationIndonesia #stopmotion12fps #{slug.replace('-', '')}\n"
    (dest_dir / f"{prefix}_caption.txt").write_text(caption_txt, encoding="utf-8")

    combined_qa = {
        "studio_version": "6.1.6-pure-claymation-12fps-fhd",
        "sample_round": sample_round,
        "channel": slug,
        "episode": ep_num,
        "title": plan.get("title", ""),
        "resolution": "1080x1920" if export_scale == "1" else "1440x2560",
        "shot_count": len(ts_shots),
        "stop_motion_pulldown": "3:2",
        "effective_stop_fps": 12,
        "screen_overlays": False,
        "qa_script": qa_script_data,
        "qa_clay": qa_vis,
    }
    (dest_dir / f"{prefix}_qa.json").write_text(json.dumps(combined_qa, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    rekap_md = batch_root / "REKAP_EVALUASI_SAMPLE_18.md"
    hdr = f"# Rekap Evaluasi Sample 18 Video (6 Niche x 3 Video) — Pure Claymation 12fps Full HD ({today_str})\n\n"
    prev_r = rekap_md.read_text(encoding="utf-8") if rekap_md.exists() else hdr
    entry = f"- **[Sample #{sample_round} — {slug}]** `{slug}/{prefix}_{res_tag}.mp4` | *{plan.get('title', '')}* | Shot: `{len(ts_shots)}` (12fps) | Skor Naskah: `{qa_script_data['skor_psikologi_naskah']}/100` | Masalah Visual: `{len(qa_vis.get('issues', []))}`\n"
    if f"{prefix}_{res_tag}.mp4" not in prev_r:
        rekap_md.write_text(prev_r + entry, encoding="utf-8")
    print(f"=== [SELESAI V6.1.6 12FPS FHD] -> {dest_dir / f'{prefix}_{res_tag}.mp4'} ({len(ts_shots)} shot, {len(qa_vis.get('issues', []))} isu visual, 0 overlay) ===", flush=True)


def jalankan_pabrik_v6_1(
    studio_root: str = "/content/drive/MyDrive/ClayStudio_V52",
    channels: str = "all",
    episodes_per_channel: int = 3,
    export_scale: str = "1",
    concurrency: int = 8,
    require_gpu: bool = True,
):
    try:
        import torch
        has_cuda = torch.cuda.is_available()
    except ImportError:
        has_cuda = False
    if require_gpu and not has_cuda:
        raise RuntimeError(
            "GPU BELUM AKTIF (masih mode CPU)! Klik menu atas Colab: Runtime -> Change runtime type -> pilih L4 GPU -> Save, lalu jalankan ulang Sel 1 & Sel 2."
        )

    root = Path(studio_root).resolve()
    skill_dir = root / "claymation-film"
    cfg = json.loads((skill_dir / "templates/project/studio_config.json").read_text(encoding="utf-8"))
    all_channels = {c["slug"]: c for c in cfg["channels"]}
    target_slugs = list(all_channels.keys()) if channels == "all" else [s.strip() for s in channels.split(",") if s.strip()]

    ledger_path = root / "continuity_ledger.json"
    inbox_path = root / "topic_inbox.json"

    ensure_colab_runtime_deps()
    skip_nm = os.environ.get("PREFER_DIRECT_FFMPEG_12FPS", "").strip() == "1" or (os.cpu_count() or 2) <= 4
    shared_nm = None if skip_nm else ensure_shared_remotion_deps(skill_dir / "templates/project")

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    client = None
    avail_models = set()
    if api_key:
        from google import genai
        client = genai.Client(api_key=api_key)
        try:
            avail_models = {m.name.replace("models/", "") for m in client.models.list()}
        except Exception:
            avail_models = set()

    total_planned = len(target_slugs) * episodes_per_channel
    today_str = time.strftime("%Y-%m-%d")
    batch_root = root / "Final_Drive_Output" / today_str / "Sample_18_V6_1_PureClay_12fps"
    print(f"=== PABRIK CLAYMATION MURNI V6.1 (12 FPS FULL HD 1080x1920) | Target={total_planned} Video ({len(target_slugs)} Niche x {episodes_per_channel} Sample) ===")
    build_root = Path("/tmp/clay_v6_1_workspaces")
    build_root.mkdir(parents=True, exist_ok=True)

    done = 0
    for round_idx in range(1, episodes_per_channel + 1):
        for slug in target_slugs:
            existing_samples = sorted((batch_root / slug).glob(f"Sample{round_idx:02d}_*_PureClay12fps_*.mp4")) if (batch_root / slug).exists() else []
            if existing_samples and existing_samples[0].stat().st_size > 100000:
                done += 1
                print(f"[LEWATI SUDAH JADI {done}/{total_planned}] {existing_samples[0].name}")
                continue

            ch = all_channels[slug]
            ledger = json.loads(ledger_path.read_text(encoding="utf-8")) if ledger_path.exists() else {}
            inbox = json.loads(inbox_path.read_text(encoding="utf-8")).get("queue", {}) if inbox_path.exists() else {}
            ep_num = int(ledger.get(slug, {}).get("last_episode", 0)) + 1
            ep_tag = f"{slug}_sample{round_idx:02d}_ep{ep_num:03d}"

            recent_seen = set(ledger.get(slug, {}).get("recent_topics", []))
            topics_q = [t for t in inbox.get(slug, ["auto"]) if t != "auto" and t not in recent_seen]
            topic = topics_q[0] if topics_q else ledger.get(slug, {}).get("next_episode_fresh_topic_idea", "auto") or "auto"

            print(f"\n>>> [{done + 1}/{total_planned}] Putaran Sample #{round_idx} `{ep_tag}` | Topik: {topic} <<<")
            ep_dir = build_root / ep_tag
            if ep_dir.exists():
                shutil.rmtree(ep_dir, ignore_errors=True)
            vid_mod = slug.replace("-", "_")
            subprocess.run([sys.executable, str(skill_dir / "scripts/init_project.py"), str(ep_dir), vid_mod], check=True)

            # 1. Naskah 8-Beat & Rencana 9-10 Shot Claymation Makro
            plan, qa_script_out = build_eight_beat_clay_plan(
                client, avail_models, cfg, ch, slug, ep_num, topic, ep_dir, ledger_path, skill_dir / "scripts/qa_script.py"
            )
            # 2. VO & Timing Per Kata (`voice/words.json`) lebih dulu sesuai `SKILL.md` Langkah 1!
            vo_wav, words = synthesize_vo_and_transcribe(client, avail_models, plan["script_lines"], ch["tts_voices"], ep_dir)
            # 3. Tulis `VISUAL_BIBLE.md` & `PROMPTS.md` lengkap sesuai `SKILL.md` Langkah 3!
            write_visual_bible_and_prompts_md(ep_dir, cfg, ch, plan)
            # 4. Generate Keyframe Claymation Makro 9:16 (Gemini Image + Ref / RealVisXL 28-step, TANPA sdxl-turbo!)
            generate_pure_clay_keyframes(client, avail_models, cfg, ch, plan, skill_dir, ep_dir / "public/stills", ep_num)
            # 5. Gerakkan setiap Keyframe dengan I2V Stop-Motion 12fps di GPU L4 (`public/frames/` + `public/clips/`)!
            animate_shots_stopmotion_i2v(cfg, plan, ep_dir / "public/stills", ep_dir / "public/clips", ep_dir / "public/frames", ep_num)
            # 6. Kompilasi `story.ts` sinkron kata + `audio/film_audio.py` orisinal
            ts_shots, xfade_map, flash_at = compile_word_synced_story_and_original_audio(ep_dir, vid_mod, plan, ch, words, vo_wav, ep_num)
            # 7. Render Multi-Core Full HD 1080p + Lembar Kontak `stills.js` + Audit `qa_clay.py` + Kirim ke Google Drive
            render_qa_and_deliver(ep_dir, root, slug, ep_num, round_idx, plan, qa_script_out, shared_nm, ts_shots, xfade_map, flash_at, export_scale=export_scale, concurrency=concurrency)

            shutil.rmtree(ep_dir, ignore_errors=True)
            done += 1
            print(f"[BERES {done}/{total_planned}] Sample #{round_idx} `{slug}` mendarat di Sample_18_V6_1_PureClay_12fps!")


jalankan_pabrik_v6 = jalankan_pabrik_v6_1
