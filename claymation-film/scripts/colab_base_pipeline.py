#!/usr/bin/env python3
"""
Adaptasi Murni Base Skill `claymation-film.zip` untuk Eksekusi Otomatis di Google Colab L4 (`scripts/colab_base_pipeline.py`):
Mengikuti 100% urutan 8 Langkah `SKILL.md`, `references/gaya-claymation.md`, `references/kamera-cerita.md`,
`references/audio.md`, `references/mesin-remotion.md`, dan `references/jebakan.md`:

1. Fakta & Naskah 8-Beat (`SCRIPT.md`) + Voice-Over (`voice/voice.wav`) + `scripts/stt.py` (`voice/words.json`).
2. Inisialisasi Proyek Remotion (`scripts/init_project.py`, `FORMAT = "9:16"`, `STOP_STEP = 2` on twos 15fps).
3. `VISUAL_BIBLE.md` + `PROMPTS.md` + Alur Visual 2 Tahap Wajib (TANPA `RealVisXL` 77-token & TANPA `np.roll`!):
   - Tahap A: Generate **Storyboard Grid 4-Panel (`2x2`)** (`out/storyboard_grid_A.jpg`, `out/storyboard_grid_B.jpg`)
     menggunakan acuan langsung `assets/ref-character-hands.jpg` & `assets/ref-macro-diorama.jpg` lewat Gemini Native
     Multimodal Image (`response_modalities=["TEXT", "IMAGE"]`) / Imagen (`generate_images`) / DiT T5 512-token (`PixArt-Sigma`).
   - Tahap B: Generate **Key Frame 1-Panel (`9:16`)** (`public/stills/s01.jpg`..`s08.jpg`) terkondisi pada Grid `2x2`
     Tahap A agar wajah plastisin, tekstur sidik jari, pakaian flanel/felt, dan skala diorama meja 100% konsisten.
   - Tahap C: Generate **Klip Gerak Stop-Motion I2V Berprompt** (`public/clips/sNN.mp4`) dengan 1 aksi fisik lambat
     via `Veo` atau `Lightricks/LTX-Video` (`bfloat16` di L4 22GB VRAM), dinormalisasi H.264 `yuv420p` 30fps (`jebakan.md`),
     dipadu `mode: "still"` murni `Film.tsx` untuk shot detail makro tajam.
4. Kompilasi `story.ts` sinkron kata (0-3 frame sebelum kata kunci) & musik tema 8 birama + foley miniatur `audio/film_audio.py`.
5. Render lembar kontak `node scripts/stills.js` (`out/r1/v_sheet.jpg`).
6. Render final 2K `node scripts/render.js out/<slug>_2K.mp4 4/3` (`1440x2560`) + salinan ringan `< 6.8 MB` 1080p untuk Drive.
7. Audit per-frame `python -I scripts/qa_clay.py` (`0` masalah).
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


def parse_json_clean(raw: str) -> dict:
    s = (raw or "").strip()
    s = re.sub(r"^```(?:json)?\s*", "", s)
    s = re.sub(r"\s*```$", "", s)
    a, b = s.find("{"), s.rfind("}")
    if a >= 0 and b > a:
        s = s[a : b + 1]
    s = re.sub(r",\s*([}\]])", r"\1", s)
    obj = json.loads(s)
    return obj[0] if isinstance(obj, list) and obj else obj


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


def fit_9x16_rgb(im_or_bytes, out_jpg: Path, target_w: int = 1080, target_h: int = 1920):
    import numpy as np
    from PIL import Image, ImageFilter

    im = Image.open(BytesIO(im_or_bytes)).convert("RGB") if isinstance(im_or_bytes, (bytes, bytearray)) else im_or_bytes.convert("RGB")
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
        gamma = max(0.48, math.log(0.14) / math.log(max(0.005, luma)))
        arr = np.clip((arr ** gamma) * 0.94 + 0.04, 0.0, 1.0)
        im = Image.fromarray((arr * 255.0).astype(np.uint8))
    elif luma > 0.89:
        arr = np.clip(arr * (0.85 / luma), 0.0, 1.0)
        im = Image.fromarray((arr * 255.0).astype(np.uint8))

    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    im.save(out_jpg, quality=95)


def call_gemini_text_json(client, avail_models: set, prompt: str) -> dict:
    priority = [
        "gemini-3.5-pro",
        "gemini-3.5-flash",
        "gemini-2.5-pro",
        "gemini-2.5-flash",
    ]
    cands = [m for m in priority if not avail_models or m in avail_models]
    for m in sorted(avail_models, reverse=True):
        low = m.lower()
        if low.startswith("gemini-") and not any(x in low for x in ("tts", "image", "imagen", "embedding", "veo", "audio", "aqa")):
            if m not in cands:
                cands.append(m)

    last_err = None
    for m in cands[:5]:
        for attempt in range(3):
            try:
                resp = client.models.generate_content(
                    model=m,
                    contents=prompt,
                    config={"response_mime_type": "application/json"},
                )
                if resp and getattr(resp, "text", None):
                    return parse_json_clean(resp.text)
            except Exception as e:
                last_err = e
                if ("429" in str(e) or "503" in str(e)) and attempt < 2:
                    time.sleep(3 * (attempt + 1))
                    continue
                break
    raise RuntimeError(f"Gagal memanggil LLM perancang cerita claymation: {last_err}")


def design_authentic_claymation_film(client, avail_models: set, topic: str, voice_name: str = "Aoede") -> dict:
    """Merancang 1 film pendek claymation mengikuti 100% `kamera-cerita.md` (8-Beat berbasis fakta & mekanisme diorama konkret) dan `gaya-claymation.md`."""
    prompt = f"""Kamu Sutradara Stop-Motion Studio Miniatur Makro (mengikuti 100% `SKILL.md`, `gaya-claymation.md`, dan `kamera-cerita.md`).
