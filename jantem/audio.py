"""Audio extraction, denoise and loudness normalisation (ffmpeg only)."""
import os
import re
from .util import log, run, probe

# Denoise stage only. Loudness is applied afterwards as a measured, linear pass:
# dynamic (single-pass) loudnorm rides gain and pumps on phone speakers.
DENOISE = (
    "highpass=f={hp},"
    "lowpass=f={lp},"
    "arnndn=model={model}:mix={mix}"
)
DENOISE_FALLBACK = (
    "highpass=f={hp},"
    "lowpass=f={lp},"
    "afftdn=nr={nr}:nf=-35"
)
PRESETS = {
    "soft":   dict(hp=70, lp=16000, mix=0.55, nr=12, extra=""),
    "normal": dict(hp=80, lp=14000, mix=1.00, nr=18, extra=""),
    "strong": dict(hp=90, lp=12000, mix=1.00, nr=24, extra="afftdn=nr=10:nf=-45,"),
}


def has_filter(name):
    p = run(["ffmpeg", "-hide_banner", "-filters"], capture=True, check=False)
    out = (p.stdout or "") + (p.stderr or "")
    return re.search(r"\b" + re.escape(name) + r"\b", out) is not None


def _ff(args):
    return run(args)


def extract(wav_out, model_path, src, start=None, dur=None, strength="normal"):
    """48 kHz mono wav, denoised, then a measured linear loudness pass."""
    pre = PRESETS.get(strength, PRESETS["normal"])
    head = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-nostats"]
    trim = []
    if start is not None:
        trim += ["-ss", f"{start:.3f}"]
    trim += ["-i", src]
    if dur is not None:
        trim += ["-t", f"{dur:.3f}"]
    base = ["-vn", "-ac", "1", "-ar", "48000"]

    tmp = wav_out + ".denoise.wav"
    if model_path:
        chain = DENOISE.format(hp=pre["hp"], lp=pre["lp"], model=model_path, mix=pre["mix"])
    else:
        chain = DENOISE_FALLBACK.format(hp=pre["hp"], lp=pre["lp"], nr=pre["nr"])
    chain = pre["extra"] + chain
    _ff(head + trim + base + ["-af", chain, "-c:a", "pcm_s16le", tmp])

    # measure loudness on the denoised file, then apply it linearly
    meas = run(head + ["-i", tmp, "-af", "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json",
                       "-f", "null", "-"], capture=True, check=False)
    err = (meas.stderr or "") + (meas.stdout or "")
    blob = err[err.rfind("{"):err.rfind("}") + 1]
    # constant gain to the -14 LUFS target, then a peak limiter: no gain riding,
    # so no pumping, and the result is consistently loud on a phone speaker.
    gain = 0.0
    try:
        import json
        m = json.loads(blob)
        gain = -14.0 - float(m["input_i"])
        gain = max(-12.0, min(18.0, gain))
    except Exception:  # noqa: BLE001
        gain = 0.0
    chain = (f"volume={gain:.2f}dB,alimiter=limit=0.841:level=false,"
             "aresample=48000")
    _ff(head + ["-i", tmp, "-af", chain, "-c:a", "pcm_s16le", wav_out])
    try:
        import os
        os.remove(tmp)
    except OSError:
        pass
    return wav_out


def measure(wav):
    """Loudness/level report used for the status message."""
    p = run(["ffmpeg", "-hide_banner", "-nostats", "-i", wav,
             "-af", "volumedetect", "-f", "null", "-"], capture=True, check=False)
    err = p.stderr or ""
    mean = re.search(r"mean_volume:\s*(-?[\d.]+) dB", err)
    peak = re.search(r"max_volume:\s*(-?[\d.]+) dB", err)
    return {"mean_db": float(mean.group(1)) if mean else None,
            "peak_db": float(peak.group(1)) if peak else None}


def detect_silence(wav, noise_db=-30.0, min_dur=0.6):
    """Return [(start, end), ...] silence intervals in seconds."""
    p = run(["ffmpeg", "-hide_banner", "-nostats", "-i", wav,
             "-af", f"silencedetect=noise={noise_db}dB:d={min_dur}",
             "-f", "null", "-"], capture=True, check=False)
    err = p.stderr or ""
    out = []
    start = None
    for line in err.splitlines():
        m = re.search(r"silence_start:\s*(-?[\d.]+)", line)
        if m:
            start = max(0.0, float(m.group(1)))
            continue
        m = re.search(r"silence_end:\s*(-?[\d.]+)", line)
        if m and start is not None:
            out.append((start, float(m.group(1))))
            start = None
    if start is not None:
        out.append((start, 1e9))
    return out


def audio_stream_copy(src, out, dur):
    """Fallback when the source has no audio track: silent track of the same length."""
    run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=mono",
         "-t", f"{dur:.3f}", "-c:a", "aac", "-b:a", "128k", out])
    return out
