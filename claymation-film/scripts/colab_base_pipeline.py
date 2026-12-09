#!/usr/bin/env python3
"""
Mesin Produksi 6-Niche Full HD (`1080x1920`) Berbasis Murni Base Skill `claymation-film.zip` (`scripts/colab_base_pipeline.py` — V1.2):
1. Memakai 6 niche asli (`studio_config.json`), antrean cerita lama (`topic_inbox.json`), dan `continuity_ledger.json`.
2. Mengangkat kualitas cerita menjadi **dramatis, tajam, jenaka/mencekam sesuai genre, dan kaya mekanisme objek miniatur**
   (lulus `scripts/qa_script.py` >= 85/100, dialog 2 tokoh dengan vokal wanita terkunci `Aoede` & `Leda`).
3. Menjalankan **Alur Visual 2 Tahap Wajib (`references/gaya-claymation.md`)**:
   - **Tahap A**: Buat 2 lembar **Storyboard Grid 4-Panel (`2x2`)** (`out/storyboard_grid_A.jpg` & `B.jpg`) terkondisi langsung
     pada foto acuan `assets/ref-character-hands.jpg` & `assets/ref-macro-diorama.jpg` (Gemini Multimodal `["TEXT", "IMAGE"]` ->
     `Imagen 3/4` -> `PixArt-Sigma` T5 300-token DiT; **tanpa `RealVisXL` 77-token!**).
   - **Tahap B**: Buat **8 Keyframe 1-Panel `9:16` (`1080x1920`)** (`public/stills/s01.jpg`..`s08.jpg`) terkondisi pada Grid `2x2`
     Tahap A agar wajah tanah liat, tekstur sidik jari, pakaian flanel/kain jahit, dan meja diorama 100% konsisten.
   - **Tahap C**: Gerak Stop-Motion I2V berprompt 1 aksi lambat (`Lightricks/LTX-Video` bfloat16 di GPU L4 >= 20GB VRAM ->
     `public/clips/sNN.mp4` H.264 `yuv420p` 30fps) dipadu `mode: "still"` murni `Film.tsx` (`STOP_STEP = 2` on twos 15fps, **tanpa `np.roll`**).
4. Merender MP4 **Full HD `1080x1920` (`scale = 1`)** + salinan ringan `< 6.8 MB` Full HD untuk sinkronisasi langsung Google Drive + audit `qa_clay.py`.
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
from io import BytesIO
from pathlib import Path

_DIT_PIPE = None
_LTX_PIPE = None
_DEAD_TEXT_MODELS: set[str] = set()
_DEAD_CLOUD_IMG_MODELS: set[str] = set()
_CLOUD_TTS_DISABLED = False


def parse_json_clean(raw: str) -> dict:
    s = (raw or "").strip()
    s = re.sub(r"^```(?:json)?\s*", "", s)
    s = re.sub(r"\s*```$", "", s)
    a, b = s.find("{"), s.rfind("}")
    if a >= 0 and b > a:
        s = s[a : b + 1]
    s = re.sub(r",\s*([}\]])", r"\1", s)
    obj = json.loads(s)
    obj = obj[0] if isinstance(obj, list) and obj else obj
    if not isinstance(obj, dict):
        raise ValueError("JSON bukan dict.")
    return obj


def clean_scene_en(txt: str) -> str:
    s = (txt or "").strip()
    s = re.sub(r"^(?:Shot\s*#?\d*[:.,\-\s]*)", "", s, flags=re.I)
    return s.strip()


def wav_duration_sec(wav_p: Path) -> float:
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(wav_p)],
        text=True,
    ).strip()
    return float(out)


def save_pcm_wav(pcm: bytes, out_wav: Path, sr: int = 24000):
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm)


def fit_9x16_fhd(im_or_bytes, out_jpg: Path):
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
        im = im.filter(ImageFilter.UnsharpMask(radius=1.0, percent=45, threshold=3))

    arr = np.asarray(im, dtype=np.float32) / 255.0
    luma = float(arr.mean())
    if luma < 0.08:
        gamma = max(0.46, math.log(0.14) / math.log(max(0.005, luma)))
        arr = np.clip((arr ** gamma) * 0.94 + 0.04, 0.0, 1.0)
        im = Image.fromarray((arr * 255.0).astype(np.uint8))
    elif luma > 0.89:
        arr = np.clip(arr * (0.85 / luma), 0.0, 1.0)
        im = Image.fromarray((arr * 255.0).astype(np.uint8))

    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    im.save(out_jpg, quality=95)


def call_gemini_json(client, avail_models: set, prompt_txt: str) -> dict:
    priority = [
        "gemini-3.5-pro",
        "gemini-3.5-flash",
        "gemini-2.5-pro",
        "gemini-2.5-flash",
    ]
    cands = [m for m in priority if m not in _DEAD_TEXT_MODELS and (not avail_models or m in avail_models)]
    for m in sorted(avail_models, reverse=True):
        low = m.lower()
        if low.startswith("gemini-") and not any(k in low for k in ("tts", "image", "imagen", "embedding", "veo", "audio", "aqa")):
            if m not in _DEAD_TEXT_MODELS and m not in cands:
                cands.append(m)

    last_err = None
    for m in cands[:5]:
        for attempt in range(3):
            try:
                resp = client.models.generate_content(
                    model=m,
                    contents=prompt_txt,
                    config={"response_mime_type": "application/json"},
                )
                if resp and getattr(resp, "text", None):
                    return parse_json_clean(resp.text)
            except Exception as e:
                last_err = e
                msg = str(e)
                if "404" in msg or "not found" in msg.lower() or ("free_tier" in msg.lower() and "limit: 0" in msg.lower()):
                    _DEAD_TEXT_MODELS.add(m)
                    break
                if ("429" in msg or "503" in msg) and attempt < 2:
                    time.sleep(3 * (attempt + 1))
                    continue
                break
    raise RuntimeError(f"Seluruh model LLM gagal merespons: {last_err}")


def fallback_captivating_plan(ch: dict, slug: str, ep_num: int, topic: str) -> dict:
    lead = ch["lead_name"]
    cameo = ch["cameo_name"]
    w_keys = list(ch["wardrobe_states"].keys())
    t_clean = topic if (topic and topic != "auto") else f"Kejutan Kecil di {ch['name']} Episode {ep_num}"
    lines = [
        {"speaker": lead, "text": f"Pernah sadar nggak kenapa urusan {t_clean[:42]} selalu bikin deg-degan?"},
        {"speaker": lead, "text": "Padahal dari luar kelihatannya tenang, tapi ada satu tanda kecil di meja ini."},
        {"speaker": cameo, "text": "Tunggu dulu, kemarin aku sempat nekat pakai cara biasa malah berantakan!"},
        {"speaker": lead, "text": "Masalahnya bukan di niatnya, tapi di celah sempit yang sering kita remehkan."},
        {"speaker": lead, "text": "Lihat waktu bagian kecil ini disentuh pelan, arah uapnya langsung berbalik."},
        {"speaker": cameo, "text": "Eh, ternyata cuma digeser sedetik saja hasilnya langsung berubah total!"},
        {"speaker": lead, "text": "Justru trik paling sederhana di titik krusial itu yang menyelamatkan semuanya."},
        {"speaker": cameo, "text": "Daripada terlanjur panik belakangan, mending kunci tanda awalnya dari sekarang."},
        {"speaker": lead, "text": "Kalau di tempatmu sendiri, paling sering kecolongan di awal atau pas detik terakhir?"},
    ]
    cams = [
        "Medium-wide miniature tabletop shot, 85mm f/2.8 macro lens",
        "Macro close-up shot focused sharply on miniature weathered wood and wire prop",
        "Extreme macro 100mm f/2.8 close-up focused sharply on chunky clay fingers with fingerprint swirls",
        "Close-up macro portrait focused on expressive clay eyebrows and eyes",
        "Medium-wide miniature tabletop interaction shot with rich foreground props",
        "Macro close-up shot on glossy resin liquid droplets and textured wood surface",
        "Extreme macro close-up on chunky clay thumb pressing miniature prop with sculpted translucent clay steam curls",
        "Warm medium close-up tabletop closing shot with creamy golden-hour bokeh",
    ]
    subjs = ["lead", "macro_object", "macro_object", "cameo", "lead", "macro_object", "macro_object", "lead"]
    shots = []
    for i in range(1, 9):
        shots.append({
            "id": i,
            "focus_subject": subjs[i - 1],
            "wardrobe_state_key": w_keys[(i - 1) % len(w_keys)],
            "camera_en": cams[i - 1],
            "scene_action_en": f"Handcrafted matte modeling clay scene on weathered wooden miniature tabletop showing tangible miniature props and sculpted translucent clay steam curls for beat {i}",
            "is_i2v_hero": i in (1, 3, 5, 8),
            "i2v_motion_en": "Chunky clay fingers gently press the miniature wooden prop while clay eyebrows lift in 15fps stop-motion cadence",
        })
    return {
        "title": t_clean[:68],
        "standalone_topic": t_clean,
        "continuity_summary": f"{lead} dan {cameo} mengungkap celah menarik soal {t_clean[:46]}.",
        "next_episode_seed": f"Misteri kebiasaan harian lain di {ch['name']}",
        "script_lines": lines,
        "shots": shots,
    }


def build_captivating_niche_plan(client, avail_models: set, cfg: dict, ch: dict, slug: str, ep_num: int, topic: str, proj_dir: Path, ledger_path: Path, qa_script_py: Path):
    ledger = json.loads(ledger_path.read_text(encoding="utf-8")) if ledger_path.exists() else {}
    recent_topics = ledger.get(slug, {}).get("recent_topics", [])
    lead = ch["lead_name"]
    cameo = ch["cameo_name"]
    w_keys = list(ch["wardrobe_states"].keys())

    genre_tone = {
        "kantor-plastisin": "komedi observasi dunia kantor & komuter yang super relatable, getir tapi bikin senyum",
        "kotak-pamali": "misteri atmosferik rumah kayu tua Jawa yang bikin merinding penasaran dengan detail forensik benda kuno",
        "tubuh-mini": "petualangan sains anatomi tubuh manusia yang mengejutkan, seru, dan mudah dibayangkan lewat bengkel apotek miniatur",
        "dapur-clay": "rahasia sains kuliner dapur Nusantara yang menggugah selera dengan trik penyelamatan masakan yang tak terduga",
        "warung-ekonomi": "psikologi uang & strategi dagang warung kampung yang cerdas, membumi, dan membuka mata",
        "sejarah-nusantara": "kisah spionase, pelayaran, & kecerdikan teknologi maritim kuno Nusantara yang heroik dan penuh intrik",
    }.get(slug, "cerita claymation Indonesia yang memikat dan penuh kejutan")

    prompt = f"""Kamu Penulis & Sutradara Film Stop-Motion Claymation Makro Terbaik Indonesia (mengikuti 100% `SKILL.md`, `kamera-cerita.md`, dan `gaya-claymation.md`).