Rancang sebuah film pendek claymation makro `9:16` berdurasi ~35-45 detik (90-120 kata Bahasa Indonesia yang hangat, cerdas, berbasis fakta nyata, kecepatan 2.6-3.4 kata/detik) untuk topik:
"{topic}"

ATURAN WAJIB DARI BASE SKILL `claymation-film`:
1. Formula 8 Beat (`kamera-cerita.md`):
   - Beat 1 Hook (0-5 dtk): Fakta unik/absurd atau pertanyaan visual langsung di atas meja diorama.
   - Beat 2 Latar: Siapa tokoh miniatur tanah liatnya, meja diorama apa, dan masalah/tujuan awalnya.
   - Beat 3-4 Eskalasi: Proses makin dekat (`wide tabletop diorama` -> `medium close-up prop` -> `extreme macro clay hands`).
   - Beat 5 Momen Puncak / Konflik / Patah + Ironi Fakta nyata.
   - Beat 6 Penjelasan Visual Mekanisme: Terjemahkan sebab-akibat ke **objek miniatur mixed-media konkret** (kayu berserat kasar, kawat kasa logam nyata, cairan madu/minyak resin bening mengilap, serta uap/aroma/angin berupa **translucent sculpted white clay/silicone curls** mengambang!).
   - Beat 7-8 Akibat & Penutup: Callback hangat ke gambar pembuka.
   - JANGAN menarasikan apa yang sudah jelas terlihat; biarkan detail makro bercerita!
2. Visual Bible (`gaya-claymation.md`):
   - `character_lock_en`: Deskripsi Inggris tokoh tanah liat pahatan tangan (`Hand-sculpted clay puppet of ..., expressive rounded clay face with subtle fingerprint texture and warm matte clay skin, ..., wearing real stitched woven/flannel mixed-media clothing, chunky clay hands with sculpted fingernails`).
   - `set_lock_en`: Deskripsi Inggris meja diorama miniatur (`Tabletop miniature diorama of ..., handcrafted weathered wood grain structures, miniature mixed-media props, soft creamy golden-hour bokeh background of ...`).
3. Rancang tepat **8 SHOT** (2 grup Storyboard 2x2 x 4 panel = 8 shot):
   - DILARANG membuat potret boneka berdiri kaku menghadap tembok polos!
   - Setiap grup 4 shot WAJIB mengikuti pola `gaya-claymation.md` Tahap A:
     * Shot 1 / 5: Medium-wide tabletop diorama establishing character interacting with wooden/mixed-media miniature workbench.
     * Shot 2 / 6: Macro close-up pada objek/alat miniatur (serat kayu, kawat kasa, tetesan resin/cairan mengilap).
     * Shot 3 / 7: Extreme macro close-up 100mm f/2.8 fokus tajam pada jari/jempol plastisin bertekstur sidik jari menekan/menuang objek + `sculpted_fx_en` (sulur uap clay semi-transparan).
     * Shot 4 / 8: Medium close-up ekspresi wajah/alis tanah liat tokoh & hasil akhir di meja miniatur.
   - Pilih 4 shot aksi utama (`is_i2v_hero: true`, misal shot 1, 3, 5, 8) dengan **1 aksi fisik tunggal yang sangat lambat & jelas** di `i2v_action_en`.

