import hashlib
import json
import os
import shutil
import subprocess
import sys
import time


# Anything registered here is stripped from every log line. The Actions logs of
# this repo are public, so the user's file name, his own words (a thumbnail
# headline, a b-roll subject) and Drive ids must never appear in them. The real
# values stay in the status document written to his Drive, which only his token
# can read.
_PRIVATE = []


def private(*values):
    """Register strings that must never reach a log line."""
    for v in values:
        v = str(v or "").strip()
        if len(v) >= 3 and v not in _PRIVATE:
            _PRIVATE.append(v)


def ref(value):
    """A short, stable label for a job id. Public logs carry this, never the id."""
    return "job-" + hashlib.sha1(str(value or "").encode()).hexdigest()[:6]


def redact(text):
    out = str(text)
    for v in _PRIVATE:
        if v:
            out = out.replace(v, "<video>")
    return out


def log(msg):
    print(f"[jantem] {redact(msg)}", flush=True)


def run(cmd, capture=False, check=True, quiet=False, timeout=None):
    if not quiet:
        log("run: " + " ".join(str(c) for c in cmd[:14]) + (" ..." if len(cmd) > 14 else ""))
    p = subprocess.run(cmd, stdout=subprocess.PIPE if capture else None,
                       stderr=subprocess.PIPE if capture else None, text=True, timeout=timeout)
    if check and p.returncode != 0:
        err = (p.stderr or "")[-3000:]
        raise RuntimeError(f"command failed ({p.returncode}): {cmd[0]}\n{err}")
    return p


def log_report(report):
    """A log-safe summary of a job report: counts and timings only.

    No paths, no credits, nothing that names the video: the full report goes
    into the status document written to the user's Drive.
    """
    src = report.get("source") or {}
    out = report.get("output") or {}
    safe = {
        "mode": report.get("mode"),
        "source": {k: src.get(k) for k in ("duration", "width", "height", "size")},
        "window": report.get("window"),
        "output": {k: out.get(k) for k in ("duration", "size", "frame")},
        "cuts": report.get("cuts"),
        "captions": report.get("captions"),
        "motion_frames": report.get("motion_frames"),
        "broll": bool((report.get("broll") or {}).get("credit")),
        "sfx_placed": (report.get("sfx") or {}).get("placed"),
        "thumbnail": bool(report.get("thumbnail")),
        "asr_ok": report.get("asr_ok"),
        "elapsed": report.get("elapsed"),
    }
    log(json.dumps(safe, ensure_ascii=False))


def probe(path):
    p = run(["ffprobe", "-v", "error", "-print_format", "json",
             "-show_format", "-show_streams", path], capture=True)
    data = json.loads(p.stdout)
    v = next((s for s in data["streams"] if s.get("codec_type") == "video"
              and s.get("disposition", {}).get("attached_pic", 0) == 0), None)
    a = next((s for s in data["streams"] if s.get("codec_type") == "audio"), None)
    dur = float(data["format"].get("duration") or 0)
    fps = 0.0
    if v and v.get("r_frame_rate"):
        num, _, den = v["r_frame_rate"].partition("/")
        try:
            fps = float(num) / float(den or 1)
        except ZeroDivisionError:
            fps = 0.0
    return {
        "duration": dur,
        "width": int(v["width"]) if v else 0,
        "height": int(v["height"]) if v else 0,
        "fps": fps,
        "vcodec": v.get("codec_name") if v else None,
        "has_audio": a is not None,
        "acodec": a.get("codec_name") if a else None,
        "channels": int(a.get("channels") or 0) if a else 0,
        "sample_rate": int(a.get("sample_rate") or 0) if a else 0,
        "bit_rate": int(data["format"].get("bit_rate") or 0),
        "size": int(data["format"].get("size") or 0),
    }


def which(name):
    return shutil.which(name)


class Timer:
    def __init__(self, label):
        self.label = label

    def __enter__(self):
        self.t0 = time.time()
        return self

    def __exit__(self, *exc):
        log(f"{self.label}: {time.time() - self.t0:.1f}s")
        return False
