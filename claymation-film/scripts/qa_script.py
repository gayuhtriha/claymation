import json, re, sys

STIFF_WORDS = {
    "oleh karena itu": "makanya / gara-gara itu",
    "merupakan": "itu / adalah",
    "dapat menyebabkan": "bisa bikin",
    "tidak hanya itu": "bukan cuma itu / parahnya lagi",
    "hal tersebut": "hal kayak gini / kondisi tadi",
    "kesimpulannya": "intinya / ujung-ujungnya",
    "selanjutnya": "habis itu / terus",
    "namun demikian": "tapi masalahnya",
    "sebagaimana": "kayak",
    "dalam rangka": "buat / demi",
}

PIVOT_MARKERS = [
    "padahal", "ternyata", "tapi", "justru", "tiba-tiba", "masalahnya",
    "anehnya", "eits", "tunggu", "kebalikannya", "daripada", "celahnya",
    "parahnya", "jebakannya", "eh,", "eh ", "sempat", "malah", "siapa sangka",
]

BAD_FILLER_CLIFFHANGERS = ["lanjut part 2", "tunggu part 2", "bersambung ke part", "jawabannya di part 2"]
ENGAGEMENT_ENDINGS = ["?", "menurut kamu", "menurutmu", "tim ", "tulis di", "komen", "kirim ke", "kalau kamu"]

raw = open(sys.argv[1], encoding="utf-8").read()
spoken_lines, speakers = [], set()
for line in raw.splitlines():
    s = line.strip()
    if not s or s.startswith("#"):
        continue
    m_spk = re.match(r"^[-*]?\s*\*\*([^*:]+)\*\*\s*:\s*(.+)$", s) or re.match(r"^([A-Za-z0-9_ ]{2,25}):\s*(.+)$", s)
    if m_spk:
        spk_name = m_spk.group(1).strip()
        txt_part = m_spk.group(2).strip().strip('"“”')
        if spk_name.lower() not in ("gaya visual", "callout fisik", "durasi", "suara", "pola emosi", "hook", "ending", "pemeran utama (wajah terkunci)"):
            speakers.add(spk_name)
            spoken_lines.append(txt_part)
    elif not s.startswith(("- **", "* **")):
        spoken_lines.append(s.strip('"“”'))

full_text = " ".join(spoken_lines)
lower_text = full_text.lower()
words = [w for w in re.split(r"\s+", full_text) if w]
sentences = [seg.strip() for seg in re.split(r"[.!?]+", full_text) if seg.strip()]

stiff_hits = [{"kata_kaku": b, "saran_natural": sg} for b, sg in STIFF_WORDS.items() if b in lower_text]
bad_cliff = [b for b in BAD_FILLER_CLIFFHANGERS if b in lower_text]
avg_wps = round(len(words) / max(1, len(sentences)), 1)
pivot_hits = [p.strip() for p in PIVOT_MARKERS if p in lower_text]

nw = len(words)
z1 = " ".join(words[:max(1, nw // 3)]).lower()
z2 = " ".join(words[max(1, nw // 3):max(2, (2 * nw) // 3)]).lower()
z3 = " ".join(words[max(2, (2 * nw) // 3):]).lower()
zones = [any(p in z for p in PIVOT_MARKERS) for z in (z1, z2, z3)]
active_zones = sum(1 for z in zones if z)
tail_text = " ".join(sentences[-2:]).lower() if len(sentences) >= 2 else lower_text
has_spark = any(m in tail_text for m in ENGAGEMENT_ENDINGS) or full_text.strip().endswith("?")

score, warnings = 100, []
if stiff_hits: score -= min(25, len(stiff_hits)*10); warnings.append(f"Diksi kaku: {stiff_hits}")
if bad_cliff: score -= 25; warnings.append(f"Dilarang gantung murahan: {bad_cliff}")
if avg_wps > 13.5: score -= 15; warnings.append(f"Kalimat kepanjangan: {avg_wps}")
if active_zones < 3: score -= (3 - active_zones)*12; warnings.append(f"Ayunan emosi belum merata di 3 babak ({active_zones}/3)")
if len(speakers) < 2: score -= 15; warnings.append("Wajib 2 pembicara (Cameo tengah video)")
if not has_spark: score -= 15; warnings.append("Belum ada pemicu komentar / twist mandiri di akhir")

print(json.dumps({
    "skor_psikologi_naskah": max(0, score),
    "total_kata": nw,
    "rata_kata_per_kalimat": avg_wps,
    "jumlah_pembicara": len(speakers),
    "pembicara_terdeteksi": sorted(speakers),
    "zona_naik_turun_3babak": {"awal": zones[0], "tengah": zones[1], "akhir": zones[2]},
    "kata_pembalik_emosi": pivot_hits,
    "topik_mandiri_utuh": len(bad_cliff) == 0,
    "ending_diskusi_aktif": has_spark,
    "catatan_perbaikan": warnings,
}, ensure_ascii=False, indent=2))
