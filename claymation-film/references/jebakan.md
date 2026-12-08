# Jebakan yang Pernah Terjadi (dan Solusinya)

## 1. Render Remotion & Muxing

- **"height prop must be an integer, but is 1439.964":** Skala `1.3333` kurang presisi untuk 2K. Selalu pakai
  argumen `4/3` di `render.js` (yang dikonversi ke `1.3333333333333333`).
- **Disk penuh saat render ulang:** Setiap bundle Remotion menyalin seluruh isi `public/` (termasuk klip video)
  ke folder temp dan tidak otomatis menghapusnya. Arahkan `TEMP_DIR` ke drive besar (`D:/remotion-tmp`, sudah
  otomatis di `render.js` dan `stills.js`), lalu bersihkan `remotion-webpack-bundle-*` setelah proyek selesai
  (tanya user dulu).
- **Audio hilang atau ganda setelah mux:** Remotion menulis track audio kosong saat render video. Selalu gunakan
  `-map 0:v:0 -map 1:a:0` (sudah terpasang di `render.js`).
- **Klip video terlalu berat / gagal decode di Chromium:** Pastikan klip di `public/clips/` berformat MP4 H.264
  (`yuv420p`, tanpa variable framerate). Jika klip sumber bermasalah, normalisasi dulu dengan:
  `ffmpeg -i input.mp4 -c:v libx264 -pix_fmt yuv420p -r 30 -an public/clips/s01.mp4`.

## 2. Konsistensi Visual & Klip AI Claymation

- **Wajah atau pakaian berubah antar shot:** Jangan menulis prompt shot tanpa mengulang blok karakter dari
  `VISUAL_BIBLE.md`. Selalu hasilkan grid storyboard 2x2 terlebih dahulu untuk memverifikasi konsistensi sebelum
  membuat key frame 1-panel.
- **Tangan meleleh atau objek berubah bentuk di I2V:** Prompt I2V terlalu banyak aksi dalam 1 klip. Batasi
  maksimal 1 aksi fisik lambat per klip 4-5 detik. Jika klip I2V tetap rusak di detik akhir, potong durasinya lewat
  `a`/`b` atau ganti shot tersebut ke `mode: "still"` dengan macro push-in + `boil`.
- **Gerakan terasa terlalu mulus seperti CGI:** Naikkan kesan stop-motion dengan `STOP_STEP = 2` (15 fps) atau `3`
  (10 fps) di `format.ts` / per shot, dan aktifkan `boil: 0.8` pada shot mode `still`.
- **Warna antar klip belang (ada yang terlalu dingin/terlalu oranye):** Setel `light: "golden"` atau `"studio"`
  secara konsisten per babak di `story.ts` agar lapisan color grade menyatukan tone antar shot.

## 3. QA Stop-Motion (`qa_clay.py`)

- **Peringatan palsu `beku` pada stop-motion:** Pada ritme on twos (15 fps) atau on threes (10 fps), 2-3 frame
  berurutan memang identik secara sengaja. Karena itu gunakan `scripts/qa_clay.py` yang memakai ambang `beku>=15`
  frame (0.5 detik) dan toleransi loncatan kecil stop-motion.
- **Cut terencana dilaporkan sebagai `pop`:** Selalu sertakan `out/shots.json` sebagai argumen ke-3 saat menjalankan
  `qa_clay.py`.

## 4. Python & Alat Pendukung

- **faster-whisper gagal decode audio dengan PyAV baru:** Jangan ubah pembacaan ffmpeg di `scripts/stt.py`; skrip
  sudah membaca audio langsung ke numpy 16 kHz. Jika CUDA tidak memiliki `cublas64_12.dll`, skrip otomatis jatuh ke
  CPU `int8`.
- **`instruments.pad(trem=...)` error tipe data:** `trem` wajib berupa fungsi waktu `lambda t: ...` (pakai helper
  `TR(hz)`), bukan angka float.
- **File `.ts` sementara di dalam `out/` ikut ter-typecheck:** Beri ekstensi `.txt` untuk file debug sementara.
