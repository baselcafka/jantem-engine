"""Two-pass video stabilisation with ffmpeg's vidstab (free, on CPU).

Pass one measures the shake, pass two smooths it. Slow: roughly 70 seconds of
work per minute of video on a runner, so it is offered for short clips.
"""
import os
import sys

from .util import log, probe, run


def apply(src, dst, workdir="/tmp/jantem-stab", shakiness=6, smoothing=12, zoom=2):
    os.makedirs(workdir, exist_ok=True)
    trf = os.path.join(workdir, "transforms.trf")
    info = probe(src)
    log(f"stabilise: {info['width']}x{info['height']} {info['duration']:.1f}s")
    run(["ffmpeg", "-y", "-v", "error", "-i", src,
         "-vf", f"vidstabdetect=shakiness={shakiness}:accuracy=15:result={trf}",
         "-f", "null", "-"], timeout=7200)
    filt = (f"vidstabtransform=input={trf}:smoothing={smoothing}:zoom={zoom}:"
            f"interpol=bicubic,unsharp=5:5:0.6")
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", src, "-vf", filt,
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]
    if info.get("has_audio"):
        cmd += ["-c:a", "copy"]
    cmd += ["-movflags", "+faststart", dst]
    run(cmd, timeout=7200)
    log(f"stabilise: wrote {dst}")
    return dst


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--workdir", default="/tmp/jantem-stab")
    a = ap.parse_args(argv)
    apply(a.input, a.output, a.workdir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