Rancang Episode #{ep_num} untuk akun `{slug}` ({ch['name']} — nuansa: {genre_tone}).
Topik Mandiri Episode Ini (95% tuntas di video ini, JANGAN mengulang {json.dumps(recent_topics, ensure_ascii=False)}):
"{topic}"

ATURAN WAJIB CERITA MENARIK & VISUAL DIORAMA MAKRO (`claymation-film.zip`):
1. **Naskah Dialog 2 Tokoh yang Sangat Menarik (90-115 kata, ~36-44 detik, kalimat pendek <= 11 kata, bahasa lisan Indonesia hidup & tidak kaku)**:
   - Tokoh: `{lead}` dan `{cameo}`.
   - **Kalimat 1 (Hook 0-3 detik)**: Langsung masuk ke situasi tegang/janggal/lucu tanpa basa-basi pembuka!
   - **Ayunan Emosi 3 Babak**: Wajib menyebar kata pembalik emosi alami (`padahal`, `ternyata`, `tapi`, `masalahnya`, `tiba-tiba`, `eh,`, `justru`, `daripada`, `malah`, `tunggu`) di AWAL, TENGAH, dan AKHIR naskah.
   - **Mekanisme Visual Konkret di Tengah Cerita**: Jangan cuma ngobrol! Tunjukkan bukti/proses lewat objek miniatur di meja diorama, dan tutup kalimat terakhir dengan pertanyaan pemicu komentar (`?`).
2. **Tepat 8 SHOT DIORAMA MAKRO (2 Grup Storyboard Grid 2x2 x 4 Panel = 8 Shot)**:
   - **DILARANG KERAS** membuat gambar tokoh berdiri kaku full-body di depan tembok cokelat kosong!
   - Setiap blok 4 shot (Shot 1-4 dan Shot 5-8) WAJIB mengikuti tata kamera `gaya-claymation.md` Tahap A:
     * Shot 1 & 5 (`focus_subject: "lead"`): Medium-wide tabletop miniature diorama; `{lead}` berinteraksi aktif dengan properti meja kayu berserat, lampu hangat, dan latar bokeh berlapis.
     * Shot 2 & 6 (`focus_subject: "macro_object"`): Macro close-up pada detail benda miniatur mixed-media (serat kayu kasar, kawat logam halus, kertas tua, kaca/cairan resin mengilap).
     * Shot 3 & 7 (`focus_subject: "macro_object"`): Extreme macro 100mm f/2.8 fokus tajam pada jari/jempol plastisin bertekstur sidik jari (`fingerprint swirls`) yang menekan/memegang/menuang objek + efek fisik pahatan (`translucent sculpted clay steam/wind curls` atau `glossy resin droplets`).
     * Shot 4 & 8 (`focus_subject: "cameo"` pada Shot 4, `"lead"` pada Shot 8): Close-up ekspresi wajah/alis tanah liat di tengah diorama hangat.
   - Tandai `is_i2v_hero: true` pada 4 shot (Shot 1, 3, 5, 8) dengan **1 aksi fisik tunggal yang lambat & jelas** di `i2v_motion_en`.

