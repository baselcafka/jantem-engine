"""Small stills pulled out of the finished video.

A finished render can only be checked by looking at it, and the video itself
is far too big to pull down just to see whether the captions landed in the
right place. These stills are a few kilobytes each, so every job carries its
own proof: one early frame, one in the middle, one at the last cut, and the
opening second of a short.
"""
import os
import shutil

from .util import probe, run

WIDTH = 480


def _marks(duration, is_short):
    """(label, seconds) pairs, in order, inside the finished file."""
    if duration <= 0.4:
        return []
    early = min(0.6, duration * 0.15)
    mid = duration * 0.5
    last = max(duration - 0.6, duration * 0.85)
    last = min(last, duration - 0.15)
    marks = [("early", early), ("mid", mid), ("last", last)]
    if is_short and duration > 1.4:
        marks.append(("first second", 1.0))
    out, seen = [], set()
    for label, at in marks:
        at = round(max(0.0, at), 2)
        if at in seen:
            continue
        seen.add(at)
        out.append((label, at))
    return out


def _grab(video, at, dest):
    run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{at:.2f}", "-i", video,
         "-frames:v", "1", "-update", "1",
         "-vf", f"scale='min({WIDTH},iw)':-2", "-q:v", "6", dest], quiet=True)
    try:
        return dest if os.path.getsize(dest) > 0 else None
    except OSError:
        return None


def stills(video, workdir, stem, is_short=False):
    """Up to four small JPEGs from the finished file: [(label, seconds, path)].

    The finished file is named after his upload, and ffmpeg prints the name it
    was given, so the work happens on a neutral copy: the job log is public.
    """
    src = os.path.join(workdir, "proof-src.mp4")
    try:
        shutil.copyfile(video, src)
    except OSError:
        src = video
    duration = float(probe(src).get("duration") or 0.0)
    made = []
    for label, at in _marks(duration, is_short):
        dest = os.path.join(workdir, f"proof-{len(made)}.jpg")
        got = _grab(src, at, dest)
        if got:
            made.append((label, at, got))
    return made
