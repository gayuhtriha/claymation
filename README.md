# Claymation Film Studio (Pure Base-Skill Edition V1.0)

Pipeline produksi film cerita **macro photorealistic claymation Full HD (`1080x1920`)** berbasis 100% base skill asli `claymation-film`:
1. **Alur Visual 2 Tahap (`references/gaya-claymation.md`)**:
   - **Tahap A**: Storyboard Grid 4-Panel (`2x2`) terkondisi gambar referensi asli (`assets/ref-character-hands.jpg` & `assets/ref-macro-diorama.jpg`).
   - **Tahap B**: Key Frame 1-Panel `9:16` (`public/stills/s01.jpg`..`s08.jpg`) terkondisi Grid `2x2` agar karakter, pakaian mixed-media, dan set meja diorama konsisten.
   - **Tahap C**: Gerak Stop-Motion I2V berprompt (`public/clips/sNN.mp4` via `Lightricks/LTX-Video` di L4) + `Film.tsx` `STOP_STEP = 2` (15 fps *on twos*).
2. **Audio Orisinal (`references/audio.md`)**: Gain VO asli utuh, musik tema hangat 8 birama (`Lv - 8 LUFS` + ducking `-3 dB` + silence gate foley), foley miniatur `clay_foley.py` (`Lv - 14 LUFS`), limiter `-1.2 dBTP`.
3. **Eksekusi Headless Google Colab L4 Bebas Error**: Menggunakan `google-colab-cli` (`--auth=adc`) + pemantauan langsung lewat GitHub Releases API (bebas kedaluwarsa token 20 menit `colab download`) dan pemutus GPU ganda otomatis (`0.00 CU/jam`).
