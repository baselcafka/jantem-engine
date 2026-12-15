"""Automatic vertical reframe: follow the face, keep the subject in shot.

The source is cropped to 9:16 by a window that slides with the detected face
(smoothed, and clamped to the frame), then scaled to 1080x1920. When no face is
found the window stays where it was, so the shot never jumps around.
"""
import argparse
import os
import subprocess
import sys
import urllib.request

from .util import log, probe

MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/face_detector/"
             "blaze_face_short_range/float16/latest/blaze_face_short_range.tflite")
MODEL_NAME = "blaze_face_short_range.tflite"
OUT_W, OUT_H = 1080, 1920


def model_path(workdir):
    os.makedirs(workdir, exist_ok=True)
    path = os.path.join(workdir, MODEL_NAME)
    if not os.path.exists(path) or os.path.getsize(path) < 100000:
        log(f"downloading {MODEL_NAME}")
        urllib.request.urlretrieve(MODEL_URL, path)
    return path


def _detector(path):
    import mediapipe as mp
    from mediapipe.tasks import python as mp_python
    from mediapipe.tasks.python import vision
    base = mp_python.BaseOptions(model_asset_path=path)
    opts = vision.FaceDetectorOptions(base_options=base, running_mode=vision.RunningMode.IMAGE,
                                      min_detection_confidence=0.4)
    return mp, vision.FaceDetector.create_from_options(opts)


def reframe(src, dst, workdir="/tmp/jantem-reframe", smooth=0.12):
    """Write a 1080x1920 copy of src whose crop window follows the speaker."""
    import cv2
    import numpy as np

    info = probe(src)
    w, h = int(info["width"]), int(info["height"])
    fps = info.get("fps") or 30.0
    if w <= 0 or h <= 0:
        raise RuntimeError("cannot read video size")

    # work at the source size but capped, detection on a small copy
    sw = w if w <= 1280 else 1280
    sh = int(round(h * sw / w / 2) * 2)
    crop_w = int(round(sh * 9 / 16 / 2) * 2)
    if crop_w > sw:
        crop_w = sw
    log(f"reframe: source {w}x{h} -> work {sw}x{sh}, crop {crop_w} wide")

    mp, det = _detector(model_path(workdir))
    dec = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-i", src, "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-s", f"{sw}x{sh}", "-r", f"{fps}", "-"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=sw * sh * 3 * 4)
    enc = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-s", f"{OUT_W}x{OUT_H}", "-r", f"{fps}", "-i", "-", "-i", src,
         "-map", "0:v", "-map", "1:a?", "-c:v", "libx264", "-preset", "veryfast",
         "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
         "-shortest", dst],
        stdin=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=OUT_W * OUT_H * 3 * 4)

    frame_bytes = sw * sh * 3
    cx = sw / 2.0
    n = faces = 0
    try:
        while True:
            buf = dec.stdout.read(frame_bytes)
            if not buf or len(buf) < frame_bytes:
                break
            frame = np.frombuffer(buf, np.uint8).reshape(sh, sw, 3)
            small = cv2.resize(frame, (160, int(160 * sh / sw)), interpolation=cv2.INTER_AREA)
            mpimg = mp.Image(image_format=mp.ImageFormat.SRGB, data=small)
            res = det.detect(mpimg)
            target = None
            if res.detections:
                boxes = sorted(res.detections, key=lambda d: d.bounding_box.width,
                               reverse=True)
                b = boxes[0].bounding_box
                target = (b.origin_x + b.width / 2.0) * (sw / 160.0)
                faces += 1
            if target is None:
                target = cx
            cx = cx + (target - cx) * smooth
            x0 = int(round(min(max(cx - crop_w / 2.0, 0), sw - crop_w)))
            view = frame[:, x0:x0 + crop_w]
            out = cv2.resize(view, (OUT_W, OUT_H), interpolation=cv2.INTER_LINEAR)
            enc.stdin.write(np.ascontiguousarray(out).tobytes())
            n += 1
            if n % 300 == 0:
                log(f"reframe: {n} frames, faces in {faces}")
    finally:
        try:
            enc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        dec.stdout.close()
        enc.wait()
        dec.wait()
    log(f"reframe: {n} frames, face found in {faces}")
    return dst


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--workdir", default="/tmp/jantem-reframe")
    a = ap.parse_args(argv)
    reframe(a.input, a.output, a.workdir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
