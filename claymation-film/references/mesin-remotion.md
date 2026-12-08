# Peta Mesin Remotion (`templates/film/`)

Berbeda dari mesin Three.js prosedural murni, mesin `claymation-film` bertugas merakit klip video I2V dan/atau
gambar key frame makro claymation menjadi film 2K yang presisi terhadap VO, dengan efek stop-motion, grading warna
studio hangat, vignette lensa makro, crossfade, dan guncangan benturan.

## 1. Daftar File

| File | Sifat | Isi |
| --- | --- | --- |
| `format.ts` | umum | `FORMAT` (`"9:16"` default / `"16:9"`), `W`, `H`, `FPS = 30`, `STOP_STEP` (default `2` = 15 fps on twos). |
| `story.ts` | khusus film | `TOTAL`, `SHOTS` (daftar shot mode `"video"` / `"still"` + path file di `public/`), `XFADE`, `FLASH_AT`, `KICKS`, dan helper `layersAt`, `kickAt`, `steppedFrame`. |
| `Film.tsx` | umum | Komposisi Remotion utama (`FilmShort`): merender lapisan shot, `OffthreadVideo` atau `Img`, makro push-in & clay-boil micro-jitter, preset color grade (`studio` / `golden`), vignette lensa makro, grain tipis opsional, crossfade, dan kilat putih `FLASH_AT`. |
| `src/Root.tsx` | proyek | Mendaftarkan komposisi `Film` dengan `FILM_W`, `FILM_H`, `FPS`, dan `FILM_FRAMES`. |

## 2. Alur Satu Frame (Deterministik)

Setiap frame `f` dihitung sebagai fungsi murni dari `useCurrentFrame()`:

1. `layersAt(f)` mengembalikan 1 shot aktif (atau 2 shot saat transisi `XFADE` aktif beserta nilai `alpha`).
2. `steppedFrame(localFrame, shot.step ?? STOP_STEP)` menguantisasi waktu gerak menjadi pola *on twos* (15 fps) atau
   *on threes* (10 fps), sehingga bahkan klip AI 24/30 fps maupun gambar `still` langsung memiliki rasa stop-motion
   yang seragam.
3. Jika `mode === "video"`: `OffthreadVideo` memutar file di `public/<src>` mulai dari `trimStart` dengan
   `playbackRate` terkalibrasi (volume di-mute karena seluruh audio berasal dari `audio/out/mix.wav`).
4. Jika `mode === "still"`: `Img` menampilkan `public/<src>` dengan makro Ken Burns (`scale0 -> scale1`,
   `x0 -> x1`, `y0 -> y1`, `rot0 -> rot1`) ditambah micro-jitter stop-motion deterministik (`boil`) berbasis seed
   frame terkuantisasi agar terasa seperti foto set miniatur berurutan.
5. `kickAt(f)` menambahkan guncangan kamera 7-frame bolak-balik pada momen benturan.
6. Lapisan color grade (`studio` / `golden`) dan vignette makro diterapkan seragam ke seluruh shot agar perbedaan
   tone antar klip AI menyatu seperti direkam satu kamera studio.

## 3. Penamaan File Aset di `public/`

Gunakan penamaan konsisten dan berurutan agar mudah diperiksa dan di-debug:

- `public/clips/s01.mp4`, `public/clips/s02.mp4`, ... untuk klip Image-to-Video.
- `public/stills/s01.jpg`, `public/stills/s02.jpg`, ... untuk gambar key frame (mode `still` atau fallback cepat
  sebelum klip I2V selesai di-render).

**Tips hemat waktu:** Saat menyusun timing awal dengan VO, isi dulu semua shot sebagai `mode: "still"` memakai
gambar key frame. Setelah ritme naskah + VO terasa pas, ganti shot-shot utama ke `mode: "video"` satu per satu
tanpa mengubah `a`/`b` di `story.ts`.

## 4. Mematikan/Menguji Grading lewat `FILM_PROPS`

`stills.js` mendukung override via `FILM_PROPS` untuk uji A/B:

```bash
FILM_PROPS='{"look":{"grade":false,"grain":false}}' node scripts/stills.js out/uji/raw_ 40,200 0.5
```
