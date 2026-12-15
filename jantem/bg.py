"""Background replacement with MediaPipe selfie segmentation (free, on CPU).

The person is kept, everything else is swapped for a softened copy of the same
frame (bokeh) or a flat colour. Runs frame-by-frame through ffmpeg pipes, so the
audio and timing of the source are preserved.
"""
import argparse
import os
import subprocess
import sys
import urllib.request

from .util import log, probe

MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/image_segmenter/"
             "selfie_segmenter/float16/latest/selfie_segmenter.tflite")
MODEL_NAME = "selfie_segmenter.tflite"
COLOURS = {"dark": (11, 9, 8), "ink": (8, 12, 20), "sand": (34, 26, 18)}


def model_path(workdir):
    os.makedirs(workdir, exist_ok=True)
    path = os.path.join(workdir, MODEL_NAME)
    if not os.path.exists(path) or os.path.getsize(path) < 100000:
        log(f"downloading {MODEL_NAME}")
        urllib.request.urlretrieve(MODEL_URL, path)
    return path


def _segmenter(path):
    import mediapipe as mp
    from mediapipe.tasks import python as mp_python
    from mediapipe.tasks.python import vision
    base = mp_python.BaseOptions(model_asset_path=path)
    opts = vision.ImageSegmenterOptions(
        base_options=base, running_mode=vision.RunningMode.IMAGE,
        output_category_mask=False, output_confidence_masks=True)
    return mp, vision.ImageSegmenter.create_from_options(opts)


def replace(src, dst, mode="blur", workdir="/tmp/jantem-bg", strength=1.0):
    """Write a copy of src with the background swapped. Returns dst."""
    import cv2
    import numpy as np

    info = probe(src)
    w, h = int(info["width"]), int(info["height"])
    fps = info.get("fps") or 30.0
    # work on a smaller canvas for speed, then scale back up
    sw = w if w <= 1080 else 1080
    sh = int(round(h * sw / w / 2) * 2)
    log(f"background: {mode} at {sw}x{sh} (source {w}x{h} {fps:.2f}fps)")

    mp, seg = _segmenter(model_path(workdir))
    dec = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-i", src, "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-s", f"{sw}x{sh}", "-r", f"{fps}", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=sw * sh * 3 * 4)
    enc = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-s", f"{sw}x{sh}", "-r", f"{fps}", "-i", "-", "-i", src,
         "-map", "0:v", "-map", "1:a?", "-c:v", "libx264", "-preset", "veryfast",
         "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
         "-shortest", dst],
        stdin=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=sw * sh * 3 * 4)

    frame_bytes = sw * sh * 3
    small = (max(2, sw // 6), max(2, sh // 6))
    flat = COLOURS.get(mode, COLOURS["dark"])
    n = 0
    try:
        while True:
            buf = dec.stdout.read(frame_bytes)
            if not buf or len(buf) < frame_bytes:
                break
            frame = np.frombuffer(buf, np.uint8).reshape(sh, sw, 3)
            mpimg = mp.Image(image_format=mp.ImageFormat.SRGB, data=frame)
            res = seg.segment(mpimg)
            mask = res.confidence_masks[0].numpy_view()
            if mask.shape[:2] != (sh, sw):
                mask = cv2.resize(mask, (sw, sh))
            mask = np.clip(mask * float(strength), 0.0, 1.0)[..., None]
            mask = cv2.GaussianBlur(mask, (0, 0), 2.0)[..., None]
            if mode == "blur":
                tiny = cv2.resize(frame, small, interpolation=cv2.INTER_AREA)
                back = cv2.resize(cv2.GaussianBlur(tiny, (0, 0), 6), (sw, sh),
                                  interpolation=cv2.INTER_LINEAR)
            elif mode == "pixel":
                # coarse mosaic: shrink hard, then grow back with hard edges
                blocks = (max(2, sw // 28), max(2, sh // 28))
                tiny = cv2.resize(frame, blocks, interpolation=cv2.INTER_AREA)
                back = cv2.resize(tiny, (sw, sh), interpolation=cv2.INTER_NEAREST)
            else:
                back = np.zeros_like(frame)
                back[:] = flat
            out = (frame.astype(np.float32) * mask
                   + back.astype(np.float32) * (1.0 - mask))
            enc.stdin.write(out.astype(np.uint8).tobytes())
            n += 1
            if n % 300 == 0:
                log(f"background: {n} frames")
    finally:
        try:
            enc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        dec.stdout.close()
        enc.wait()
        dec.wait()
    log(f"background: {n} frames written to {dst}")
    return dst


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--mode", default="blur", choices=["blur", "pixel", "dark", "ink", "sand"])
    ap.add_argument("--workdir", default="/tmp/jantem-bg")
    a = ap.parse_args(argv)
    replace(a.input, a.output, a.mode, a.workdir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