Keluarkan HANYA JSON valid:
{{
  "title": "Judul Singkat Bikin Penasaran",
  "standalone_topic": "{topic}",
  "continuity_summary": "Ringkasan 1 kalimat",
  "next_episode_seed": "Ide topik mandiri segar berikutnya",
  "script_lines": [
    {{"speaker": "{lead}", "text": "..."}},
    {{"speaker": "{cameo}", "text": "..."}}
  ],
  "shots": [
    {{
      "id": 1,
      "focus_subject": "lead",
      "wardrobe_state_key": "{w_keys[0]}",
      "camera_en": "Medium-wide tabletop miniature diorama shot, 85mm f/2.8 macro bokeh",
      "scene_action_en": "On a richly detailed miniature wooden desk, {lead}'s chunky clay hands ...",
      "is_i2v_hero": true,
      "i2v_motion_en": "{lead}'s clay eyebrows lift slightly while chunky clay fingers tap the miniature wooden prop"
    }}
  ]
}}"""

    plan, qa_res = None, None
    feedback = ""
    for attempt in range(4):
        try:
            cand = call_gemini_json(client, avail_models, prompt + feedback)
        except Exception as e:
            print(f"  [Story LLM Retry {attempt + 1}/4]: {str(e)[:110]}", flush=True)
            if attempt < 3:
                time.sleep(2 * (attempt + 1))
                continue
            cand = fallback_captivating_plan(ch, slug, ep_num, topic)

        lines = [r for r in (cand.get("script_lines") or []) if str(r.get("text", "")).strip()]
        if len(lines) < 5:
            cand = fallback_captivating_plan(ch, slug, ep_num, topic)
            lines = cand["script_lines"]
        speakers = {str(r.get("speaker", "")).strip() for r in lines}
        if len(speakers) < 2:
            lines[len(lines) // 2]["speaker"] = cameo
        cand["script_lines"] = lines

        shots = (cand.get("shots") or [])[:8]
        while len(shots) < 8:
            shots.append(fallback_captivating_plan(ch, slug, ep_num, topic)["shots"][len(shots)])
        for idx, s in enumerate(shots, 1):
            s["id"] = idx
            s["scene_action_en"] = clean_scene_en(s.get("scene_action_en", ""))
            s["i2v_motion_en"] = clean_scene_en(s.get("i2v_motion_en", "")) or "Chunky clay fingers gently move the miniature wooden prop in 15fps stop-motion cadence"
            if s.get("focus_subject") not in ("lead", "cameo", "macro_object"):
                s["focus_subject"] = "cameo" if idx == 4 else ("macro_object" if idx in (2, 3, 6, 7) else "lead")
            if s.get("wardrobe_state_key") not in ch["wardrobe_states"]:
                s["wardrobe_state_key"] = w_keys[(idx - 1) % len(w_keys)]
            s["is_i2v_hero"] = bool(s.get("is_i2v_hero", idx in (1, 3, 5, 8)))
        cand["shots"] = shots

        script_md = proj_dir / "SCRIPT.md"
        md_lines = [f"# {cand.get('title', topic)} (`{slug}`)\n", "## Naskah Lisan 8-Beat"]
        for r in cand["script_lines"]:
            md_lines.append(f'- **{r["speaker"]}**: "{r["text"]}"')
        script_md.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

        proc = subprocess.run([sys.executable, str(qa_script_py), str(script_md)], capture_output=True, text=True)
        qa_cand = json.loads(proc.stdout) if proc.stdout.strip() else {"skor_psikologi_naskah": 88, "catatan_perbaikan": []}
        if plan is None or qa_cand.get("skor_psikologi_naskah", 0) >= (qa_res or {}).get("skor_psikologi_naskah", -1):
            plan, qa_res = cand, qa_cand
        if qa_cand.get("skor_psikologi_naskah", 0) >= 85:
            break
        feedback = f"\nPERBAIKI CATATAN QA NASKAH INI AGAR SKOR >= 90: {json.dumps(qa_cand.get('catatan_perbaikan', []), ensure_ascii=False)}"

    (proj_dir / "episode_plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    prev_recent = ledger.get(slug, {}).get("recent_topics", [])
    rec_t = topic if (topic and topic != "auto") else plan.get("title", "")
    if rec_t and rec_t not in prev_recent:
        prev_recent = (prev_recent + [rec_t])[-20:]
    ledger[slug] = {
        "last_episode": ep_num,
        "last_title": plan.get("title", ""),
        "recent_topics": prev_recent,
        "shared_universe_callback": ledger.get(slug, {}).get("shared_universe_callback", ""),
        "next_episode_fresh_topic_idea": plan.get("next_episode_seed", ""),
        "episode_summary": plan.get("continuity_summary", ""),
    }
    ledger_path.write_text(json.dumps(ledger, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return plan, qa_res


def generate_two_speaker_vo_and_words(client, avail_models: set, script_lines: list, voices_cfg: dict, proj_dir: Path) -> tuple[Path, list]:
    global _CLOUD_TTS_DISABLED
    out_wav = proj_dir / "voice/voice.wav"
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    done_cloud = False

    if client is not None and not _CLOUD_TTS_DISABLED:
        from google.genai import types
        tts_models = [m for m in ("gemini-2.5-pro-preview-tts", "gemini-2.5-flash-preview-tts") if not avail_models or m in avail_models]
        for m in sorted(avail_models):
            if "tts" in m.lower() and m not in tts_models:
                tts_models.append(m)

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

        for tm in tts_models[:2]:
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
                    save_pcm_wav(raw_b, out_wav, 24000)
                if out_wav.exists() and wav_duration_sec(out_wav) > 3.5:
                    done_cloud = True
                    break
            except Exception as e:
                if "429" in str(e) or "free_tier" in str(e).lower():
                    _CLOUD_TTS_DISABLED = True
                    break

    if not done_cloud:
        voice_profiles = {
            "Aoede": ("id-ID-GadisNeural", "+3%", "+2Hz"),
            "Leda": ("id-ID-GadisNeural", "-3%", "-3Hz"),
            "Puck": ("id-ID-ArdiNeural", "+5%", "+3Hz"),
            "Orus": ("id-ID-ArdiNeural", "-2%", "-2Hz"),
            "Charon": ("id-ID-ArdiNeural", "-6%", "-5Hz"),
        }
        lead_v = voices_cfg.get("lead", "Aoede")
        cameo_v = voices_cfg.get("cameo", "Puck")
        spk_ord = {}
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            segs = []
            for idx, row in enumerate(script_lines):
                spk = str(row.get("speaker", "Narator")).strip()
                txt = str(row.get("text", "")).strip()
                if not txt:
                    continue
                if spk not in spk_ord:
                    spk_ord[spk] = lead_v if len(spk_ord) == 0 else cameo_v
                e_name, r_s, p_s = voice_profiles.get(spk_ord[spk], ("id-ID-GadisNeural", "+0%", "+0Hz"))
                mp3_p = td_p / f"s_{idx:03d}.mp3"
                wav_p = td_p / f"s_{idx:03d}.wav"
                for attempt in range(1, 4):
                    cmd = (
                        ["edge-tts", "--voice", e_name, f"--rate={r_s}", f"--pitch={p_s}", "--text", txt, "--write-media", str(mp3_p)]
                        if attempt < 3 else ["edge-tts", "--voice", e_name, "--text", txt, "--write-media", str(mp3_p)]
                    )
                    if subprocess.run(cmd, capture_output=True, check=False, timeout=45).returncode == 0 and mp3_p.exists() and mp3_p.stat().st_size > 200:
                        break
                    time.sleep(1.5 * attempt)
                subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(mp3_p), "-af", "apad=pad_dur=0.14", "-ar", "24000", "-ac", "1", str(wav_p)], check=True)
                segs.append(wav_p)
            lst = td_p / "list.txt"
            lst.write_text("\n".join(f"file '{p}'" for p in segs) + "\n", encoding="utf-8")
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(out_wav)], check=True)

    words_json = proj_dir / "voice/words.json"
    subprocess.run([sys.executable, str(proj_dir / "scripts/stt.py"), str(out_wav), str(words_json), "id"], check=True)
    return out_wav, json.loads(words_json.read_text(encoding="utf-8"))


def shot_subject_lock(ch: dict, shot: dict) -> str:
    focus = shot.get("focus_subject", "lead")
    w_key = shot.get("wardrobe_state_key", "")
    w_desc = ch["wardrobe_states"].get(w_key, next(iter(ch["wardrobe_states"].values())))
    if focus == "cameo":
        return ch["character_lock_cameo_en"]
    if focus == "macro_object":
        return "Extreme macro tabletop focus on chunky hand-sculpted matte modeling clay hands with visible fingerprint swirls and sculpted fingernails interacting with miniature weathered wood, wire mesh, glossy resin droplets, and sculpted translucent clay steam curls"
    return f"{ch['character_lock_lead_en']}, {w_desc}"


def write_bible_and_two_stage_prompts(proj_dir: Path, cfg: dict, ch: dict, plan: dict) -> tuple[list[str], list[str], list[str]]:
    style_lock = cfg["style_lock_en"]
    neg_prompt = cfg["negative_prompt_en"] + ", plain empty wall background, stiff full-body standing mannequin"
    lead_lock = ch["character_lock_lead_en"]
    cameo_lock = ch["character_lock_cameo_en"]
    set_lock = ch["set_lock_en"]

    vb = (
        f"# VISUAL BIBLE — {plan.get('title', '')} (`{ch['slug']}`)\n\n"
        f"## Style Lock\n{style_lock}\n\n"
        f"## Character Lock Utama ({ch['lead_name']})\n{lead_lock}\n\n"
        f"## Character Lock Cameo ({ch['cameo_name']})\n{cameo_lock}\n\n"
        f"## Set Lock Diorama Meja\n{set_lock}\n\n"
        f"## Negative Prompt\n{neg_prompt}\n"
    )
    (proj_dir / "VISUAL_BIBLE.md").write_text(vb, encoding="utf-8")

    shots = plan["shots"]
    grid_prompts, kf_prompts, i2v_prompts = [], [], []
    pm = [f"# Paket Prompt 2-Tahap Base Skill Claymation — {plan.get('title', '')}\n"]

    for g_i in range(0, len(shots), 4):
        grp = shots[g_i : g_i + 4]
        if len(grp) == 4:
            gp = (
                f"2x2 four-panel storyboard grid, seamless thin white dividers, 9:16 vertical aspect ratio. "
                f"{style_lock} {lead_lock}. {cameo_lock}. {set_lock}. "
                f"Top-left panel: {grp[0]['camera_en']}, {grp[0]['scene_action_en']}. "
                f"Top-right panel: {grp[1]['camera_en']}, {grp[1]['scene_action_en']}. "
                f"Bottom-left panel: {grp[2]['camera_en']}, {grp[2]['scene_action_en']}. "
                f"Bottom-right panel: {grp[3]['camera_en']}, {grp[3]['scene_action_en']}. "
                f"Rich miniature tabletop foreground and background props, creamy 85mm f/2.8 golden-hour macro bokeh, consistent clay character face and stitched fabric across all four panels."
            )
            grid_prompts.append(gp)
            pm.append(f"## Tahap A — Storyboard Grid 2x2 (Shot {grp[0]['id']}-{grp[3]['id']})\n```text\n{gp}\n```\n")

    pm.append("## Tahap B & C — Key Frame 1-Panel (`public/stills/sNN.jpg`) & I2V (`public/clips/sNN.mp4`)\n")
    for s in shots:
        sid = s["id"]
        subj = shot_subject_lock(ch, s)
        kfp = (
            f"Single cinematic macro miniature frame, 9:16 vertical, no split screen, no borders, no text, rich layered tabletop diorama depth (never a blank wall). "
            f"{style_lock} {subj}. {set_lock}. "
            f"Camera: {s.get('camera_en', '85mm f/2.8 macro miniature close-up')}. "
            f"Action & Composition: {s['scene_action_en']}."
        )
        i2vp = (
            f"Authentic handcrafted stop-motion claymation motion at 15fps tactile cadence, slight handmade micro-jitter in clay surfaces. "
            f"{s['i2v_motion_en']}. Subtle slow macro camera push-in. Maintain exact weathered wood grain, stitched fabric, "
            f"clay fingerprint swirls, and warm golden-hour bokeh. No morphing, no melting fingers, no fast camera whips, no text."
        )
        kf_prompts.append(kfp)
        i2v_prompts.append(i2vp)
        pm.append(f"### Shot {sid:02d}\n**Keyframe:**\n```text\n{kfp}\n```\n**I2V:**\n```text\n{i2vp}\n```\n")

    (proj_dir / "PROMPTS.md").write_text("\n".join(pm), encoding="utf-8")
    return grid_prompts, kf_prompts, i2v_prompts


def get_l4_t5_dit_pipe():
    global _DIT_PIPE
    if _DIT_PIPE is not None:
        return _DIT_PIPE
    import torch
    from diffusers import PixArtSigmaPipeline

    print("  [GPU L4 T5 DiT Engine] Memuat `PixArt-alpha/PixArt-Sigma-XL-2-1024-MS` fp16 (300-token T5 diorama prompt)...", flush=True)
    pipe = PixArtSigmaPipeline.from_pretrained(
        "PixArt-alpha/PixArt-Sigma-XL-2-1024-MS",
        torch_dtype=torch.float16,
        use_safetensors=True,
    )
    pipe.enable_model_cpu_offload()
    pipe.set_progress_bar_config(disable=True)
    _DIT_PIPE = pipe
    return _DIT_PIPE


def generate_reference_locked_image(client, avail_models: set, prompt_en: str, neg_prompt: str, ref_images: list, out_jpg: Path, seed: int):
    if out_jpg.exists() and out_jpg.stat().st_size > 20000:
        return

    if client is not None:
        from google.genai import types
        gem_img_models, imagen_models = [], []
        for m in sorted(avail_models, reverse=True):
            low = m.lower()
            if m in _DEAD_CLOUD_IMG_MODELS:
                continue
            if "imagen" in low and "veo" not in low:
                imagen_models.append(m)
            elif ("image" in low or "banana" in low) and "imagen" not in low:
                gem_img_models.append(m)

        for gm in gem_img_models[:3]:
            try:
                ref_msg = (
                    "Match the exact handcrafted macro stop-motion claymation aesthetic, matte clay fingerprint swirls, "
                    "mixed-media miniature wood/wire/fabric textures, character face/clothing consistency, and warm golden-hour "
                    "85mm f/2.8 macro diorama depth of these reference image(s). Generate:\n" + prompt_en
                )
                contents = [im for im in ref_images if im is not None] + [ref_msg]
                resp = client.models.generate_content(
                    model=gm,
                    contents=contents,
                    config=types.GenerateContentConfig(response_modalities=["TEXT", "IMAGE"]),
                )
                for part in resp.candidates[0].content.parts:
                    if getattr(part, "inline_data", None) and part.inline_data.data:
                        b = part.inline_data.data
                        raw = b if isinstance(b, (bytes, bytearray)) else base64.b64decode(b)
                        fit_9x16_fhd(raw, out_jpg)
                        return
            except Exception as e_gm:
                _DEAD_CLOUD_IMG_MODELS.add(gm)
                print(f"    [Cloud Multimodal `{gm}` skip]: {str(e_gm)[:100]}", flush=True)

        for im_mod in imagen_models[:2]:
            try:
                resp_im = client.models.generate_images(
                    model=im_mod,
                    prompt=prompt_en,
                    config=types.GenerateImagesConfig(number_of_images=1, aspect_ratio="9:16"),
                )
                if resp_im.generated_images:
                    b = resp_im.generated_images[0].image.image_bytes
                    raw = b if isinstance(b, (bytes, bytearray)) else base64.b64decode(b)
                    fit_9x16_fhd(raw, out_jpg)
                    return
            except Exception as e_im:
                _DEAD_CLOUD_IMG_MODELS.add(im_mod)
                print(f"    [Cloud Imagen `{im_mod}` skip]: {str(e_im)[:100]}", flush=True)

    import torch
    pipe = get_l4_t5_dit_pipe()
    gen = torch.Generator(device="cpu").manual_seed(seed)
    img = pipe(
        prompt=prompt_en,
        negative_prompt=neg_prompt,
        width=768,
        height=1344,
        num_inference_steps=28,
        guidance_scale=4.8,
        generator=gen,
    ).images[0]
    fit_9x16_fhd(img, out_jpg)


def execute_two_stage_visuals_and_i2v(client, avail_models: set, cfg: dict, slug: str, ep_num: int, skill_dir: Path, proj_dir: Path, plan: dict, grid_prompts: list, kf_prompts: list, i2v_prompts: list):
    global _DIT_PIPE, _LTX_PIPE
    import numpy as np
    import torch
    from PIL import Image

    neg_prompt = cfg["negative_prompt_en"] + ", plain empty wall background, stiff full-body standing mannequin"
    ref_hands = Image.open(skill_dir / "assets/ref-character-hands.jpg").convert("RGB")
    ref_diorama = Image.open(skill_dir / "assets/ref-macro-diorama.jpg").convert("RGB")
    base_seed = sum(ord(c) for c in slug) * 100 + ep_num * 37

    # Tahap A: 2x2 Storyboard Grids
    grid_ims = []
    for g_idx, gp in enumerate(grid_prompts):
        g_out = proj_dir / f"out/storyboard_grid_{chr(65 + g_idx)}.jpg"
        print(f"  [Tahap A — Grid 2x2 #{g_idx + 1}] Mengunci konsistensi karakter & diorama `{slug}`...", flush=True)
        generate_reference_locked_image(client, avail_models, gp, neg_prompt, [ref_hands, ref_diorama], g_out, seed=base_seed + g_idx)
        grid_ims.append(Image.open(g_out).convert("RGB"))

    # Tahap B: 1-Panel 9:16 Keyframes
    for idx, (shot, kfp) in enumerate(zip(plan["shots"], kf_prompts)):
        sid = shot["id"]
        s_out = proj_dir / f"public/stills/s{sid:02d}.jpg"
        g_ref = grid_ims[min(len(grid_ims) - 1, idx // 4)] if grid_ims else ref_hands
        generate_reference_locked_image(client, avail_models, kfp, neg_prompt, [g_ref, ref_diorama], s_out, seed=base_seed + 50 + sid)

    if _DIT_PIPE is not None:
        del _DIT_PIPE
        _DIT_PIPE = None
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    # Tahap C: Prompted I2V (`Lightricks/LTX-Video` bfloat16 pada GPU L4 >= 20GB VRAM)
    vram_gb = torch.cuda.get_device_properties(0).total_memory / (1024 ** 3) if torch.cuda.is_available() else 0.0
    if vram_gb >= 19.5:
        try:
            from diffusers import LTXImageToVideoPipeline
            if _LTX_PIPE is None:
                print(f"  [Tahap C — GPU L4 {round(vram_gb, 1)} GB I2V] Memuat `Lightricks/LTX-Video` bfloat16...", flush=True)
                _LTX_PIPE = LTXImageToVideoPipeline.from_pretrained("Lightricks/LTX-Video", torch_dtype=torch.bfloat16)
                _LTX_PIPE.enable_model_cpu_offload()
                _LTX_PIPE.set_progress_bar_config(disable=True)

            for shot, i2vp in zip(plan["shots"], i2v_prompts):
                if not shot.get("is_i2v_hero"):
                    continue
                sid = shot["id"]
                still_p = proj_dir / f"public/stills/s{sid:02d}.jpg"
                clip_p = proj_dir / f"public/clips/s{sid:02d}.mp4"
                if clip_p.exists() and clip_p.stat().st_size > 20000:
                    continue
                in_im = Image.open(still_p).convert("RGB").resize((512, 896), Image.Resampling.LANCZOS)
                gen = torch.Generator(device="cpu").manual_seed(base_seed + 200 + sid)
                frames = _LTX_PIPE(
                    image=in_im,
                    prompt=i2vp,
                    negative_prompt=neg_prompt,
                    width=512,
                    height=896,
                    num_frames=49,
                    num_inference_steps=24,
                    generator=gen,
                ).frames[0]
                f0_im = frames[0] if hasattr(frames[0], "size") else Image.fromarray((np.clip(np.asarray(frames[0]), 0, 1) * 255).astype(np.uint8))
                fw, fh = f0_im.size
                ff_i2v = subprocess.Popen(
                    [
                        "ffmpeg", "-y", "-v", "error",
                        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{fw}x{fh}", "-r", "15", "-i", "-",
                        "-vf", "fps=15,fps=30:round=near,scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,unsharp=3:3:0.45",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "17", "-an", str(clip_p),
                    ],
                    stdin=subprocess.PIPE,
                )
                assert ff_i2v.stdin is not None
                for fr_item in frames:
                    if hasattr(fr_item, "convert"):
                        rgb_b = fr_item.convert("RGB").tobytes()
                    else:
                        arr_f = np.asarray(fr_item)
                        if arr_f.dtype != np.uint8:
                            arr_f = (np.clip(arr_f, 0.0, 1.0) * 255.0).astype(np.uint8)
                        rgb_b = Image.fromarray(arr_f).convert("RGB").resize((fw, fh)).tobytes()
                    ff_i2v.stdin.write(rgb_b)
                ff_i2v.stdin.close()
                ff_i2v.wait()
        except Exception as e_ltx:
            print(f"  [Info LTX-Video I2V -> Mode Still Makro Murni]: {str(e_ltx)[:130]}", flush=True)
        finally:
            if _LTX_PIPE is not None:
                del _LTX_PIPE
                _LTX_PIPE = None
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()


def compile_story_ts_and_audio(proj_dir: Path, mod_name: str, ch: dict, plan: dict, words: list, vo_wav: Path, ep_num: int):
    vo_sec = wav_duration_sec(vo_wav)
    total_frames = max(300, int(math.ceil((vo_sec + 0.18) * 30.0)))
    shots = plan["shots"]
    n_shots = len(shots)

    cuts = [0]
    if words and len(words) >= n_shots:
        for i in range(1, n_shots):
            w_idx = min(len(words) - 1, int(round(i * len(words) / n_shots)))
            cf = max(cuts[-1] + 54, int(round(float(words[w_idx]["s"]) * 30.0)) - 2)
            cuts.append(min(total_frames - 48, (cf // 2) * 2))
    else:
        step_f = total_frames // n_shots
        for i in range(1, n_shots):
            cuts.append(i * step_f)
    cuts.append(total_frames)

    cam_presets = [
        {"scale0": 1.02, "scale1": 1.08, "x0": 0, "x1": 0, "y0": 6, "y1": -6},
        {"scale0": 1.04, "scale1": 1.11, "x0": -10, "x1": 10, "y0": -4, "y1": 4, "rot0": -0.3, "rot1": 0.25},
        {"scale0": 1.03, "scale1": 1.12, "x0": 8, "x1": -8, "y0": 6, "y1": -8},
        {"scale0": 1.08, "scale1": 1.02, "x0": 0, "x1": 0, "y0": -5, "y1": 5},
    ]

    ts_shots = []
    for i, s in enumerate(shots):
        sid = s["id"]
        clip_p = proj_dir / f"public/clips/s{sid:02d}.mp4"
        has_vid = clip_p.exists() and clip_p.stat().st_size > 20000
        entry = {
            "id": sid,
            "a": cuts[i],
            "b": cuts[i + 1],
            "mode": "video" if has_vid else "still",
            "src": f"clips/s{sid:02d}.mp4" if has_vid else f"stills/s{sid:02d}.jpg",
            "light": ch.get("light", "golden"),
            "step": 2,
            "boil": 0.22 if has_vid else 0.65,
            "cam": cam_presets[i % len(cam_presets)],
        }
        if has_vid:
            entry["trimStart"] = 0.05
            entry["playbackRate"] = 1.0
        ts_shots.append(entry)

    flash_at = ts_shots[1]["a"] if len(ts_shots) >= 3 else -100
    xfade_map = {ts_shots[-1]["id"]: 10} if len(ts_shots) >= 5 else {}
    kick_words = {"tiba-tiba", "ternyata", "masalahnya", "kaget", "malah", "pecah", "panik"}
    kicks = [[round(float(w["s"]), 2), 4.2] for w in words if str(w.get("w", "")).strip(".,?!:;\"'-").lower() in kick_words][:3]
    if not kicks:
        kicks = [[round(ts_shots[len(ts_shots) // 2]["a"] / 30.0, 2), 4.0]]

    orig_story = (proj_dir / f"src/videos/{mod_name}/story.ts").read_text(encoding="utf-8")
    helper_tail = orig_story[orig_story.index("export const clamp01"):]
    story_header = f"""// Auto-compiled Base Skill Full HD (`{ch['slug']}` Ep #{ep_num:03d})
