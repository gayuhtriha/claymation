---
name: claymation-film
description: >-
  CLAYMATION FILM: pembuat video cerita claymation makro fotorealistis bergaya miniatur stop-motion (tanah liat
  bertekstur sidik jari, material mixed-media kayu/kain/kawat/madu, lensa makro bokeh dangkal, cahaya golden hour
  hangat, ritme stop-motion 12-15 fps) dengan alur Hybrid AI Visual (Bible karakter & diorama + prompt storyboard
  4-panel + prompt Image-to-Video atau animated stills) yang dirakit presisi ke voice-over menggunakan Remotion,
  musik & SFX hasil sintesis Python, QA otomatis, dan ekspor MP4 2K (9:16 default atau 16:9, durasi sampai 10 menit).
  Gunakan skill ini setiap kali user ingin membuat video claymation, claymotion, clay animation, stop-motion tanah
  liat, storyboard miniatur diorama, atau melampirkan VO/naskah untuk dijadikan film claymation 2K, meskipun user
  tidak menyebut nama skill ini. Seluruh komunikasi dengan user memakai Bahasa Indonesia.
---

# Claymation Film

Pipeline produksi film cerita **macro photorealistic claymation** (gaya studio miniatur stop-motion) secara hybrid:
desain visual & klip gerak disiapkan lewat Character/Diorama Bible + prompt storyboard & Image-to-Video (atau mode
animated stills), lalu seluruh klip dirakit presisi terhadap timing kata voice-over di Remotion lengkap dengan
grading studio hangat, ritme stop-motion, musik orisinal + SFX sintetis, QA per frame, dan ekspor MP4 2K.

## Kapan Menggunakan Skill Ini

- User meminta pembuatan video cerita, edukasi, sains, sejarah, atau komersial bergaya claymation, claymotion,
  clay animation, atau stop-motion miniatur tanah liat.
- User melampirkan voice-over (VO) atau naskah dan ingin mengubahnya menjadi film claymation siap render 2K.
- User meminta storyboard 4-panel claymation, Character/Diorama Bible, atau paket prompt gambar & I2V untuk proyek
  stop-motion.

## Aturan Produksi (Berlaku untuk Setiap Film)

- **Bahasa komunikasi:** Selalu gunakan Bahasa Indonesia saat berkomunikasi dengan user. Bahasa VO mengikuti
  naskah/VO yang diberikan user.
- **Format default 9:16:** Gunakan `9:16` (1080x1920, ekspor 2K 1440x2560) untuk Shorts/Reels/TikTok. Pakai `16:9`
  (1920x1080, ekspor 2K 2560x1440) hanya jika user meminta landscape atau YouTube. Atur di
  `src/videos/<nama>/format.ts`.
- **Durasi maksimal 10 menit** (18.000 frame pada 30 fps). Jika VO lebih panjang, minta user memotong atau membagi
  menjadi beberapa episode. Durasi film = durasi VO + ekor ~0.1 detik.
- **Tanpa teks/caption/label di layar** kecuali user meminta secara eksplisit. Biarkan visual yang bercerita.
- **Standar audio & mix:** Gain VO tidak diubah. Musik dinormalisasi ke (LUFS VO - 8) lalu ducking -3 dB saat VO
  berbicara; SFX bus di (LUFS VO - 14); limiter look-ahead -1.2 dBTP.
- **Fakta & riset:** Untuk cerita edukasi/sejarah/sains, semua fakta dan lelucon harus berbasis fakta nyata (catat
  sumber di `SCRIPT.md`).
- **Ekspor final 2K:** Skala tepat `4/3` (`1.3333333333333333`) agar resolusi 1440x2560 / 2560x1440 bilangan bulat.
- **Simpan & catat progres:** Perbarui `NOTES.md` di folder proyek setelah setiap tahap selesai. Setelah naskah dan
  Visual Bible disetujui, kerjakan tahap perakitan langsung tanpa bertanya berulang di setiap langkah kecil.

## Bahan & Lingkungan

- **Input utama:** Naskah + rekaman VO (`voice/voice.wav`). Jika user baru memberi topik, bantu riset fakta, tulis
  `SCRIPT.md` sesuai formula di `references/kamera-cerita.md`, minta persetujuan, lalu minta user merekam VO.
- **Input visual (dijalankan user di generator gambar/video pilihan):** Aset gambar storyboard (`public/stills/`)
  dan/atau klip Image-to-Video (`public/clips/`) yang dihasilkan dari paket prompt di `PROMPTS.md`.
- **Lingkungan lokal:** Node >= 22, Python 3 (`numpy`, `scipy`, `faster-whisper`), `ffmpeg` + `ffprobe`. Remotion
  `4.0.539`, React `19.2.3`, TypeScript `5.9.3` (sesuai `templates/project/package.json` dengan `"type": "module"`).

## Alur Kerja

