# Timing per kata dari voice-over (faster-whisper). Hasil: voice/words.json = [{"w", "s", "e"}, ...] dalam detik.
# Pakai: python scripts/stt.py voice/voice.wav voice/words.json [bahasa=id] ["prompt nama-nama sulit"]
# Catatan mesin ini (Windows):
# - audio dibaca sendiri lewat ffmpeg -> numpy 16 kHz (decode_audio bawaan faster-whisper gagal dengan PyAV baru:
#   "open() got an unexpected keyword argument 'metadata_errors'").
# - CUDA dicoba dulu; kalau cublas64_12.dll tidak ada, jatuh ke CPU int8 (model medium ~2-4 menit per 90 s audio).
# - Selalu periksa words.json dengan naskah: perbaiki ejaan dan waktu kata kunci dengan tangan.
import json, subprocess, sys
import numpy as np
from faster_whisper import WhisperModel

src, out = sys.argv[1], sys.argv[2]
lang = sys.argv[3] if len(sys.argv) > 3 else "id"
prompt = sys.argv[4] if len(sys.argv) > 4 else None
raw = subprocess.run(["ffmpeg", "-v", "error", "-i", src, "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], capture_output=True, check=True).stdout
audio = np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0

def transcribe(model):
    segs, _ = model.transcribe(audio, language=lang, word_timestamps=True, beam_size=5, vad_filter=False, initial_prompt=prompt)
    return [{"w": w.word.strip(), "s": round(w.start, 3), "e": round(w.end, 3)} for s in segs for w in s.words]

try:
    words = transcribe(WhisperModel("medium", device="cuda", compute_type="float16"))
except Exception as e:
    print("CUDA tidak bisa dipakai, pakai CPU:", str(e)[:120])
    words = transcribe(WhisperModel("medium", device="cpu", compute_type="int8"))
json.dump(words, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
print(len(words), "kata; selesai di", words[-1]["e"] if words else 0, "s ->", out)