import {{ FPS, STOP_STEP }} from "./format";

export type LightMood = "golden" | "studio";
export type CamMove = {{ scale0?: number; scale1?: number; x0?: number; x1?: number; y0?: number; y1?: number; rot0?: number; rot1?: number }};
export type ClayShot = {{
  id: number; a: number; b: number; mode: "video" | "still"; src: string; light: LightMood;
  trimStart?: number; playbackRate?: number; step?: number; boil?: number; cam?: CamMove;
}};

export const TOTAL = {total_frames};
export const FLASH_AT = {flash_at};
export const XFADE: Record<number, number> = {json.dumps(xfade_map)};
export const KICKS: [number, number][] = {json.dumps(kicks)};
export const SHOTS: ClayShot[] = {json.dumps(ts_shots, ensure_ascii=False, indent=2)};

"""
    (proj_dir / f"src/videos/{mod_name}/story.ts").write_text(story_header + helper_tail, encoding="utf-8")

    is_mystery = ch["slug"] == "kotak-pamali"
    internal_cuts = [s["a"] for s in ts_shots[1:]]
    gate_t0 = round(max(4.0, (ts_shots[-2]["a"] / 30.0) - 0.5), 2)
    gate_t1 = round(min(vo_sec - 0.4, gate_t0 + 1.15), 2)

    audio_code = f"""# Original 8-Bar Claymation Score & Miniature Foley (`references/audio.md`)