Keluarkan HANYA JSON valid:
{{
  "slug": "slug-singkat",
  "title": "Judul Film Claymation",
  "facts_table": [
    {{"fact": "Fakta nyata 1", "source": "Referensi ilmiah/sejarah ringkas"}}
  ],
  "voice_name": "{voice_name}",
  "narration_beats": [
    {{"beat": "1. Hook", "text": "..."}},
    {{"beat": "2. Latar", "text": "..."}},
    {{"beat": "3. Eskalasi A", "text": "..."}},
    {{"beat": "4. Eskalasi B", "text": "..."}},
    {{"beat": "5. Puncak & Ironi", "text": "..."}},
    {{"beat": "6. Mekanisme Visual", "text": "..."}},
    {{"beat": "7. Akibat", "text": "..."}},
    {{"beat": "8. Penutup", "text": "..."}}
  ],
  "character_name": "Nama Tokoh",
  "character_lock_en": "Hand-sculpted clay puppet of ...",
  "set_name": "Nama Diorama",
  "set_lock_en": "Tabletop miniature diorama of ...",
  "shots": [
    {{
      "id": 1,
      "camera_en": "Medium-wide tabletop miniature shot, 85mm f/2.8 macro lens",
      "focus_en": "expressive clay eyes and chunky hands holding miniature wooden prop",
      "action_composition_en": "...",
      "sculpted_fx_en": "translucent sculpted clay curls representing warm steam",
      "is_i2v_hero": true,
      "i2v_action_en": "The clay character's thumbs gently press the clay stopper into the wooden frame while blinking slowly"
    }}
  ]
}}"""
    plan = call_gemini_text_json(client, avail_models, prompt)
    shots = plan.get("shots") or []
    for i, s in enumerate(shots[:8], 1):
        s["id"] = i
        s.setdefault("is_i2v_hero", i in (1, 3, 5, 8))
    plan["shots"] = shots[:8]
    return plan


def synthesize_story_vo_and_words(client, avail_models: set, plan: dict, proj_dir: Path) -> tuple[Path, list]:
    vo_wav = proj_dir / "voice/voice.wav"
    vo_wav.parent.mkdir(parents=True, exist_ok=True)
    full_narration = " ".join(str(b.get("text", "")).strip() for b in plan.get("narration_beats", []) if str(b.get("text", "")).strip())
    voice_name = plan.get("voice_name", "Aoede")
    done_cloud = False

    if client is not None:
        from google.genai import types
        tts_models = [m for m in ("gemini-2.5-pro-preview-tts", "gemini-2.5-flash-preview-tts") if not avail_models or m in avail_models]
        for m in sorted(avail_models):
            if "tts" in m.lower() and m not in tts_models:
                tts_models.append(m)
        for tm in tts_models[:2]:
            try:
                resp = client.models.generate_content(
                    model=tm,
                    contents=full_narration,
                    config=types.GenerateContentConfig(
                        response_modalities=["AUDIO"],
                        speech_config=types.SpeechConfig(
                            voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice_name))
                        ),
                    ),
                )
                inline = resp.candidates[0].content.parts[0].inline_data
                raw_b = inline.data if isinstance(inline.data, (bytes, bytearray)) else base64.b64decode(inline.data)
                if raw_b[:4] == b"RIFF":
                    vo_wav.write_bytes(raw_b)
                else:
                    save_pcm_wav(raw_b, vo_wav, 24000)
                if vo_wav.exists() and wav_duration_sec(vo_wav) > 4.0:
                    done_cloud = True
                    break
            except Exception as e:
                print(f"  [Gemini TTS Fallback Info]: {str(e)[:110]}", flush=True)

    if not done_cloud:
        edge_voice = "id-ID-GadisNeural" if voice_name in ("Aoede", "Leda") else "id-ID-ArdiNeural"
        mp3_tmp = proj_dir / "voice/tmp_vo.mp3"
        for attempt in range(1, 4):
            rc = subprocess.run(["edge-tts", "--voice", edge_voice, "--text", full_narration, "--write-media", str(mp3_tmp)], check=False)
            if rc.returncode == 0 and mp3_tmp.exists() and mp3_tmp.stat().st_size > 500:
                break
            time.sleep(2 * attempt)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(mp3_tmp), "-ar", "24000", "-ac", "1", str(vo_wav)], check=True)
        mp3_tmp.unlink(missing_ok=True)

    words_json = proj_dir / "voice/words.json"
    subprocess.run([sys.executable, str(proj_dir / "scripts/stt.py"), str(vo_wav), str(words_json), "id"], check=True)
    words = json.loads(words_json.read_text(encoding="utf-8"))
    return vo_wav, words


STYLE_LOCK_EN = (
    "Photorealistic handcrafted stop-motion claymation diorama, macro miniature photography, tactile modeling clay with "
    "subtle fingerprint impressions and thumb-sculpted imperfections, mixed-media miniature props (weathered wood grain, "
    "woven stitched fabric, fine metal wire mesh, glossy resin/honey droplets), warm golden-hour 3/4 rim lighting with soft "
    "studio fill, shallow depth of field with creamy macro bokeh, 85mm macro lens look, rich earthy warm color palette, "
    "filmic natural grain, no text, no watermark."
)

NEGATIVE_PROMPT_EN = (
    "smooth glossy plastic CGI, 3D video game render, cel-shaded, black ink outlines, anime, 2D cartoon, plain empty wall background, "
    "stiff full-body mannequin portrait, extra fingers, melting clay, distorted hands, modern digital particles, subtitles, text overlay, "
    "watermark, harsh neon"
)


def write_docs_script_bible_prompts(proj_dir: Path, plan: dict) -> tuple[list[str], list[str], list[str]]:
    # 1. SCRIPT.md
    sc_lines = [f"# {plan['title']}\n", "## Fakta & Riset Dasar\n", "| Fakta | Sumber |", "| :--- | :--- |"]
    for ft in plan.get("facts_table", []):
        sc_lines.append(f"| {ft.get('fact', '')} | {ft.get('source', '')} |")
    sc_lines.append("\n## Naskah 8-Beat\n")
    for b in plan.get("narration_beats", []):
        sc_lines.append(f"- **{b.get('beat', '')}**: {b.get('text', '')}")
    (proj_dir / "SCRIPT.md").write_text("\n".join(sc_lines) + "\n", encoding="utf-8")

    # 2. VISUAL_BIBLE.md
    char_lock = plan["character_lock_en"]
    set_lock = plan["set_lock_en"]
    vb_txt = (
        f"# VISUAL BIBLE — {plan['title']}\n\n"
        f"## Style Lock (Tempel di Setiap Prompt)\n{STYLE_LOCK_EN}\n\n"
        f"## Character Lock: {plan.get('character_name', 'Tokoh Utama')}\n{char_lock}\n\n"
        f"## Set Lock: {plan.get('set_name', 'Diorama Meja')}\n{set_lock}\n\n"
        f"## Negative Prompt Standar\n{NEGATIVE_PROMPT_EN}\n"
    )
    (proj_dir / "VISUAL_BIBLE.md").write_text(vb_txt, encoding="utf-8")

    # 3. PROMPTS.md (Tahap A: 2x2 Grid, Tahap B: 1-Panel Keyframe, Tahap C: I2V)
    shots = plan["shots"]
    grid_prompts = []
    kf_prompts = []
    i2v_prompts = []
    pm = [f"# Paket Prompt Hybrid Claymation — {plan['title']}\n"]

    for g_i in range(0, len(shots), 4):
        grp = shots[g_i : g_i + 4]
        if len(grp) == 4:
            gp = (
                f"2x2 four-panel storyboard grid, seamless thin white dividers, 9:16 vertical aspect ratio. "
                f"{STYLE_LOCK_EN} {char_lock}. {set_lock}. "
                f"Top-left panel: {grp[0]['camera_en']}, {grp[0]['action_composition_en']}. "
                f"Top-right panel: {grp[1]['camera_en']}, {grp[1]['action_composition_en']}. "
                f"Bottom-left panel: {grp[2]['camera_en']}, {grp[2]['action_composition_en']}, {grp[2].get('sculpted_fx_en', '')}. "
                f"Bottom-right panel: {grp[3]['camera_en']}, {grp[3]['action_composition_en']}. "
                f"Consistent character clay face, stitched fabric clothing, golden-hour rim lighting, and miniature tabletop scale across all four panels."
            )
            grid_prompts.append(gp)
            pm.append(f"## Tahap A — Storyboard Grid 2x2 (Shot {grp[0]['id']}-{grp[3]['id']})\n```text\n{gp}\n```\n")

    pm.append("## Tahap B & C — Key Frame 1-Panel (`public/stills/sNN.jpg`) & I2V (`public/clips/sNN.mp4`)\n")
    for s in shots:
        sid = s["id"]
        fx_clause = f" Sculpted FX: {s['sculpted_fx_en']}." if s.get("sculpted_fx_en") else ""
        kfp = (
            f"Single cinematic frame, 9:16 vertical, no split screen, no borders, no text. "
            f"{STYLE_LOCK_EN} {char_lock}. {set_lock}. "
            f"Camera: {s['camera_en']}, focused sharply on {s['focus_en']}. "
            f"Action & Composition: {s['action_composition_en']}.{fx_clause}"
        )
        i2vp = (
            f"Authentic handcrafted stop-motion claymation motion at 12fps tactile cadence, slight handmade micro-jitter in clay surfaces. "
            f"{s['i2v_action_en']}. Subtle slow macro camera push-in. Maintain exact weathered wood texture, woven fabric, "
            f"clay fingerprint details, and warm golden-hour bokeh. No morphing, no melting fingers, no fast camera whips, no text."
        )
        kf_prompts.append(kfp)
        i2v_prompts.append(i2vp)
        pm.append(f"### Shot {sid:02d}\n**Keyframe (`public/stills/s{sid:02d}.jpg`):**\n```text\n{kfp}\n```\n**I2V (`public/clips/s{sid:02d}.mp4`):**\n```text\n{i2vp}\n```\n")

    (proj_dir / "PROMPTS.md").write_text("\n".join(pm), encoding="utf-8")
    return grid_prompts, kf_prompts, i2v_prompts


def get_l4_t5_dit_pipe():
    """Fallback GPU L4 menggunakan Diffusion Transformer T5 300-token (`PixArt-Sigma-XL-2-1024-MS`, 100% public/ungated, BUKAN RealVisXL SDXL!)."""
    global _DIT_PIPE
    if _DIT_PIPE is not None:
        return _DIT_PIPE
    import torch
    from diffusers import PixArtSigmaPipeline

    print("  [GPU L4 T5-XXL DiT Engine] Memuat `PixArt-alpha/PixArt-Sigma-XL-2-1024-MS` fp16 (300-token T5 prompt adherence)...", flush=True)
    pipe = PixArtSigmaPipeline.from_pretrained(
        "PixArt-alpha/PixArt-Sigma-XL-2-1024-MS",
        torch_dtype=torch.float16,
        use_safetensors=True,
    )
    pipe.enable_model_cpu_offload()
    pipe.set_progress_bar_config(disable=True)
    _DIT_PIPE = pipe
    return _DIT_PIPE


def generate_image_multimodal_or_dit(client, avail_models: set, prompt_en: str, ref_images: list, out_jpg: Path, seed: int):
    """
    1. Gemini Native Multimodal Image (`response_modalities=["TEXT", "IMAGE"]`) dengan gambar referensi langsung (`ref-character-hands.jpg` + Grid 2x2)!
    2. Imagen 3/4 (`client.models.generate_images`, `aspect_ratio="9:16"`).
    3. GPU L4 T5-XXL Diffusion Transformer (`PixArt-Sigma-XL-2-1024-MS`, 28 steps) — bebas pemotongan 77-token CLIP!
    """
    if client is not None:
        from google.genai import types
        gem_img_models = []
        imagen_models = []
        for m in sorted(avail_models, reverse=True):
            low = m.lower()
            if "imagen" in low and "veo" not in low:
                imagen_models.append(m)
            elif ("image" in low or "banana" in low) and "imagen" not in low:
                gem_img_models.append(m)

        # Priority 1: Gemini Native Multimodal Image WITH reference photos (fixes previous `["IMAGE"]` bug -> uses `["TEXT", "IMAGE"]`!)
        for gm in gem_img_models[:3]:
            try:
                ref_instruction = (
                    "Match the exact handcrafted macro stop-motion claymation aesthetic, matte clay fingerprint swirls, "
                    "mixed-media miniature wood/wire/fabric textures, character clay face/outfit consistency, and warm golden-hour "
                    "85mm f/2.8 macro bokeh of the attached reference image(s). Generate this image:\n" + prompt_en
                )
                contents = [im for im in ref_images if im is not None] + [ref_instruction]
                resp = client.models.generate_content(
                    model=gm,
                    contents=contents,
                    config=types.GenerateContentConfig(response_modalities=["TEXT", "IMAGE"]),
                )
                for part in resp.candidates[0].content.parts:
                    if getattr(part, "inline_data", None) and part.inline_data.data:
                        b = part.inline_data.data
                        raw = b if isinstance(b, (bytes, bytearray)) else base64.b64decode(b)
                        fit_9x16_rgb(raw, out_jpg)
                        print(f"    [Gemini Multimodal Image `{gm}` + Ref OK] -> {out_jpg.name}", flush=True)
                        return
            except Exception as e_gm:
                print(f"    [Info `{gm}`]: {str(e_gm)[:110]}", flush=True)

        # Priority 2: Imagen 3 / Imagen 4 (`generate_images` 9:16)
        for im_mod in imagen_models[:2]:
            try:
                resp_im = client.models.generate_images(
                    model=im_mod,
                    prompt=prompt_en,
                    config=types.GenerateImagesConfig(number_of_images=1, aspect_ratio="9:16"),
                )
                if resp_im.generated_images:
                    img_b = resp_im.generated_images[0].image.image_bytes
                    raw = img_b if isinstance(img_b, (bytes, bytearray)) else base64.b64decode(img_b)
                    fit_9x16_rgb(raw, out_jpg)
                    print(f"    [Imagen `{im_mod}` 9:16 OK] -> {out_jpg.name}", flush=True)
                    return
            except Exception as e_im:
                print(f"    [Info `{im_mod}`]: {str(e_im)[:110]}", flush=True)

    # Priority 3: Local Colab L4 T5-XXL DiT (`PixArt-Sigma-XL-2-1024-MS`)
    import torch
    pipe = get_l4_t5_dit_pipe()
    gen = torch.Generator(device="cpu").manual_seed(seed)
    img = pipe(
        prompt=prompt_en,
        negative_prompt=NEGATIVE_PROMPT_EN,
        width=768,
        height=1344,
        num_inference_steps=28,
        guidance_scale=4.8,
        generator=gen,
    ).images[0]
    fit_9x16_rgb(img, out_jpg)
    print(f"    [GPU L4 PixArt-Sigma T5 DiT OK] -> {out_jpg.name}", flush=True)


def run_two_stage_visuals_and_i2v(client, avail_models: set, skill_dir: Path, proj_dir: Path, plan: dict, grid_prompts: list, kf_prompts: list, i2v_prompts: list):
    global _DIT_PIPE, _LTX_PIPE
    import torch
    from PIL import Image

    ref_hands = Image.open(skill_dir / "assets/ref-character-hands.jpg").convert("RGB")
    ref_diorama = Image.open(skill_dir / "assets/ref-macro-diorama.jpg").convert("RGB")

    # Tahap A: Generate 2x2 Four-Panel Storyboard Grids FIRST (mengunci konsistensi wajah, baju, set meja, & cahaya!)
    grid_images = []
    for g_idx, gp in enumerate(grid_prompts):
        g_out = proj_dir / f"out/storyboard_grid_{chr(65 + g_idx)}.jpg"
        print(f"  [Tahap A — Storyboard Grid 2x2 #{g_idx + 1}] Mengunci konsistensi tokoh & meja diorama...", flush=True)
        generate_image_multimodal_or_dit(client, avail_models, gp, [ref_hands, ref_diorama], g_out, seed=2026 + g_idx * 17)
        grid_images.append(Image.open(g_out).convert("RGB"))

    # Tahap B: Generate 1-Panel 9:16 Keyframes menggunakan Grid 2x2 Tahap A sebagai referensi langsung!
    for idx, (shot, kfp) in enumerate(zip(plan["shots"], kf_prompts)):
        sid = shot["id"]
        s_out = proj_dir / f"public/stills/s{sid:02d}.jpg"
        active_grid = grid_images[min(len(grid_images) - 1, idx // 4)] if grid_images else ref_hands
        print(f"  [Tahap B — Keyframe 1-Panel Shot {sid:02d}/08] Merender still makro 9:16 terkondisi Grid 2x2...", flush=True)
        generate_image_multimodal_or_dit(client, avail_models, kfp, [active_grid, ref_diorama], s_out, seed=4000 + sid * 29)

    if _DIT_PIPE is not None:
        del _DIT_PIPE
        _DIT_PIPE = None
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()

    # Tahap C: Prompted Stop-Motion Image-to-Video (`Lightricks/LTX-Video` bfloat16 pada GPU >= 20 GB VRAM!)
    vram_gb = torch.cuda.get_device_properties(0).total_memory / (1024 ** 3) if torch.cuda.is_available() else 0.0
    if vram_gb >= 19.5:
        try:
            from diffusers import LTXImageToVideoPipeline
            from diffusers.utils import export_to_video
            print(f"  [Tahap C — GPU L4 {round(vram_gb, 1)} GB Prompted I2V] Memuat `Lightricks/LTX-Video` bfloat16...", flush=True)
            _LTX_PIPE = LTXImageToVideoPipeline.from_pretrained("Lightricks/LTX-Video", torch_dtype=torch.bfloat16)
            _LTX_PIPE.enable_model_cpu_offload()
            _LTX_PIPE.set_progress_bar_config(disable=True)

            for shot, i2vp in zip(plan["shots"], i2v_prompts):
                if not shot.get("is_i2v_hero"):
                    continue
                sid = shot["id"]
                still_p = proj_dir / f"public/stills/s{sid:02d}.jpg"
                clip_p = proj_dir / f"public/clips/s{sid:02d}.mp4"
                in_im = Image.open(still_p).convert("RGB").resize((512, 896), Image.Resampling.LANCZOS)
                gen = torch.Generator(device="cpu").manual_seed(8000 + sid * 31)
                print(f"    [LTX-Video I2V Shot {sid:02d}] Menggerakkan 1 aksi stop-motion terarah...", flush=True)
                frames = _LTX_PIPE(
                    image=in_im,
                    prompt=i2vp,
                    negative_prompt=NEGATIVE_PROMPT_EN,
                    width=512,
                    height=896,
                    num_frames=65,
                    num_inference_steps=26,
                    generator=gen,
                ).frames[0]
                raw_mp4 = proj_dir / f"out/_raw_s{sid:02d}.mp4"
                export_to_video(frames, str(raw_mp4), fps=15)
                # Normalisasi wajib sesuai `references/jebakan.md` baris 15 (H.264 yuv420p 30fps, kuantisasi stop-motion 15fps on twos!)
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-v", "error", "-i", str(raw_mp4),
                        "-vf", "fps=15,fps=30:round=near,scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,unsharp=3:3:0.45",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "17", "-an", str(clip_p),
                    ],
                    check=True,
                )
                raw_mp4.unlink(missing_ok=True)
        except Exception as e_ltx:
            print(f"  [Info LTX-Video I2V -> Mode Still Makro Murni]: {str(e_ltx)[:140]}", flush=True)
        finally:
            if _LTX_PIPE is not None:
                del _LTX_PIPE
                _LTX_PIPE = None
            gc.collect()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()


def compile_original_story_ts_and_audio(proj_dir: Path, mod_name: str, plan: dict, words: list, vo_wav: Path):
    """Menulis `story.ts` (persis skema asli `templates/film/story.ts`, `STOP_STEP = 2`) dan `audio/film_audio.py`."""
    vo_sec = wav_duration_sec(vo_wav)
    total_frames = max(300, int(math.ceil((vo_sec + 0.15) * 30.0)))
    shots = plan["shots"]
    n_shots = len(shots)

    cuts = [0]
    if words and len(words) >= n_shots:
        for i in range(1, n_shots):
            w_idx = min(len(words) - 1, int(round(i * len(words) / n_shots)))
            cf = max(cuts[-1] + 60, int(round(float(words[w_idx]["s"]) * 30.0)) - 2)
            cuts.append(min(total_frames - 54, (cf // 2) * 2))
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
        a_f, b_f = cuts[i], cuts[i + 1]
        clip_p = proj_dir / f"public/clips/s{sid:02d}.mp4"
        has_vid = clip_p.exists() and clip_p.stat().st_size > 20000
        entry = {
            "id": sid,
            "a": a_f,
            "b": b_f,
            "mode": "video" if has_vid else "still",
            "src": f"clips/s{sid:02d}.mp4" if has_vid else f"stills/s{sid:02d}.jpg",
            "light": "golden",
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
    kicks = [[round(ts_shots[len(ts_shots) // 2]["a"] / 30.0, 2), 4.0]]

    orig_story_helper = (proj_dir / f"src/videos/{mod_name}/story.ts").read_text(encoding="utf-8")
    helper_tail = orig_story_helper[orig_story_helper.index("export const clamp01"):]
    story_header = f"""// Auto-compiled from SCRIPT.md & voice/words.json ({plan['title']})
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

    # Tulis `audio/film_audio.py` murni mengikuti `references/audio.md`
    internal_cuts = [s["a"] for s in ts_shots[1:]]
    gate_t0 = round(max(4.0, (ts_shots[-2]["a"] / 30.0) - 0.5), 2)
    gate_t1 = round(min(vo_sec - 0.4, gate_t0 + 1.15), 2)
    audio_code = f"""# Original Claymation Score & Miniature Foley (`references/audio.md`)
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
R0 = rng(1628)
def R():
    return rng(int(R0.integers(1 << 30)))

CUTS = {internal_cuts}
FLASH_FRAME = {flash_at}
KICK_SECS = {[k[0] for k in kicks]}
cues = []
def cue(t, w):
    cues.append((round(float(t), 2), w))

class Band:
    def __init__(self):
        self.tr = {{}}
    def add(self, name, x, t, p=0.0, g=1.0):
        if 0 <= t < DUR:
            if name not in self.tr:
                self.tr[name] = np.zeros((2, N))
            place(self.tr[name], pan(x, p) if np.ndim(x) == 1 else x, t, g)

B = Band()
Q = 60.0 / 102.0
THEME = [(0, 1, 74), (1, 1, 78), (2, 2, 81), (4, 1, 83), (5, 0.5, 81), (5.5, 0.5, 79), (6, 1, 78), (7, 1, 76),
         (8, 1, 74), (9, 1, 78), (10, 1, 81), (11, 1, 86), (12, 2, 85), (14, 2, 81)]
CHORDS = [[50, 57, 62, 66], [43, 55, 59, 62], [50, 57, 62, 66], [45, 55, 61, 64]]

t_bar, cyc = 0.12, 0
while t_bar < DUR - 1.2:
    for b_off, d_q, midi in THEME:
        t = t_bar + b_off * Q
        if t < DUR - 0.4:
            B.add("vibes", I.vibes(F(midi), 0.60, R(), dur=d_q * Q * 1.05), t, 0.15)
            if cyc % 2 == 1:
                B.add("musicbox", I.musicbox(F(midi + 12), 0.42, R(), dur=0.85), t, 0.25)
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
    cue(t_bar, f"music: 8-bar warm miniature theme cycle {{cyc + 1}}")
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
    f.write("# Claymation Sound Cues & Loudness\n\n" + json.dumps(rep, indent=2) + "\n")
print("[Audio Original Mix OK]:", json.dumps(rep), flush=True)
"""
    (proj_dir / "audio/film_audio.py").write_text(audio_code, encoding="utf-8")
    return ts_shots, xfade_map, flash_at


