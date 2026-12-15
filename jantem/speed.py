"""Speed change for the whole clip, with the audio pitch preserved."""
import sys

from .util import log, probe, run


def apply(src, dst, speed=1.25):
    speed = max(0.5, min(2.0, float(speed)))
    if abs(speed - 1.0) < 0.01:
        return src
    info = probe(src)
    has_audio = bool(info.get("has_audio"))
    filt = f"[0:v]setpts=PTS/{speed:.4f}[v]"
    maps = ["-map", "[v]"]
    if has_audio:
        filt += f";[0:a]atempo={speed:.4f}[a]"
        maps += ["-map", "[a]"]
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", src, "-filter_complex", filt] + maps + [
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]
    if has_audio:
        cmd += ["-c:a", "aac", "-b:a", "160k"]
    cmd += ["-movflags", "+faststart", dst]
    log(f"speed: {speed}x -> {dst}")
    run(cmd, timeout=3600)
    return dst


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--speed", type=float, default=1.25)
    a = ap.parse_args(argv)
    apply(a.input, a.output, a.speed)
    return 0


if __name__ == "__main__":
    sys.exit(main())