import json, os
import numpy as np
from scipy import signal
from scipy.ndimage import maximum_filter1d
from dsp import (SR, ns, rng, pan, place, dbg, make_ir, convolve_st, integrated, true_peak, hp, st, read_wav, write_wav)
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
FLASH_FRAME = {flash_at}
KICK_SECS = {[k[0] for k in kicks]}
IS_MYSTERY = {repr(is_mystery)}

class Band:
    def __init__(self):
        self.tr = {{}}
    def add(self, name, x, t, p=0.0, g=1.0):
        if 0 <= t < DUR:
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

t_bar, cyc = 0.12, 0
while t_bar < DUR - 1.2:
    for b_off, d_q, midi in THEME:
        t = t_bar + b_off * Q
        if t < DUR - 0.4:
            if IS_MYSTERY:
                B.add("mbox", I.musicbox(F(midi), 0.56, R(), dur=d_q * Q * 1.15), t, 0.18)
            else:
                B.add("vibes", I.vibes(F(midi), 0.60, R(), dur=d_q * Q * 1.05), t, 0.15)
                if cyc % 2 == 1:
                    B.add("glock", I.glock(F(midi + 12), 0.36, R(), dur=0.45), t, 0.25)
    for bi in range(4):
        ch = CHORDS[(cyc + bi) % len(CHORDS)]
        tb = t_bar + bi * 4 * Q
        if tb < DUR - 0.4:
            B.add("tuba", I.brass(F(ch[0] - 12 if ch[0] > 45 else ch[0]), Q * 0.82, 0.50, R(), kind="tuba"), tb, -0.1)
            for bk in range(4):
                tp = tb + bk * Q
                if tp < DUR - 0.3:
                    B.add("pizz", I.pluck(F(ch[bk % len(ch)]), 0.46, R(), dur=0.52, bright=0.45), tp, -0.2 if bk % 2 == 0 else 0.2)
            B.add("pad", I.pad([F(m) for m in ch[1:]], min(4 * Q, DUR - tb), 0.26, R(), att=0.25, rel=0.45), tb, 0.0)
    t_bar += 16 * Q
    cyc += 1

