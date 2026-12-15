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


def transcribe(wav, model_size="base", language="ar", vad=None):
    model = load(model_size)
    use_vad = (os.environ.get("JANTEM_VAD", "1") != "0") if vad is None else bool(vad)
    segments, info = model.transcribe(
        wav, language=language, beam_size=5, word_timestamps=True,
        vad_filter=use_vad, vad_parameters={"min_silence_duration_ms": 400},
        condition_on_previous_text=False,
        no_speech_threshold=0.6, log_prob_threshold=-1.0,
        compression_ratio_threshold=2.4,
    )
    log(f"vad={use_vad} model={model_size}")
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
