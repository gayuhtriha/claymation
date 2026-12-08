# ClayStudio V6.1 — Pure 12fps Macro Stop-Motion Content Factory

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/gayuhtriha/claymation/blob/main/notebooks/Colab_Auto_Trigger_Claymation_V6_1.ipynb)

Mesin produksi otomatis **6 Niche Stop-Motion Claymation Indonesia** (`1080x1920` Full HD, **`12 fps` kadens 3:2 sejati**, layar bersih tanpa teks/stiker vektor) yang dikendalikan langsung oleh spesifikasi **[`production_spec.yaml`](production_spec.yaml)** dan tiket kerja **[`jobs/active_batch_job.yaml`](jobs/active_batch_job.yaml)**.

## Arsitektur Pemicu Otomatis (GitHub YAML → GitHub Actions → Google Colab L4 → Google Drive)

1. **Referensi Tunggal Produksi (`production_spec.yaml`)**: Mengunci DNA visual claymation plastisin makro 26–28 step (`RealVisXL_V4.0` / `SDXL` + *Negative Prompt* ketat), gerak boneka **Image-to-Video (I2V) 12 fps** di GPU L4 (`Lightricks/LTX-Video` / `SVD-XT`), komposisi React Remotion `4.0.539` (`Film.tsx` `poseIndexAt(local, 12)`), serta musik 8 birama & foley `clay_squish` dengan gain VO asli utuh.
2. **Pemicu Otomatis GitHub Actions (`.github/workflows/claymation_auto_trigger.yml`)**:
   - Berjalan terjadwal otomatis setiap pukul **`07:05 WIB`** (`cron: '5 0 * * *'`) maupun manual lewat tombol **Actions → Trigger Produksi Claymation Colab V6.1 → Run workflow**.
   - Mengaudit kompilasi TypeScript React `Film.tsx` + Python, membersihkan topik yang sudah pernah diproduksi terhadap `queue/continuity_ledger.json`, lalu menerbitkan tiket kerja baru ke `jobs/active_batch_job.yaml`.
3. **Eksekutor Google Colab L4 (`notebooks/Colab_Auto_Trigger_Claymation_V6_1.ipynb`)**:
   - Klik badge **Open in Colab** di atas → pastikan runtime **L4 GPU** → klik **`Runtime -> Run all`**.
   - Mendukung mode **`run_once_save_cu`** (langsung cetak batch aktif ke Google Drive `/ClayStudio_V52/Final_Drive_Output/` lalu otomatis melepas GPU L4 agar hemat Compute Unit) maupun **`watch_github_24h`** (standby di latar belakang Colab Ultra dan otomatis memproses setiap kali GitHub Actions menerbitkan tiket `jobs/active_batch_job.yaml` baru).
