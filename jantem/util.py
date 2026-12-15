import json
import os
import shutil
import subprocess
import sys
import time


def log(msg):
    print(f"[jantem] {msg}", flush=True)


def run(cmd, capture=False, check=True, quiet=False, timeout=None):
    if not quiet:
        log("run: " + " ".join(str(c) for c in cmd[:14]) + (" ..." if len(cmd) > 14 else ""))
    p = subprocess.run(cmd, stdout=subprocess.PIPE if capture else None,
                       stderr=subprocess.PIPE if capture else None, text=True, timeout=timeout)
    if check and p.returncode != 0:
        err = (p.stderr or "")[-3000:]
        raise RuntimeError(f"command failed ({p.returncode}): {cmd[0]}\n{err}")
    return p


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