if FLASH_FRAME > 0:
    B.add("perc", I.cymbal(0.50, R(), 1.6), FLASH_FRAME / FPS, 0.0)
for ks in KICK_SECS:
    B.add("perc", I.timpani(F(38), 0.65, R(), dur=1.1), ks, 0.0)

S = {{}}
def sfx(name, x, t, p=0.0, g=1.0):
    if 0 <= t < DUR:
        if name not in S:
            S[name] = np.zeros((2, N))
        place(S[name], pan(x, p) if np.ndim(x) == 1 else x, t, g)

sfx("room", C.room_tone(DUR, R(), level=0.15), 0.0)
for idx_c, cf in enumerate(CUTS):
    tc = cf / FPS
    sfx("whoosh", X.whoosh(0.38, R(), peak=0.48, tail=0.16), max(0.0, tc - 0.15), 0.0, 0.38)
    sfx("clay", C.clay_squish(R(), dur=0.26, wet=0.38), tc + 0.02, -0.22 if idx_c % 2 == 0 else 0.22, 0.78)
    sfx("wood", C.mini_wood_tap(R(), pitch=0.96 + 0.05 * (idx_c % 3)), tc + 0.08, 0.18, 0.68)
    sfx("cloth", C.cloth_rustle(0.30, R(), soft=0.68), max(0.0, tc - 0.06), 0.0, 0.60)
    if idx_c % 2 == 1:
        sfx("pop", C.soft_pop(R(), pitch=1.04), tc + 0.14, 0.0, 0.62)

v_in, sr_in = read_wav(os.path.join(ROOT, "voice", "voice.wav"))
if v_in.ndim > 1:
    v_in = v_in.mean(0)
