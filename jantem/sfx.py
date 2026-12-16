"""Sound effects on the cuts, fetched without a key.

Openverse (api.openverse.org) indexes FreeSound previews under CC licences and
answers anonymously, the same service the b-roll images come from. One short
effect is downloaded, decoded to wav, and placed once per cut.

Why a file and not a filter: the render mixes one prepared wav per feature, so
the ffmpeg input list only grows by one entry and the index arithmetic in
render_short stays easy to follow.
"""
import json
import os
import urllib.parse
import urllib.request
import wave

import numpy as np

from .util import log, run

API = "https://api.openverse.org/v1/audio/"
UA = "montage-video-app/1.0 (personal project)"
# a whoosh is what a cut wants; the others are only fallbacks for a dry index
TERMS = ("whoosh", "swoosh", "transition")
SR = 48000
CLIP_SECONDS = 0.75


def search(term, limit=8):
    q = urllib.parse.urlencode({"q": term, "license_type": "commercial",
                                "page_size": limit})
    req = urllib.request.Request(API + "?" + q, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=10) as r:
        data = json.loads(r.read().decode("utf-8"))
    out = []
    for item in data.get("results", []):
        url = item.get("url")
        dur = item.get("duration") or 0
        # Openverse reports milliseconds; a 20-minute field recording is not a
        # cut sound, and a 40 ms blip is inaudible
        if not url or not (250 <= int(dur) <= 2500):
            continue
        out.append({"url": url, "creator": item.get("creator") or "",
                    "license": item.get("license") or "",
                    "page": item.get("foreign_landing_url") or "",
                    "ms": int(dur)})
    return out


def fetch(workdir, deadline=None):
    """Download one usable effect and decode it to a stereo 48k wav.

    Returns (wav path, credit) or None. Never raises: a missing effect must not
    fail a render.
    """
    import time as _time
    os.makedirs(workdir, exist_ok=True)
    for term in TERMS:
        if deadline is not None and _time.time() > deadline:
            log("sfx: out of time, giving up")
            return None
        try:
            hits = search(term)
        except Exception as exc:  # noqa: BLE001
            log(f"sfx: search failed for {term!r}: {exc}")
            continue
        for i, hit in enumerate(hits[:3]):
            src = os.path.join(workdir, f"sfx_{i}.mp3")
            wav = os.path.join(workdir, "sfx.wav")
            try:
                req = urllib.request.Request(hit["url"], headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=15) as r, open(src, "wb") as f:
                    f.write(r.read(4 << 20))
                if os.path.getsize(src) < 4000:
                    continue
                run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", src,
                     "-t", f"{CLIP_SECONDS + 0.25:.2f}", "-ac", "2", "-ar", str(SR),
                     wav], timeout=120)
                if not os.path.exists(wav) or os.path.getsize(wav) < 4000:
                    continue
                credit = (f"SFX: {hit['creator'] or 'unknown'} / {hit['license']}"
                          f" / {hit['page']}")
                # the credit belongs in the report, not in a public log
                log(f"sfx: effect downloaded for {term!r}")
                return wav, credit
            except Exception as exc:  # noqa: BLE001
                log(f"sfx: download or decode failed: {exc}")
    return None


def _read_wav(path):
    with wave.open(path, "rb") as w:
        n = w.getnframes()
        ch = w.getnchannels()
        sw = w.getsampwidth()
        sr = w.getframerate()
        raw = w.readframes(n)
    if sw != 2:
        raise ValueError(f"unexpected sample width {sw}")
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if ch > 1:
        data = data.reshape(-1, ch)
    else:
        data = np.stack([data, data], axis=1)
    if sr != SR:
        # the render works at 48k; a mismatched wav would play at the wrong speed
        idx = (np.arange(int(len(data) * SR / sr)) * sr / SR).astype(np.int64)
        idx = np.clip(idx, 0, len(data) - 1)
        data = data[idx]
    return data


def track(path, clip_wav, times, seconds, level=0.42):
    """Write one wav of `seconds` with the effect placed at each time in `times`."""
    clip = _read_wav(clip_wav)
    # trim to the useful part with a short fade so the tail never clicks
    keep = min(len(clip), int(CLIP_SECONDS * SR))
    clip = clip[:keep].copy()
    fade = int(0.03 * SR)
    if len(clip) > 2 * fade:
        clip[:fade] *= np.linspace(0.0, 1.0, fade)[:, None]
        clip[-fade:] *= np.linspace(1.0, 0.0, fade)[:, None]
    n = max(1, int(seconds * SR))
    out = np.zeros((n, 2), dtype=np.float32)
    placed = 0
    for t in times:
        s = int(max(0.0, t) * SR)
        if s >= n:
            continue
        e = min(n, s + len(clip))
        out[s:e] += clip[: e - s]
        placed += 1
    peak = float(np.max(np.abs(out))) or 1.0
    if peak > 0.98:
        out *= 0.98 / peak
    out *= level
    pcm = (np.clip(out, -1, 1) * 32767).astype(np.int16)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    log(f"sfx: {placed} effects over {seconds:.1f}s")
    return placed
