# Audio: Musik Orisinal, Foley Claymation, dan Mix

Seluruh musik dan SFX disintesis sendiri memakai Python (`numpy` + `scipy`) tanpa aset luar: `dsp.py`,
`instruments.py`, `sfx_gen.py`, dan `clay_foley.py`. Contoh struktur lengkap ada di `film_audio.py`: salin, lalu
ganti bagian konstanta timing gambar, komposisi musik, dan daftar event SFX.

## 1. Instrumen (`instruments.py`)

Cocok untuk nuansa hangat miniatur & storytelling claymation:

- **Akustik hangat & whimsical:** `pluck` (pizzicato), `musicbox`, `vibes` (vibraphone), `glock`, `triangle`, `brush`.
- **Tiup & ekspresif:** `fife`, `whistle` (siulan frasa dengan portamento), `brass(f, dur, vel, r, kind="tuba"|"horn"|"stab"|"soft", fall=...)`.
- **Perkusi & drama:** `timpani`, `snare`, `snare_roll(t0, t1, v0, v1, r)`, `cymbal`.
- **Atmosfer:** `pad(freqs, dur, vel, r, att, rel, warm, detune, trem=TR(hz))`. Catatan: `trem` harus fungsi waktu
  (pakai helper `TR(hz)`), bukan angka. Konversi nada MIDI ke Hz: `I.m2f(midi)`.

## 2. SFX Umum (`sfx_gen.py`) & Foley Miniatur (`clay_foley.py`)

- **`sfx_gen.py`:** `creak` (kayu), `clink`, `rattle`, `boot`, `whoosh`, `wood_crack`, `bubbles`, `splash_big`,
  `water_bed`, `vox`/`oof`/`whoa`/`babble`/`hurrah`/`applause`, `bird_chirps`, `crickets`, `breeze`, `flag_flutter`,
  `push_thump`, `hammer_hit`, `stroll_step`.
- **`clay_foley.py` (khusus diorama claymation):**
  - `clay_squish(r, wet=0.4)`: suara plastisin ditekan/ditempel (seperti menekan sumbat tanah liat ke kotak kayu).
  - `mini_wood_tap(r, pitch=1.0)`: ketukan kayu miniatur kecil yang kering dan intim.
  - `cloth_rustle(dur, r)`: gesekan kain flanel/felt halus saat tangan karakter bergerak.
  - `bee_buzz(dur, r, count=5, f0=195.0)`: dengung serangga/lebah miniatur yang hangat untuk diorama alam.
  - `soft_pop(r, pitch=1.0)`: letupan lembut untuk gelembung uap clay atau munculnya objek kecil.
  - `room_tone(dur, r, level=0.15)`: suasana ruang studio/alam lembut agar jeda VO tidak terasa kosong digital.

## 3. Prinsip Musik untuk Claymation

- Buat **satu tema orisinal 8 birama** dengan warna hangat (pizzicato + vibraphone/musicbox + bass tuba lembut)
  yang diulang di pembuka, variasi tengah, dan penutup.
- **Hening adalah alat komedi & fokus:** Matikan musik 1-1.5 detik (memakai `gate` di bagian MIX) saat punchline
  atau momen foley makro yang sangat intim (misal suara sumbat plastisin masuk ke lubang kayu).
- Tempel aksen musik (`timpani`, `glock`, `pluck` rendah) pada frame yang sama dengan cut besar atau `KICKS`.

## 4. Standar Mix (Bagian Akhir `film_audio.py`)

- VO dibaca dari `voice/voice.wav`, di-resample ke 48 kHz, **gain tidak diubah**.
- Musik dinormalisasi ke `(LUFS VO - 8)`, lalu ducking `-3 dB` pada setiap kata di `voice/words.json` (+80 ms
  sebelum, +150 ms sesudah, dihaluskan 120 ms).
- SFX bus dinormalisasi ke `(LUFS VO - 14)` agar foley miniatur terdengar intim tanpa menenggelamkan narasi.
- Limiter look-ahead `-1.2 dBTP`, fade-in 20 ms, fade-out 1.2 detik. Panjang tepat `TOTAL / 30` detik.
- Keluaran: `audio/out/mix.wav` (48 kHz stereo 24-bit) + `stem_voice.wav`, `stem_music.wav`, `stem_sfx.wav`, dan
  `audio/out/cues.md` (daftar cue + laporan loudness).

## 5. Film Panjang (3-10 Menit)

- Proses sintesis naik linear (~4 menit per 90 detik film; 10 menit sekitar 30-45 menit -> jalankan di background).
- Batasi jumlah suara `crowd` / `bee_buzz` per adegan agar waktu render audio tetap cepat.
- Simpan stem per babak jika perlu revisi parsial.
