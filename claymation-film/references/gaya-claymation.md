# Gaya Claymation Makro & Panduan Prompting

Acuan visual utama skill ini tersimpan di `assets/ref-macro-diorama.jpg` dan `assets/ref-character-hands.jpg`.
Target estetika adalah **photorealistic macro claymation (miniature studio stop-motion)**, bukan 3D plastik mulus
dan bukan kartun cel-shaded.

## 1. DNA Visual Wajib

Setiap gambar dan klip harus mempertahankan 5 elemen berikut agar seluruh film terasa berasal dari satu meja diorama:

- **Tekstur plastisin taktil:** Permukaan kulit, wajah, dan bentuk lunak terbuat dari modeling clay / plastisin matte
  hingga satin lembut dengan bekas sidik jari tipis (fingerprint swirls), lekukan jempol, serta sedikit ketidaksempurnaan
  pahatan tangan. Tidak boleh mulus mengilap seperti render CGI plastik.
- **Material mixed-media miniatur nyata:** Padukan tanah liat dengan material diorama asli: kayu bertekstur serat kasar,
  kawat kasa halus (wire mesh), kain flanel/felt berjahit nyata, topi anyaman jerami, kaca/cairan bening mengilap
  (seperti madu/air), dan serbuk tanah/bunga miniatur.
- **Efek fisik bergaya pahatan (sculpted FX):** Uap, asap, hembusan angin, percikan air, atau aliran energi diwujudkan
  sebagai pita, sulur melengkung, atau gelembung silikon/clay semi-transparan yang mengambang di udara, bukan efek
  partikel digital realistis.
- **Pencahayaan studio miniatur & golden hour:** Cahaya kunci hangat dari belakang-samping (3/4 backlight / rim light)
  yang memunculkan kilau lembut di tepi tanah liat (subsurface scattering tipis pada telinga, jari, dan madu),
  dipadu fill light lembut agar bayangan tidak hitam pekat.
- **Lensa makro & bokeh dangkal:** Rasa difoto dengan lensa makro 85mm-100mm f/2.8 pada set miniatur ukuran meja.
  Fokus tajam tepat di mata tokoh atau interaksi jari-benda, sementara latar depan dan latar belakang meleleh menjadi
  creamy bokeh berwarna hangat.

## 2. Format VISUAL_BIBLE.md

Sebelum membuat prompt shot apa pun, tulis `VISUAL_BIBLE.md` berisi blok teks siap salin-tempel (dalam Bahasa Inggris
agar optimal untuk generator gambar/video AI):

```markdown
## Style Lock (Tempel di Setiap Prompt)
Photorealistic handcrafted stop-motion claymation diorama, macro miniature photography, tactile modeling clay with
subtle fingerprint impressions and thumb-sculpted imperfections, mixed-media miniature props (weathered wood grain,
woven fabric, fine metal wire), warm golden-hour rim lighting with soft studio fill, shallow depth of field with
creamy macro bokeh, 85mm macro lens look, rich earthy warm color palette, filmic natural grain, no text, no watermark.

## Character Lock: <Nama Karakter>
Hand-sculpted clay puppet of <usia/peran>, expressive rounded clay face with subtle fingerprint texture and warm
peach matte skin, <detail mata/alis gulungan clay>, <rambut/jenggot berukir halus>, wearing <detail pakaian
mixed-media: kemeja flanel kotak-kotak, topi jerami anyaman, dll>, chunky clay hands with sculpted fingernails.

## Set Lock: <Nama Lokasi Diorama>
Tabletop miniature diorama of <lokasi>, handcrafted aged wood structures, miniature props, soft blurred background
of <bunga/bukit/dinding miniatur> in warm sunlight.
```

## 3. Alur Prompting 2 Tahap (Cegah Drift Karakter)

### Tahap A: Storyboard Grid 4-Panel (2x2)
Gunakan untuk mengunci konsistensi wajah, pakaian, pencahayaan, dan alur visual satu adegan sebelum membuat key frame
individual.

