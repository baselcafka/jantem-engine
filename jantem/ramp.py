"""Speed ramp: start at normal speed, speed up through the middle, come back.

Approximated with a few constant-speed slices, which is honest and keeps the
audio pitch intact (atempo). Runs before transcription, so the captions are
timed to the ramped audio and stay in sync.
"""
import sys

from .util import log, probe, run

# speed for each slice, left to right; the middle is the fastest
PROFILE = (1.0, 1.18, 1.42, 1.18, 1.0)


def apply(src, dst, profile=PROFILE):
    info = probe(src)
    duration = float(info.get("duration") or 0.0)
    has_audio = bool(info.get("has_audio"))
    if duration < 1.0:
        return src
    n = len(profile)
    step = duration / n
    parts, vlabels, alabels = [], [], []
    for i, spd in enumerate(profile):
        start = i * step
        end = duration if i == n - 1 else (i + 1) * step
        parts.append(f"[0:v]trim=start={start:.3f}:end={end:.3f},setpts=(PTS-STARTPTS)/{spd:.4f}[v{i}]")
        if has_audio:
            parts.append(f"[0:a]atrim=start={start:.3f}:end={end:.3f},asetpts=PTS-STARTPTS,"
                         f"atempo={spd:.4f}[a{i}]")
        vlabels.append(f"[v{i}]")
        alabels.append(f"[a{i}]")
    if has_audio:
        # concat wants the streams interleaved: v0,a0,v1,a1,...
        order = "".join(v + a for v, a in zip(vlabels, alabels))
        parts.append(order + f"concat=n={n}:v=1:a=1[cv][ca]")
    else:
        parts.append("".join(vlabels) + f"concat=n={n}:v=1:a=0[cv]")
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", src,
           "-filter_complex", ";".join(parts), "-map", "[cv]"]
    if has_audio:
        cmd += ["-map", "[ca]"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-pix_fmt", "yuv420p"]
    if has_audio:
        cmd += ["-c:a", "aac", "-b:a", "160k"]
    cmd += ["-movflags", "+faststart", dst]
    log(f"speed ramp: {n} slices {profile} over {duration:.1f}s -> {dst}")
    run(cmd, timeout=3600)
    return dst


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--output", required=True)
    a = ap.parse_args(argv)
    apply(a.input, a.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
