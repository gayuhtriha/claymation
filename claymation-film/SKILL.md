---
name: claymation-film
description: >-
  CLAYMATION FILM (V6.0 Pure Macro Claymation & 10fps Stop-Motion Edition): pembuat video cerita claymation makro
  fotorealistis bergaya miniatur stop-motion (tanah liat plastisin matte bertekstur sidik jari, material mixed-media
  kayu/kain/kawat/resin, lensa makro bokeh dangkal, cahaya golden hour 3/4 rim light hangat, ritme stop-motion 10-15 fps
  tanpa teks/stiker di layar) dengan alur Hybrid AI Visual (VISUAL_BIBLE + PROMPTS Grid 2x2 + Keyframe 28-step +
  klip gerak Image-to-Video / deretan jepretan 10fps di React Remotion), disinkronkan presisi ke timing kata voice-over,
  musik tema 8 birama & foley plastisin sintetis Python (gain VO asli utuh), QA otomatis, dan ekspor MP4 2K (skala 4/3).
---

# Claymation Film (Pure Macro Stop-Motion V6.0)

Pipeline produksi film cerita **macro photorealistic claymation** (gaya studio miniatur stop-motion) secara hybrid:
desain visual & klip gerak disiapkan lewat `VISUAL_BIBLE.md` + `PROMPTS.md` (Grid 2x2, Keyframe 1-Panel, & gerak
Image-to-Video / deretan jepretan 10fps), lalu dirakit presisi terhadap timing kata voice-over di Remotion lengkap
dengan ritme stop-motion `STOP_STEP = 3` (10 fps), grading studio hangat, musik orisinal + foley plastisin sintetis,
QA per frame (`qa_clay.py`), dan ekspor MP4 2K (`scale = 4/3` -> `1440x2560`).

## Aturan Produksi Wajib (Sesuai Skill Awal)

- **Tanpa teks/caption/label/stiker vektor di layar** kecuali user meminta secara eksplisit. Biarkan boneka tanah liat
  dan detail diorama makro yang bercerita.
- **DNA Visual Claymation Murni (`references/gaya-claymation.md`):** Seluruh karakter dan set wajib berupa pahatan
  plastisin matte bertekstur sidik jari (`fingerprint swirls` & lekukan jempol), dipadu material miniatur nyata (kayu
  berserat kasar, flanel/katun berjahit, kawat kasa, tetesan resin/madu, sulur uap tanah liat semi-transparan), cahaya
  *golden-hour 3/4 rim light*, dan lensa makro 85mm f/2.8 (`assets/ref-macro-diorama.jpg` & `assets/ref-character-hands.jpg`).
  **Dilarang** memakai model turbo 4-step murahan atau gaya non-clay yang merusak anatomi tangan/wajah.
- **Gerak Stop-Motion Nyata di React (`Film.tsx` + `story.ts` + `format.ts`):**
  - `STOP_STEP = 3` (10 fps patah-patah taktil di atas kanvas 30 fps) atau `2` (15 fps *on twos*).
  - Mendukung `mode: "frames"` (deretan foto pose 10fps dari klip I2V yang di-*step* langsung oleh React setiap `STOP_STEP`
    frame tanpa interpolasi 30fps!), `mode: "video"` (klip `public/clips/sNN.mp4` H.264 `yuv420p` terkuantisasi), dan
    `mode: "still"` (kamera patah-patah *stepped rig*, *clay-boil* nyata, *thumb-squash*, & kedipan eksposur lampu
    studio 10fps).
- **Ritme Potongan Rapat Sinkron Kata (`references/kamera-cerita.md`):**
  - Buat VO & `voice/words.json` (`scripts/stt.py`) lebih dulu, lalu bagi menjadi **8–12 shot pendek (3–4.5 detik/shot)**
    yang jatuh **0–3 frame sebelum kata kunci**, memakai **Hard Cut** tajam (`XFADE` hanya untuk perpindahan babak/waktu),
    `FLASH_AT` sesudah hook, dan guncangan benturan 7-frame `KICKS`.
- **Standar Audio & Mix Orisinal (`references/audio.md`):**
  - **Gain VO tidak diubah.** Musik tema hangat 8 birama (`pluck`, `vibes`/`musicbox`, `glock`, `tuba`/`horn`, `timpani`)
    dinormalisasi ke `(LUFS VO - 8)` + ducking `-3 dB` per kata + **Silence Gate (`gate` ~1.1 detik)** menjelang
    *punchline* agar foley plastisin (`clay_squish`, `mini_wood_tap`, `cloth_rustle`, `soft_pop`) terdengar intim;
    SFX bus di `(LUFS VO - 14)`; limiter `-1.2 dBTP`.
- **Ekspor Final 2K:** Gunakan skala `4/3` (`1.3333333333333333` -> `1440x2560` bulat) di `scripts/render.js` dengan
  `FILM_CONCURRENCY=8` di mesin GPU L4.

## Alur Kerja Manual / Satuan (`init_project.py`) & Otomatis Colab L4 (`scripts/pabrik_clay_v6.py`)

1. **Proyek Satuan:**
   - `python scripts/stt.py voice/voice.wav voice/words.json id`
   - `python scripts/init_project.py <proyek> <nama>`
   - Susun `VISUAL_BIBLE.md` + `PROMPTS.md`, isi `public/stills/`, `public/clips/`, atau `public/frames/`, tulis
     `src/videos/<nama>/story.ts` & `audio/film_audio.py`.
   - Cek lembar kontak `node scripts/stills.js out/r1/v_ 40,160,320 0.5`, render `node scripts/render.js out/Final_2K.mp4 4/3`,
     lalu audit `python -I scripts/qa_clay.py out/Final_2K.mp4 out/qa out/shots.json`.
2. **Eksekusi Hybrid Otomatis di Google Colab L4 (`scripts/pabrik_clay_v6.py`):**
   - Menjalankan seluruh 8 tahap di atas secara utuh di dalam kernel Python Colab L4 (`22.5 GB VRAM` + `53 GB RAM`):
     naskah 8-Beat (`qa_script.py >= 85`) -> VO 2-pembicara (`Aoede`/`Leda` wanita terkunci) + `stt.py` (`words.json`) ->
     `VISUAL_BIBLE.md` + `PROMPTS.md` -> Keyframe 9:16 claymation murni (`RealVisXL_V4.0` / `SDXL` 26-28 step Karras +
     Negative Prompt lengkap, atau Gemini Image + gambar referensi asli) -> Gerak Stop-Motion I2V 10fps di GPU L4
     (`Lightricks/LTX-Video` / `SVD-XT` -> `public/frames/` & `public/clips/`) -> `story.ts` & `film_audio.py` ->
     render 2K `FILM_CONCURRENCY=8` + `qa_clay.py` -> simpan ke `/ClayStudio_V52/Final_Drive_Output/`.
