# Timing per kata dari voice-over (faster-whisper). Hasil: voice/words.json = [{"w", "s", "e"}, ...] dalam detik.
import json
import os
import subprocess
import sys
import numpy as np
from faster_whisper import WhisperModel

src, out = sys.argv[1], sys.argv[2]
lang = sys.argv[3] if len(sys.argv) > 3 else "id"
prompt = sys.argv[4] if len(sys.argv) > 4 else None
model_size = os.environ.get("WHISPER_MODEL_SIZE", "medium").strip() or "medium"

raw = subprocess.run(["ffmpeg", "-v", "error", "-i", src, "-ac", "1", "-ar", "16000", "-f", "s16le", "-"], capture_output=True, check=True).stdout
audio = np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0


def transcribe(model):
    segs, _ = model.transcribe(audio, language=lang, word_timestamps=True, beam_size=5, vad_filter=False, initial_prompt=prompt)
    return [{"w": (w.word or "").strip(), "s": round(float(w.start), 3), "e": round(float(w.end), 3)} for s in segs for w in (s.words or []) if (w.word or "").strip()]


try:
    words = transcribe(WhisperModel(model_size, device="cuda", compute_type="float16"))
except Exception as e:
    print("CUDA Whisper fallback ke CPU int8:", str(e)[:120], flush=True)
    words = transcribe(WhisperModel("small", device="cpu", compute_type="int8"))

with open(out, "w", encoding="utf-8") as f_out:
    json.dump(words, f_out, ensure_ascii=False, indent=0)
print(len(words), "kata; selesai di", words[-1]["e"] if words else 0, "s ->", out, flush=True)