Simpan seluruh pekerjaan dalam satu folder proyek (misal `<proyek>/`). Variabel `$S` merujuk pada folder skill ini.
Lihat gambar acuan estetika di `$S/assets/ref-macro-diorama.jpg` dan `$S/assets/ref-character-hands.jpg`.

### 1. Fakta, Naskah, dan Timing Kata

1. Tulis `SCRIPT.md`: tabel fakta + sumber (jika cerita informatif) diikuti naskah per beat (hook, latar, eskalasi,
   momen puncak/gagal, analogi/penjelasan, akibat, penutup). Baca `references/kamera-cerita.md`.
2. Salin rekaman VO ke `voice/voice.wav`, lalu jalankan transkripsi timing per kata:

```bash
python scripts/stt.py voice/voice.wav voice/words.json id "<daftar istilah sulit>"
```

3. Cocokkan `voice/words.json` dengan naskah dan perbaiki ejaan atau timestamp kata kunci secara manual. Semua cut,
   reaksi visual, dan SFX ditempel ke timestamp kata (jatuh 0-3 frame sebelum kata terucap; `frame = detik * 30`).

### 2. Inisialisasi Proyek Remotion

Jalankan skrip inisialisasi untuk menyalin seluruh template dan mengatur path `src/Root.tsx`:

```bash
python $S/scripts/init_project.py <proyek> <nama>
cd <proyek> && npm install && npx tsc --noEmit
```

Atur `FORMAT` (`"9:16"` atau `"16:9"`) di `src/videos/<nama>/format.ts`.

### 3. Visual Bible & Paket Prompt (`VISUAL_BIBLE.md` + `PROMPTS.md`)

Baca `references/gaya-claymation.md` secara menyeluruh sebelum menulis prompt.

1. Susun `VISUAL_BIBLE.md` yang mengunci:
   - Profil karakter (bentuk kepala/wajah plastisin, tekstur sidik jari, warna kulit hangat dengan subsurface lembut,
     pakaian mixed-media seperti flanel/wol/jerami).
   - Profil diorama & properti (skala miniatur, material nyata seperti kayu berserat, kawat kasa, cairan mengilap,
     efek uap/angin berupa pita tanah liat/silikon pahatan).
   - Pencahayaan & lensa konsisten (golden hour hangat / studio daylight lembut, shallow macro DOF, tanpa teks).
2. Pecah naskah + `words.json` menjadi shot berdurasi 3-6 detik, lalu tulis `PROMPTS.md` berisi:
   - Prompt **Storyboard 4-Panel (2x2 grid)** per adegan untuk cek konsistensi karakter & palet sebelum animasi.
   - Prompt **Key Frame 1-Panel** per shot (rasio sesuai `FORMAT`) beserta nama file tujuan (`public/stills/s01.jpg`).
   - Prompt **Image-to-Video (I2V)** per shot dengan arahan gerak stop-motion halus dan nama file tujuan
     (`public/clips/s01.mp4`).

**Langkah manual user:** User meng-generate gambar dan/atau klip video memakai `PROMPTS.md`, lalu menaruh hasilnya
di `public/stills/` dan/atau `public/clips/` sesuai penamaan file. Jika sebagian shot hanya berupa gambar still,
mesin Remotion mendukung mode `still` (macro parallax + ritme stop-motion).

### 4. Rencana Timeline & Perakitan (`story.ts` + `Film.tsx`)

Baca `references/mesin-remotion.md`.

1. Isi `src/videos/<nama>/story.ts`:
   - `TOTAL` (total frame sesuai durasi VO), `STOP_STEP` (2 = 15 fps on twos, atau 3 untuk 10 fps).
   - Daftar `SHOTS`: `id`, `a`, `b`, `mode` (`"video"` atau `"still"`), `src` (path relatif di `public/`), `light`
     (`"studio"` atau `"golden"`), `trimStart`, `playbackRate`, dan parameter kamera `cam` (zoom/pan/tilt halus).
   - `XFADE` (crossfade 8-12 frame saat pindah lokasi/waktu), `FLASH_AT` (opsional kilat setelah hook), dan `KICKS`
     (guncangan benturan berdurasi 7 frame).
2. Untuk film panjang (> 2 menit), pecah `SHOTS` per bab (`bab1.ts`, `bab2.ts`, ...) lalu gabungkan di `story.ts`.

### 5. Cek Tampilan Still & Lembar Kontak

Render 1 frame perwakilan per shot untuk memeriksa framing, warna, transisi, dan memastikan tidak ada clip kosong:

```bash
node scripts/stills.js out/r1/v_ <daftar_frame_dipisah_koma> 0.5
```

Periksa `out/r1/v_sheet.jpg` menggunakan daftar cek di `references/gaya-claymation.md` (konsistensi karakter,
pencahayaan, bebas teks/artefak AI, rasio framing 9:16 tidak memotong subjek utama). Ulangi sampai seluruh shot rapi.

### 6. Musik Orisinal, Foley Claymation, dan Mix Audio

Baca `references/audio.md`.

