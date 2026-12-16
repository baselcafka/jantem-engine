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


# The app is built for Arabic. Whisper is asked what it hears, and only when it
# is sure it hears something else do the captions follow that language: a clip
# with English in it should come out in English, not in confident gibberish
# written in Arabic letters. Persian and Urdu come out of whisper for Arabic
# dialect speech often enough that they are treated as Arabic.
ARABIC = "ar"
ARABIC_FAMILY = ("ar", "fa", "ur", "ps")
MIN_CONFIDENCE = 0.60


def transcribe(wav, model_size="base", language=None, vad=None):
    """Transcribe in the spoken language, with Arabic as the safe default.

    language=None (the default) lets whisper detect it. Arabic, or a language
    whisper confuses with Arabic, is transcribed as Arabic, which is exactly
    what this app did before. A confident other language is kept, and reported
    so the result can say which language the captions are in. An unsure
    detection falls back to Arabic.
    """
    model = load(model_size)
    use_vad = (os.environ.get("JANTEM_VAD", "0") != "0") if vad is None else bool(vad)

    def run(lang):
        segments, info = model.transcribe(
            wav, language=lang, beam_size=5, word_timestamps=True,
            vad_filter=use_vad, vad_parameters={"min_silence_duration_ms": 400},
            condition_on_previous_text=False,
            no_speech_threshold=0.6, log_prob_threshold=-1.0,
            compression_ratio_threshold=2.4,
        )
        words = []
        everything = []
        dropped = 0
        for seg in segments:
            # music, noise and silence make whisper invent sentences: a segment
            # it is not sure about is thrown away rather than captioned
            unsure = (float(getattr(seg, "no_speech_prob", 0.0) or 0.0) > 0.6 or
                      float(getattr(seg, "avg_logprob", 0.0) or 0.0) < -1.1)
            if unsure:
                dropped += 1
            for w in (seg.words or []):
                text = (w.word or "").strip()
                if not text:
                    continue
                everything.append({"w": text, "s": float(w.start), "e": float(w.end)})
                if unsure:
                    continue
                words.append({"w": text, "s": float(w.start), "e": float(w.end)})
        if dropped:
            # The filter is meant to throw away invented sentences over music or
            # noise. When it throws away most of a real transcript it has made a
            # mistake: a video with no captions at all is worse than a few shaky
            # ones, and it fails silently. Keep the full transcript in that case.
            if len(words) < max(1, int(0.25 * len(everything))):
                log(f"transcript: kept the full transcript, the filter was dropping too much")
                words = everything
            else:
                log(f"transcript: dropped {dropped} unsure segments (music or noise)")
        return words, info, dropped

    words, info, dropped = run(language)
    picked = info.language or ARABIC
    prob = float(info.language_probability or 0.0)
    forced = False
    if language is None:
        if picked in ARABIC_FAMILY and picked != ARABIC:
            words, info, dropped = run(ARABIC)
            picked, prob, forced = ARABIC, float(info.language_probability or 0.0), True
            log(f"language: heard {info.language or '?'}, transcribing as Arabic")
        elif picked not in ARABIC_FAMILY and prob < MIN_CONFIDENCE:
            unsure = picked
            words, info, dropped = run(ARABIC)
            picked, prob, forced = ARABIC, float(info.language_probability or 0.0), True
            log(f"language: unsure between {unsure} ({prob:.2f}), falling back to Arabic")
    log(f"transcribed {len(words)} words, language={picked} p={prob:.2f}"
        f"{' (forced)' if forced else ''}")
    return words, {"dropped": dropped,
                   "language": picked,
                   "language_probability": prob,
                   "forced": forced,
                   "duration": float(info.duration)}
