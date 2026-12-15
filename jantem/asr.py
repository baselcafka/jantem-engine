"""Local speech recognition with faster-whisper (free, no key, no quota)."""
import os
from .util import log

_MODEL = None


def load(model_size="base"):
    global _MODEL
    if _MODEL is None:
        from faster_whisper import WhisperModel
        threads = os.cpu_count() or 4
        log(f"loading whisper {model_size} ({threads} threads)")
        _MODEL = WhisperModel(model_size, device="cpu", compute_type="int8",
                              cpu_threads=threads, num_workers=1)
    return _MODEL


def transcribe(wav, model_size="base", language="ar"):
    model = load(model_size)
    segments, info = model.transcribe(
        wav, language=language, beam_size=5, word_timestamps=True,
        vad_filter=True, vad_parameters={"min_silence_duration_ms": 400},
        condition_on_previous_text=False,
    )
    words = []
    for seg in segments:
        for w in (seg.words or []):
            text = (w.word or "").strip()
            if not text:
                continue
            words.append({"w": text, "s": float(w.start), "e": float(w.end)})
    log(f"transcribed {len(words)} words, language={info.language} p={info.language_probability:.2f}")
    return words, {"language": info.language,
                   "language_probability": float(info.language_probability),
                   "duration": float(info.duration)}