def render_fallback_without_chrome(proj_dir: Path, ts_shots: list, xfade_map: dict, flash_at: int, out_2k_mp4: Path, sheet_jpg: Path):
    """Fallback FFmpeg presisi `Film.tsx` yang mendukung penuh `mode: 'video'` (`public/clips/sNN.mp4`) maupun `mode: 'still'` TANPA `np.roll`!"""
    from PIL import Image

    out_2k_mp4.parent.mkdir(parents=True, exist_ok=True)
    sheet_jpg.parent.mkdir(parents=True, exist_ok=True)
    W, H = 1440, 2560

    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        parts = []
        thumbs = []
        for idx, s in enumerate(ts_shots):
            dur_f = max(12, int(s["b"]) - int(s["a"]))
            dur_sec = round(dur_f / 30.0, 4)
            src_p = proj_dir / "public" / s["src"]
            part_mp4 = td_p / f"seg_{idx:02d}.mp4"
            cam = s.get("cam") or {}
            z0, z1 = float(cam.get("scale0", 1.03)), float(cam.get("scale1", 1.10))

            if s["mode"] == "video" and src_p.exists():
                vf = (
                    f"fps=15,fps=30:round=near,scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
                    f"eq=contrast=1.04:saturation=1.08:gamma_r=1.03:gamma_b=0.97,vignette=PI/7"
                )
                subprocess.run(
                    ["ffmpeg", "-y", "-v", "error", "-stream_loop", "-1", "-i", str(src_p), "-t", str(dur_sec),
                     "-vf", vf, "-c:v", "libx264", "-preset", "fast", "-crf", "17", "-pix_fmt", "yuv420p", "-an", str(part_mp4)],
                    check=True,
                )
                still_ref = proj_dir / f"public/stills/s{int(s['id']):02d}.jpg"
                if still_ref.exists():
                    thumbs.append(still_ref)
            else:
                still_p = proj_dir / f"public/stills/s{int(s['id']):02d}.jpg"
                thumbs.append(still_p)
                vf = (
                    f"scale={int(W * 1.14)}:{int(H * 1.14)}:force_original_aspect_ratio=increase,"
                    f"crop={W}:{H}:x='(iw-{W})/2+((iw-{W})/5)*({z1 - z0:.3f})*(floor(n/2)*2/{max(1, dur_f)})':y='(ih-{H})/2',"
                    f"eq=contrast=1.04:saturation=1.08:gamma_r=1.03:gamma_b=0.97,vignette=PI/7"
                )
                subprocess.run(
                    ["ffmpeg", "-y", "-v", "error", "-loop", "1", "-framerate", "30", "-i", str(still_p), "-t", str(dur_sec),
                     "-vf", vf, "-c:v", "libx264", "-preset", "fast", "-crf", "17", "-pix_fmt", "yuv420p", "-an", str(part_mp4)],
                    check=True,
                )
            parts.append(part_mp4)

        concat_txt = td_p / "list.txt"
        concat_txt.write_text("\n".join(f"file '{p}'" for p in parts) + "\n", encoding="utf-8")
        vid_only = td_p / "vid.mp4"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(vid_only)], check=True)
        mix_wav = proj_dir / "audio/out/mix.wav"
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(vid_only), "-i", str(mix_wav),
             "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "320k", "-shortest", str(out_2k_mp4)],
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


