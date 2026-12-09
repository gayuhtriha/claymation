# Claymation Film Studio (Pure Original Skill + 6 Niche, Karakter, & Cerita)

Repositori ini mengikuti **100% alur produksi murni `claymation-film`** (Full HD `1080x1920` `skala 1`, `STOP_STEP = 2` stop-motion *on twos*, tanpa teks/label di layar) tanpa tambahan model atau skrip non-referensi:

1. **Referensi Niche, Karakter, & Cerita**: `claymation-film/references/niche-karakter-cerita.md` dan `queue/` (`topic_inbox.json`, `continuity_ledger.json`).
2. **Alur Produksi Original (`claymation-film/SKILL.md`)**:
   - **Tahap 1**: `SCRIPT.md` (formula 8-beat `references/kamera-cerita.md`) + `voice/voice.wav` -> `python scripts/stt.py voice/voice.wav voice/words.json id`.
   - **Tahap 2**: `python claymation-film/scripts/init_project.py <proyek> <nama>` -> `npm install && npx tsc --noEmit`.
   - **Tahap 3**: `VISUAL_BIBLE.md` + `PROMPTS.md` (`references/gaya-claymation.md` dengan acuan `assets/ref-macro-diorama.jpg` & `assets/ref-character-hands.jpg`: Tahap A Storyboard Grid `2x2`, Tahap B Key Frame 1-Panel `public/stills/`, Tahap C Prompt I2V `public/clips/`).
   - **Tahap 4 & 5**: `story.ts` + `Film.tsx` -> cek lembar kontak `node scripts/stills.js out/r1/v_ <frames> 0.5`.
   - **Tahap 6**: Musik tema 8-birama & foley miniatur Python (`cd audio && python film_audio.py`).
   - **Tahap 7 & 8**: Preview, audit `python -I scripts/qa_clay.py`, dan render final Full HD `1080x1920` (`node scripts/render.js out/<Nama>_FHD.mp4 1`).