1. Salin `audio/film_audio.py` dan sesuaikan konstanta timing dari `story.ts`, tema musik orisinal (8 birama yang
   diulang dengan variasi emosi), serta daftar event SFX dan foley miniatur dari `sfx_gen.py` + `clay_foley.py`.
2. Kunci dulu seluruh timing shot di `story.ts` sebelum menjalankan audio:

```bash
cd audio && python film_audio.py
```

3. Verifikasi `audio/out/cues.md` dan angka loudness (VO utuh, musik sekitar -8 LU di bawah VO sebelum ducking, SFX
   sekitar -14 LU di bawah VO, true peak <= -1.2 dBTP).

### 7. Preview Penuh & QA Stop-Motion

1. Render preview cepat skala `0.5`:

```bash
node scripts/render.js out/preview.mp4 0.5
```

2. Tulis `out/shots.json` dari `story.ts` (`{"cuts": [...], "xfade": {...}, "flash": [...], "shots": [...]}`),
   lalu jalankan QA khusus stop-motion:

```bash
python -I scripts/qa_clay.py out/preview.mp4 out/qa_preview out/shots.json
```

3. Periksa `out/qa_preview/qa.json` dan seluruh lembar kontak `shotNNN.jpg` untuk menangkap frame hitam/putih,
   klip macet (beku >= 15 frame), loncatan tak terduga (pop), atau drift sinkronisasi audio.

### 8. Render Final 2K & Serah Terima

1. Jalankan render final 2K per potongan 1 menit (aman dilanjutkan jika terhenti, otomatis mux `audio/out/mix.wav`):

```bash
node scripts/render.js out/<Nama>_2K.mp4 4/3
```

2. Jalankan `scripts/qa_clay.py` ulang pada file final 2K.
3. Serahkan lokasi file final, ringkasan shot, laporan QA/loudness, dan perbarui `NOTES.md`. Tawarkan pembersihan
   folder temp bundle (`D:/remotion-tmp/remotion-webpack-bundle-*`) hanya setelah user menyetujui hasil akhir.

## Jebakan Umum (Ringkas)

- **Inkonsistensi wajah/baju antar shot AI:** Jangan menulis prompt shot secara terpisah; selalu tempel blok
  deskripsi karakter identik dari `VISUAL_BIBLE.md` dan pakai panel storyboard 2x2 sebagai referensi konsistensi.
- **Gerakan AI terlalu licin seperti CGI plastik:** Tambahkan instruksi stop-motion di prompt I2V DAN aktifkan
  kuantisasi frame (`STOP_STEP = 2`) di `Film.tsx` agar ritme gerak terasa nyata on twos.
- **Error tinggi bukan bilangan bulat di Remotion:** Selalu gunakan `4/3` di `render.js` (dikonversi ke
  `1.3333333333333333`), bukan `1.3333`.
- **Track audio kosong saat mux:** `render.js` sudah memakai `-map 0:v:0 -map 1:a:0`; jangan ubah flag ini.

## Referensi

- `references/gaya-claymation.md` - DNA visual makro claymation, template Visual Bible, formula prompt storyboard
  4-panel & I2V, daftar cek kualitas still.
- `references/kamera-cerita.md` - Formula naskah 8 beat, struktur multi-bab, tata bahasa kamera, framing 9:16/16:9.
- `references/mesin-remotion.md` - Peta file `templates/film/`, mode `video` vs `still`, efek stop-motion & grading.
- `references/audio.md` - Sintesis musik, foley organik miniatur (`clay_foley.py`), ducking VO, dan standar mix.
- `references/jebakan.md` - Masalah teknis yang pernah terjadi (Remotion, ffmpeg, faster-whisper, AI drift, QA) dan
  solusinya.

## Eksekusi Otomatis Headless Google Colab L4 (`scripts/colab_base_pipeline.py`)

Saat dijalankan otomatis tanpa browser di GPU Google Colab L4:
- Tetap jalankan **Alur Visual 2 Tahap** (`Tahap A: Storyboard Grid 2x2` terkondisi `assets/ref-character-hands.jpg` & `assets/ref-macro-diorama.jpg` -> `Tahap B: Key Frame 1-Panel 9:16` terkondisi Grid 2x2 -> `Tahap C: Klip I2V 1 aksi lambat` dengan `Lightricks/LTX-Video` / `Veo` yang dinormalisasi H.264 `yuv420p` 30fps). Jangan pernah memakai model potret SDXL 77-token (`RealVisXL`) atau pergeseran piksel `np.roll`.
- Di Ubuntu 24.04 (`noble`) headless, pasang pustaka Chromium `libnss3 libatk1.0-0t64 libatk-bridge2.0-0t64 libcups2t64 libdrm2 libxkbcommon0 libxcomposite1 libxdamage1 libxrandr2 libgbm1 libasound2t64` dan gunakan `gl: "swangle"` pada `scripts/render.js` serta `scripts/stills.js` untuk mengekspor MP4 Full HD `1080x1920` (`scale = 1`, tajam 1:1 sesuai kanvas `format.ts`).