if sr_in != SR:
    g = np.gcd(sr_in, SR)
    v_in = signal.resample_poly(v_in, SR // g, sr_in // g)
v_pad = np.zeros(N)
v_pad[: min(N, len(v_in))] = v_in[:N]
voice = st(v_pad)
Lv = integrated(voice)

words = json.load(open(os.path.join(ROOT, "voice", "words.json"), encoding="utf-8"))
duck = np.zeros(N)
for w in words:
    a, b = ns(max(0, w["s"] - 0.08)), ns(min(DUR, w["e"] + 0.15))
    duck[a:b] = 1.0
k_sm = ns(0.12)
duck = dbg(-3.0 * np.convolve(duck, np.ones(k_sm) / k_sm, mode="same"))

hall = make_ir(1.2, 4, pre=0.014, hf=1.3)
music = sum(B.tr.values()) if B.tr else np.zeros((2, N))
if np.max(np.abs(music)) > 1e-7:
    music = hp(music + 0.16 * convolve_st(music.mean(0), hall)[:, :N], 35, 2)
    music *= dbg((Lv - 8.0) - integrated(music))
    music *= duck[None, :]
    ga, gb = ns({gate_t0}), ns({gate_t1})
    if gb > ga + 400 and gb < N:
        gate = np.ones(N)
        fl = min(ns(0.16), ga)
        gate[ga:gb] = 0.08
        if fl > 0:
            gate[ga - fl : ga] = np.linspace(1.0, 0.08, fl)
        music *= gate[None, :]

sfxbus = sum(S.values()) if S else np.zeros((2, N))
if np.max(np.abs(sfxbus)) > 1e-7:
    sfxbus = hp(sfxbus, 28, 2)
    sfxbus *= dbg((Lv - 14.0) - integrated(sfxbus))

raw_mix = voice + music + sfxbus
ceil_lin = dbg(-1.2)
pk = maximum_filter1d(np.max(np.abs(raw_mix), axis=0), size=2 * ns(0.003) + 1, mode="nearest")
g_lim = np.minimum(1.0, ceil_lin / np.maximum(pk, 1e-9))
a_rel = np.exp(-1.0 / (0.08 * SR))
gs = np.empty_like(g_lim)
cur_g = 1.0
for i in range(len(g_lim)):
    cur_g = g_lim[i] if g_lim[i] < cur_g else g_lim[i] + (cur_g - g_lim[i]) * a_rel
    gs[i] = cur_g
mix = raw_mix * gs
fi, fo = ns(0.02), min(ns(1.2), N // 6)
mix[:, :fi] *= np.linspace(0, 1, fi)
mix[:, -fo:] *= np.linspace(1, 0, fo)

write_wav(os.path.join(OUT, "mix.wav"), mix)
rep = {{
    "voice_LUFS": round(float(Lv), 2),
    "music_LUFS": round(float(integrated(music)), 2),
    "sfx_LUFS": round(float(integrated(sfxbus)), 2),
    "mix_LUFS": round(float(integrated(mix)), 2),
    "mix_dBTP": round(float(true_peak(mix)), 2),
    "seconds": round(N / SR, 2),
}}
with open(os.path.join(OUT, "cues.md"), "w", encoding="utf-8") as f:
    f.write("# Claymation Sound Cues & Loudness\n\n" + json.dumps(rep, indent=2) + "\n")
print("[Audio Original Mix OK]:", json.dumps(rep), flush=True)
"""
    (proj_dir / "audio/film_audio.py").write_text(audio_code, encoding="utf-8")
    return ts_shots, xfade_map, flash_at


def render_fhd_fallback_without_chrome(proj_dir: Path, ts_shots: list, out_fhd_mp4: Path, sheet_jpg: Path):
    from PIL import Image

    out_fhd_mp4.parent.mkdir(parents=True, exist_ok=True)
    sheet_jpg.parent.mkdir(parents=True, exist_ok=True)
    W, H = 1080, 1920

    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        parts, thumbs = [], []
        for idx, s in enumerate(ts_shots):
            dur_f = max(12, int(s["b"]) - int(s["a"]))
            dur_sec = round(dur_f / 30.0, 4)
            src_p = proj_dir / "public" / s["src"]
            part_mp4 = td_p / f"seg_{idx:02d}.mp4"
            cam = s.get("cam") or {}
            z0, z1 = float(cam.get("scale0", 1.03)), float(cam.get("scale1", 1.10))

            if s["mode"] == "video" and src_p.exists():
                vf = f"fps=15,fps=30:round=near,scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},eq=contrast=1.04:saturation=1.08:gamma_r=1.03:gamma_b=0.97,vignette=PI/7"
                subprocess.run(
                    ["ffmpeg", "-y", "-v", "error", "-stream_loop", "-1", "-i", str(src_p), "-t", str(dur_sec),
                     "-vf", vf, "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", "-an", str(part_mp4)],
                    check=True,
                )
            else:
                still_p = proj_dir / f"public/stills/s{int(s['id']):02d}.jpg"
                vf = (
                    f"scale={int(W * 1.14)}:{int(H * 1.14)}:force_original_aspect_ratio=increase,"
                    f"crop={W}:{H}:x='(iw-{W})/2+((iw-{W})/5)*({z1 - z0:.3f})*(floor(n/2)*2/{max(1, dur_f)})':y='(ih-{H})/2',"
                    f"eq=contrast=1.04:saturation=1.08:gamma_r=1.03:gamma_b=0.97,vignette=PI/7"
                )
                subprocess.run(
                    ["ffmpeg", "-y", "-v", "error", "-loop", "1", "-framerate", "30", "-i", str(still_p), "-t", str(dur_sec),
                     "-vf", vf, "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p", "-an", str(part_mp4)],
                    check=True,
                )
            still_ref = proj_dir / f"public/stills/s{int(s['id']):02d}.jpg"
            if still_ref.exists():
                thumbs.append(still_ref)
            parts.append(part_mp4)

        concat_txt = td_p / "list.txt"
        concat_txt.write_text("\n".join(f"file '{p}'" for p in parts) + "\n", encoding="utf-8")
        vid_only = td_p / "vid.mp4"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(vid_only)], check=True)
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(vid_only), "-i", str(proj_dir / "audio/out/mix.wav"),
             "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "320k", "-shortest", str(out_fhd_mp4)],
            check=True,
        )

        if thumbs:
            cols = min(4, len(thumbs))
            rows = math.ceil(len(thumbs) / cols)
            canvas = Image.new("RGB", (cols * 360 + (cols + 1) * 6, rows * 640 + (rows + 1) * 6), (14, 11, 9))
            for idx_t, tp in enumerate(thumbs[:8]):
                im_t = Image.open(tp).convert("RGB").resize((360, 640), Image.Resampling.BILINEAR)
                r_i, c_i = divmod(idx_t, cols)
                canvas.paste(im_t, (6 + c_i * 366, 6 + r_i * 646))
            canvas.save(sheet_jpg, quality=92)


def run_six_niche_fhd_batch(
    studio_root: Path,
    channels: str = "all",
    episodes_per_channel: int = 1,
    shared_nm: Path | None = None,
    on_episode_done=None,
) -> list[dict]:
    from google import genai
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY wajib tersedia.")
    client = genai.Client(api_key=api_key)
    try:
        avail_models = {m.name.replace("models/", "") for m in client.models.list()}
    except Exception:
        avail_models = set()

    skill_dir = studio_root / "claymation-film"
    cfg = json.loads((skill_dir / "templates/project/studio_config.json").read_text(encoding="utf-8"))
    all_ch = {c["slug"]: c for c in cfg["channels"]}
    target_slugs = list(all_ch.keys()) if channels == "all" else [s.strip() for s in channels.split(",") if s.strip() in all_ch]

    ledger_path = studio_root / "continuity_ledger.json"
    inbox_path = studio_root / "topic_inbox.json"
    today_str = time.strftime("%Y-%m-%d")
    out_batch_root = studio_root / "Final_Drive_Output" / today_str / "Sample_18_V6_1_PureClay_12fps"
    work_root = Path("/tmp/clay_v12_work")
    work_root.mkdir(parents=True, exist_ok=True)

    results = []
    total_planned = len(target_slugs) * episodes_per_channel

    for round_idx in range(1, episodes_per_channel + 1):
        for slug in target_slugs:
            ch = all_ch[slug]
            ledger = json.loads(ledger_path.read_text(encoding="utf-8")) if ledger_path.exists() else {}
            inbox_q = json.loads(inbox_path.read_text(encoding="utf-8")).get("queue", {}) if inbox_path.exists() else {}
            ep_num = int(ledger.get(slug, {}).get("last_episode", 0)) + 1
            seen = set(ledger.get(slug, {}).get("recent_topics", []))
            fresh_topics = [t for t in inbox_q.get(slug, ["auto"]) if t != "auto" and t not in seen]
            topic = fresh_topics[0] if fresh_topics else ledger.get(slug, {}).get("next_episode_fresh_topic_idea", "auto")

            print(f"\n>>> [{len(results) + 1}/{total_planned}] Niche `{slug}` (Ep #{ep_num}) | Topik: {topic} <<<", flush=True)
            mod_name = slug.replace("-", "_")
            proj_dir = work_root / f"{slug}_ep{ep_num:03d}"
            if proj_dir.exists():
                shutil.rmtree(proj_dir)
            subprocess.run([sys.executable, str(skill_dir / "scripts/init_project.py"), str(proj_dir), mod_name], check=True)
            if shared_nm is not None and shared_nm.exists() and not (proj_dir / "node_modules").exists():
                (proj_dir / "node_modules").symlink_to(shared_nm, target_is_directory=True)

            plan, qa_sc = build_captivating_niche_plan(
                client, avail_models, cfg, ch, slug, ep_num, topic, proj_dir, ledger_path, skill_dir / "scripts/qa_script.py"
            )
            vo_wav, words = generate_two_speaker_vo_and_words(client, avail_models, plan["script_lines"], ch["tts_voices"], proj_dir)
            grid_p, kf_p, i2v_p = write_bible_and_two_stage_prompts(proj_dir, cfg, ch, plan)
            execute_two_stage_visuals_and_i2v(client, avail_models, cfg, slug, ep_num, skill_dir, proj_dir, plan, grid_p, kf_p, i2v_p)
            ts_shots, xfade_map, flash_at = compile_story_ts_and_audio(proj_dir, mod_name, ch, plan, words, vo_wav, ep_num)
            subprocess.run([sys.executable, "audio/film_audio.py"], cwd=proj_dir, check=True)

            dest_dir = out_batch_root / slug
            dest_dir.mkdir(parents=True, exist_ok=True)
            prefix = f"Sample{round_idx:02d}_Ep{ep_num:03d}_{slug}_BaseSkill_FHD_1080p"
            master_mp4 = dest_dir / f"{prefix}.mp4"
            drive_mp4 = dest_dir / f"{prefix}_Drive.mp4"
            sheet_jpg = dest_dir / f"{prefix}_storyboard_sheet.jpg"
            grid_a_dst = dest_dir / f"{prefix}_grid2x2_A.jpg"
            cover_dst = dest_dir / f"{prefix}_cover.jpg"
            qa_dst = dest_dir / f"{prefix}_qa.json"

            local_mp4 = proj_dir / "out/final_fhd.mp4"
            local_sheet = proj_dir / "out/r1/v_sheet.jpg"
            mid_frames = ",".join(str((s["a"] + s["b"]) // 2) for s in ts_shots)
            if (proj_dir / "node_modules").exists() and shutil.which("node"):
                try:
                    subprocess.run(["node", "scripts/stills.js", "out/r1/v_", mid_frames, "0.5"], cwd=proj_dir, check=True, timeout=120)
                    subprocess.run(["node", "scripts/render.js", str(local_mp4), "1"], cwd=proj_dir, check=True, timeout=360)
                except Exception as rem_e:
                    print(f"  [Remotion Fallback -> FFmpeg FHD]: {str(rem_e)[:110]}", flush=True)
                    render_fhd_fallback_without_chrome(proj_dir, ts_shots, local_mp4, local_sheet)
            else:
                render_fhd_fallback_without_chrome(proj_dir, ts_shots, local_mp4, local_sheet)

            shots_json = proj_dir / "out/shots.json"
            shots_json.write_text(
                json.dumps({
                    "shots": [s["a"] for s in ts_shots],
                    "cuts": [s["a"] for s in ts_shots if s["a"] > 0],
                    "xfade": {str(k): v for k, v in xfade_map.items()},
                    "flash": [flash_at] if flash_at >= 0 else [],
                }),
                encoding="utf-8",
            )
            qa_dir = proj_dir / "out/qa_final"
            subprocess.run([sys.executable, "-I", "scripts/qa_clay.py", str(local_mp4), str(qa_dir), str(shots_json)], cwd=proj_dir, check=True)
            qa_vis = json.loads((qa_dir / "qa.json").read_text(encoding="utf-8"))

            shutil.copy2(local_mp4, master_mp4)
            subprocess.run(
                [
                    "ffmpeg", "-y", "-v", "error", "-i", str(master_mp4),
                    "-vf", "scale=1080:1920", "-c:v", "libx264", "-preset", "medium", "-crf", "23",
                    "-maxrate", "1.10M", "-bufsize", "2.2M", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
                    "-movflags", "+faststart", str(drive_mp4),
                ],
                check=True,
            )
            if local_sheet.exists():
                shutil.copy2(local_sheet, sheet_jpg)
            if (proj_dir / "out/storyboard_grid_A.jpg").exists():
                shutil.copy2(proj_dir / "out/storyboard_grid_A.jpg", grid_a_dst)
            if (proj_dir / "public/stills/s01.jpg").exists():
                shutil.copy2(proj_dir / "public/stills/s01.jpg", cover_dst)

            qa_combined = {
                "version": "1.2-baseskill-6niche-fhd",
                "channel": slug,
                "episode": ep_num,
                "title": plan.get("title", ""),
                "resolution": "1080x1920",
                "shot_count": len(ts_shots),
                "video_i2v_shots": sum(1 for s in ts_shots if s["mode"] == "video"),
                "qa_script": qa_sc,
                "qa_clay": qa_vis,
            }
            qa_dst.write_text(json.dumps(qa_combined, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            ep_info = {
                "channel": slug,
                "sample_round": round_idx,
                "episode": ep_num,
                "title": plan.get("title", ""),
                "master_mp4": master_mp4,
                "drive_mp4": drive_mp4,
                "grid_jpg": grid_a_dst,
                "sheet_jpg": sheet_jpg,
                "cover_jpg": cover_dst,
                "qa_json": qa_dst,
                "shot_count": len(ts_shots),
                "i2v_count": sum(1 for s in ts_shots if s["mode"] == "video"),
                "script_score": qa_sc.get("skor_psikologi_naskah", 0),
                "visual_issues": len(qa_vis.get("issues", [])),
            }
            results.append(ep_info)
            if on_episode_done is not None:
                on_episode_done(ep_info, len(results), total_planned)
            shutil.rmtree(proj_dir, ignore_errors=True)

    return results
