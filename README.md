# ClayStudio V6.1.1 — Headless Google Colab L4 CLI & 12fps Stop-Motion Factory

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/gayuhtriha/claymation/blob/main/notebooks/Colab_Auto_Trigger_Claymation_V6_1.ipynb)

Studio produksi otomatis **6 Niche Stop-Motion Claymation Indonesia** (`1080x1920` Full HD, **`12 fps` kadens `3:2` sejati**, layar bersih `0` teks/stiker) yang berjalan **100% tanpa buka browser Colab** menggunakan **[`google-colab-cli`](https://github.com/googlecolab/google-colab-cli)** (`--auth=adc --gpu L4`) langsung dari **GitHub Actions** dan menerbitkan setiap `.mp4` secara *streaming* ke **[GitHub Releases](https://github.com/gayuhtriha/claymation/releases)**.

## Cara Kerja Eksekusi Tanpa Login / Tanpa Klik Colab

1. **Otomasi Headless GitHub Actions (`.github/workflows/claymation_auto_trigger.yml`)**:
   - Memakai `COLAB_ADC_JSON` (4 scope resmi `google-colab-cli`) dan `GEMINI_API_KEY` dari GitHub Repository Secrets.
   - `scripts/orchestrate_colab_ci.py` menyewa **NVIDIA L4 GPU** (`colab --auth=adc new --gpu L4`), menjalankan `scripts/headless_colab_worker.py` di latar belakang dengan polling 20 detik anti-timeout, mengunggah setiap `.mp4` ke **[GitHub Releases](https://github.com/gayuhtriha/claymation/releases)** begitu masing-masing episode tuntas, lalu **mematikan VM L4 detik itu juga (`colab --auth=adc stop`)** agar `0.00 CU/jam` saat diam.
2. **Pemicu Brief / Skrip Baru Otomatis**:
   - Cukup ubah & push `jobs/custom_brief.yaml` (atau taruh skrip penuh di `jobs/custom_scripts/<slug>.json`), atau klik **Actions → Trigger Produksi Claymation Colab V6.1 → Run workflow**.
3. **Referensi Tunggal YAML (`production_spec.yaml`)**:
   - Mengunci DNA plastisin makro 26-step Karras (`RealVisXL_V4.0` / `SDXL`), gerak I2V `12 fps` (`LTX-Video` / `SVD-XT`), Remotion `4.0.539` (`Film.tsx` `STOP_FPS = 12`), serta vokal wanita `Aoede` & `Leda` utuh + musik tema 8 birama & foley plastisin `-1.2 dBTP`.
