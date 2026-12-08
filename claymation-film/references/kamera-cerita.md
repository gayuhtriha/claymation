# Cerita, Kamera, dan Ritme Stop-Motion

## 1. Formula Naskah (Video 1-2 Menit; Ulangi per Babak untuk Video 3-10 Menit)

1. **Hook (0-5 detik):** Fakta unik/absurd atau pertanyaan visual langsung. Bisa diikuti kilat transisi singkat
   atau potong cepat ke shot pembuka makro.
2. **Latar:** Siapa tokohnya, di mana diorama berada, dan apa masalah/tujuan awal.
3. **Eskalasi (3-4 beat):** Setiap beat menunjukkan detail proses/kejadian yang makin dekat (wide -> medium ->
   extreme macro close-up).
4. **Momen Puncak / Konflik / Patah:** Kejadian inti, kegagalan tak terduga, atau transformasi utama.
5. **Ironi / Lelucon Fakta:** Kontras datar yang lahir dari fakta nyata (jika cerita edukasi/sejarah).
6. **Penjelasan Visual:** Satu ide mekanisme atau sebab-akibat yang diterjemahkan lewat objek miniatur konkret
   (contoh: pita uap tanah liat keluar dari sarang, sumbat gula/plastisin di sangkar kayu).
7. **Akibat / Hasil:** Dampak nyata dari proses tersebut.
8. **Penutup:** Callback ke gambar awal atau twist hangat.

Kecepatan VO ideal: **2.5-3.7 kata/detik**. Jangan menarasikan apa yang sudah jelas terlihat di gambar; biarkan
ekspresi boneka clay dan detail makro bekerja.

**Video panjang (3-10 menit):** Bagi menjadi 3-6 babak dengan formula mini masing-masing. Variasikan suasana
cahaya (`studio` siang cerah <-> `golden` senja hangat) dan sudut makro antar babak agar tidak monoton.

## 2. Ritme Stop-Motion & Tata Bahasa Kamera

- **Durasi shot:** Rata-rata 3-6 detik (90-180 frame pada 30 fps) agar sesuai dengan durasi klip AI I2V (4-5 detik)
  tanpa perlu loop canggung.
- **Stepped cadence (on twos):** Di timeline 30 fps, kuantisasi animasi dengan `STOP_STEP = 2` (15 fps) atau `3`
  (10 fps) pada klip dan gerak kamera still untuk menghadirkan nuansa jepretan kamera stop-motion nyata.
- **Gerakan kamera halus (mode `still` maupun tambahan di `video`):**
  - Setiap hold harus bergerak perlahan (push-in 3%-8% sepanjang shot) supaya frame tidak terasa mati.
  - Gunakan `cut` keras untuk pindah sudut drastis atau pindah skala (wide diorama -> extreme macro tangan).
  - Gunakan `XFADE` (8-12 frame) hanya untuk perpindahan waktu atau pergantian lokasi/babak.
- **Guncangan benturan (`KICKS`):** Untuk momen ketukan keras, jatuh, atau ledakan kecil, catat `[detik, kekuatan]`
  di `KICKS`. Guncangan bergantian arah tiap frame dan selesai dalam 7 frame.
- **Sinkronisasi kata (`words.json`):** Potongan kamera (cut) dan momen aksi utama jatuh **0-3 frame sebelum kata
  kunci** diucapkan VO.

## 3. Framing 9:16 vs 16:9

- **9:16 (Default - TikTok/Reels/Shorts):** Susun komposisi secara vertikal (tangan di atas menurunkan objek ke
  kotak di bawah, atau tokoh di 2/3 atas dengan properti di 1/3 bawah). Hindari dua subjek sejajar jauh kiri-kanan.
  Sisakan ruang aman di 15% paling bawah dan 10% paling atas agar tidak tertutup tombol aplikasi.
- **16:9 (YouTube Landscape):** Cocok untuk diorama lebar, jajaran rak/sarang, dan interaksi dua tokoh berhadapan.
- Jangan memakai ulang gambar 16:9 lalu di-crop paksa ke 9:16; selalu generate key frame sesuai rasio akhir.

## 4. Menulis Timeline di `story.ts`

Contoh entri shot:

```ts
export const SHOTS: ClayShot[] = [
  {
    id: 1,
    a: 0,
    b: 135,
    mode: "video",
    src: "clips/s01.mp4",
    light: "golden",
    trimStart: 0.1,
    playbackRate: 1.0,
    cam: { scale0: 1.02, scale1: 1.07, x0: 0, x1: 0, y0: 0, y1: -8 },
  },
  {
    id: 2,
    a: 135,
    b: 255,
    mode: "still",
    src: "stills/s02.jpg",
    light: "golden",
    cam: { scale0: 1.04, scale1: 1.14, x0: -12, x1: 12, y0: 6, y1: -6, rot0: -0.4, rot1: 0.3 },
    boil: 1.0,
  },
];
```

Untuk film panjang (> 2 menit), pisahkan `SHOTS` dan `KICKS` per bab (`bab1.ts`, `bab2.ts`, ...) dengan nomor frame
absolut yang menyambung, lalu gabungkan di `story.ts`.