def produce_single_claymation_film(skill_dir: Path, work_root: Path, topic: str, voice_name: str = "Aoede", shared_nm: Path | None = None) -> dict:
    from google import genai
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY diperlukan untuk merancang naskah fakta & prompt claymation.")
    client = genai.Client(api_key=api_key)
    try:
        avail_models = {m.name.replace("models/", "") for m in client.models.list()}
    except Exception:
        avail_models = set()

    print(f"=== [1/7] Merancang Naskah 8-Beat Berbasis Fakta & Diorama Makro: {topic} ===", flush=True)
    plan = design_authentic_claymation_film(client, avail_models, topic, voice_name=voice_name)
    slug = re.sub(r"[^a-z0-9\-]+", "-", plan.get("slug", "clay-film").lower()).strip("-") or "clay-film"
    mod_name = slug.replace("-", "_")

    proj_dir = work_root / slug
    if proj_dir.exists():
        shutil.rmtree(proj_dir)
    subprocess.run([sys.executable, str(skill_dir / "scripts/init_project.py"), str(proj_dir), mod_name], check=True)
    if shared_nm is not None and shared_nm.exists() and not (proj_dir / "node_modules").exists():
        (proj_dir / "node_modules").symlink_to(shared_nm, target_is_directory=True)

    print("=== [2/7] Sintesis Voice-Over & Timing Kata (`scripts/stt.py` -> `voice/words.json`) ===", flush=True)
    vo_wav, words = synthesize_story_vo_and_words(client, avail_models, plan, proj_dir)

    print("=== [3/7] Menulis `SCRIPT.md`, `VISUAL_BIBLE.md`, & `PROMPTS.md` (Grid 2x2 + Keyframe + I2V) ===", flush=True)
    grid_prompts, kf_prompts, i2v_prompts = write_docs_script_bible_prompts(proj_dir, plan)

    print("=== [4/7] Menjalankan Alur Visual 2 Tahap (`2x2 Grid` -> `1-Panel Keyframe` -> `Prompted I2V`) ===", flush=True)
    run_two_stage_visuals_and_i2v(client, avail_models, skill_dir, proj_dir, plan, grid_prompts, kf_prompts, i2v_prompts)

    print("=== [5/7] Menyusun `story.ts` & Musik Tema 8 Birama + Foley Miniatur (`audio/film_audio.py`) ===", flush=True)
    ts_shots, xfade_map, flash_at = compile_original_story_ts_and_audio(proj_dir, mod_name, plan, words, vo_wav)
    subprocess.run([sys.executable, "audio/film_audio.py"], cwd=proj_dir, check=True)

    out_2k_mp4 = proj_dir / f"out/{slug}_2K_1440x2560.mp4"
    sheet_jpg = proj_dir / "out/r1/v_sheet.jpg"
    mid_frames = ",".join(str((s["a"] + s["b"]) // 2) for s in ts_shots)

    print("=== [6/7] Render Lembar Kontak `v_sheet.jpg` & Master 2K (`scale = 4/3` -> `1440x2560`) ===", flush=True)
    if (proj_dir / "node_modules").exists() and shutil.which("node"):
        try:
            subprocess.run(["node", "scripts/stills.js", "out/r1/v_", mid_frames, "0.5"], cwd=proj_dir, check=True, timeout=120)
            subprocess.run(["node", "scripts/render.js", str(out_2k_mp4), "4/3"], cwd=proj_dir, check=True, timeout=420)
        except Exception as rem_e:
            print(f"  [Remotion Linux Fallback]: {str(rem_e)[:120]}", flush=True)
            render_fallback_without_chrome(proj_dir, ts_shots, xfade_map, flash_at, out_2k_mp4, sheet_jpg)
    else:
        render_fallback_without_chrome(proj_dir, ts_shots, xfade_map, flash_at, out_2k_mp4, sheet_jpg)

    print("=== [7/7] Menjalankan QA Per-Frame Stop-Motion (`scripts/qa_clay.py`) & Salinan Ringan Drive ===", flush=True)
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
    subprocess.run([sys.executable, "-I", "scripts/qa_clay.py", str(out_2k_mp4), str(qa_dir), str(shots_json)], cwd=proj_dir, check=True)
    qa_obj = json.loads((qa_dir / "qa.json").read_text(encoding="utf-8"))

    # Siapkan juga versi Full HD 1080x1920 ringan (< 6.8 MB) agar langsung dapat disalin mulus ke Google Drive tanpa kena batas RPC 10 MB!
    out_drive_fhd = proj_dir / f"out/{slug}_Drive_FHD_1080p.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-i", str(out_2k_mp4),
            "-vf", "scale=1080:1920", "-c:v", "libx264", "-preset", "medium", "-crf", "23",
            "-maxrate", "1.15M", "-bufsize", "2.3M", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
            "-movflags", "+faststart", str(out_drive_fhd),
        ],
        check=True,
    )

    return {
        "slug": slug,
        "title": plan["title"],
        "project_dir": proj_dir,
        "mp4_2k": out_2k_mp4,
        "mp4_drive_fhd": out_drive_fhd,
        "storyboard_grids": sorted((proj_dir / "out").glob("storyboard_grid_*.jpg")),
        "contact_sheet": sheet_jpg,
        "cover_jpg": proj_dir / "public/stills/s01.jpg",
        "qa_json": qa_dir / "qa.json",
        "qa_issues": len(qa_obj.get("issues", [])),
        "shot_count": len(ts_shots),
        "video_clip_count": sum(1 for s in ts_shots if s["mode"] == "video"),
    }