Template prompt:

```text
2x2 four-panel storyboard grid, seamless thin white dividers, [ASPECT RATIO 9:16 / 16:9].
[STYLE LOCK]. [CHARACTER LOCK]. [SET LOCK].
Top-left panel: [Shot 1 - wide/establishing + aksi spesifik].
Top-right panel: [Shot 2 - close-up objek/detail makro + tekstur material].
Bottom-left panel: [Shot 3 - extreme close-up tangan/aksi + sculpted FX jika ada].
Bottom-right panel: [Shot 4 - hasil aksi / reaksi wajah].
Consistent character face, clothing, lighting, and miniature scale across all four panels.
```

### Tahap B: Key Frame 1-Panel per Shot (`public/stills/sNN.jpg`)
Setelah grid 2x2 cocok, generate 1 panel bersih per shot (tanpa garis pemisah) menggunakan gambar grid/karakter
sebagai image reference bila generator mendukungnya.

Template prompt:

```text
Single cinematic frame, [9:16 vertical / 16:9 horizontal], no split screen, no borders, no text.
[STYLE LOCK]. [CHARACTER LOCK]. [SET LOCK].
Camera: [Extreme macro close-up / Medium close-up / Top-down miniature shot], focused sharply on [titik fokus].
Action & Composition: [Deskripsi konkret pose tangan, ekspresi wajah/alis, posisi properti di sepertiga frame].
Sculpted FX (optional): [Translucent sculpted clay curls / resin droplets representing steam/wind].
```

### Tahap C: Prompt Image-to-Video / I2V (`public/clips/sNN.mp4`)
Gunakan gambar dari Tahap B sebagai frame pertama di generator I2V (Veo, Kling, Runway, Wan, dll). Jaga gerakan tetap
fokus pada **1 aksi utama per klip 4-5 detik** agar tidak terjadi morphing/meleleh.

Template prompt I2V:

```text
Authentic handcrafted stop-motion claymation motion at 12fps tactile cadence, slight handmade micro-jitter in clay
surfaces. [Aksi tunggal yang lambat dan jelas: misal "The clay farmer's thumbs gently press the white clay stopper
into the wooden hive cage while his eyes glance down carefully"]. Subtle slow macro camera push-in. Maintain exact
wood texture, plaid fabric, clay fingerprint details, and warm golden-hour bokeh. No morphing, no melting fingers,
no fast camera whips, no text.
```

## 4. Negative Prompt Standar

Sertakan (atau sesuaikan sintaks generator) untuk menjaga tampilan tetap autentik:

`smooth glossy plastic CGI, 3D video game render, cel-shaded, black ink outlines, anime, 2D cartoon, extra fingers,
melting clay, distorted hands, modern digital particles, subtitles, text overlay, watermark, split screen, harsh neon`

## 5. Daftar Cek Setiap Still (`v_sheet.jpg`)

Periksa setiap lembar kontak sebelum lanjut ke audio/render final:

1. **Konsistensi tokoh:** Bentuk wajah, hidung, jenggot/rambut, dan motif pakaian sama di seluruh shot.
2. **Skala & tekstur:** Terlihat seperti miniatur meja nyata (sidik jari clay + serat kayu/kain terbaca), bukan CGI licin.
3. **Pencahayaan seragam:** Arah cahaya hangat dan tone warna tidak melompat drastis antar shot dalam satu adegan.
4. **Fokus makro jelas:** Mata tokoh atau objek utama tajam, tidak ikut buram oleh DOF.
5. **Bebas artefak AI:** Jumlah jari wajar, tidak ada huruf/teks aneh pada properti, tidak ada garis pemisah grid
   yang tersisa di pinggir frame.
6. **Framing format:** Untuk 9:16, subjek utama berada aman di zona tengah (tidak terpotong kiri-kanan dan tidak
   tertutup area UI Shorts/TikTok di 15% bawah).
