"""Audio extraction, denoise and loudness normalisation (ffmpeg only)."""
import os
import re
from .util import log, run, probe

# Basel's approved chain, measured on real speech (plan, Dec 15 2026):
# highpass 80 -> lowpass 14000 -> rnnoise (arnndn) -> speechnorm -> loudnorm
# loudnorm outputs 192 kHz unless we resample back, so aresample=48000 is last.
DENOISE_CHAIN = (
    "highpass=f=80,"
    "lowpass=f=14000,"
    "arnndn=model={model}:mix=1,"
    "speechnorm=e=6.25:r=0.0001:l=1,"
    "loudnorm=I=-14:TP=-1.5:LRA=11,"
    "aresample=48000"
)
FALLBACK_CHAIN = (
    "highpass=f=80,"
    "lowpass=f=14000,"
    "afftdn=nr=18:nf=-35,"
    "speechnorm=e=6.25:r=0.0001:l=1,"
    "loudnorm=I=-14:TP=-1.5:LRA=11,"
    "aresample=48000"
)


def has_filter(name):
    p = run(["ffmpeg", "-hide_banner", "-filters"], capture=True, check=False)
    out = (p.stdout or "") + (p.stderr or "")
    return re.search(r"\b" + re.escape(name) + r"\b", out) is not None


def extract(wav_out, model_path, src, start=None, dur=None):
    """48 kHz mono wav, denoised and normalised."""
    chain = DENOISE_CHAIN.format(model=model_path) if model_path else FALLBACK_CHAIN
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-nostats"]
    if start is not None:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", src]
    if dur is not None:
        cmd += ["-t", f"{dur:.3f}"]
    cmd += ["-vn", "-ac", "1", "-ar", "48000", "-af", chain, "-c:a", "pcm_s16le", wav_out]
    run(cmd)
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
