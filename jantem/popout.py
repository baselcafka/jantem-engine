"""Pop Out: the video sits in a card on a drawn background and the person's
head sticks out above the card's edge.

Uses the same free MediaPipe selfie segmentation as bg.py. Everything is drawn
on the runner with numpy/cv2; no model downloads beyond the segmenter, no paid
service.
"""
import argparse
import os
import subprocess
import sys

from .bg import model_path, _segmenter
from .util import log, probe

CARD_TOP = 0.32       # where the card's top edge sits, as a fraction of height
CARD_BOTTOM = 0.965
CARD_SIDE = 0.055
BORDER = (201, 162, 39)   # gold, matches the app
BG_TOP = (18, 14, 10)
BG_BOTTOM = (44, 34, 20)


def _rounded_mask(w, h, radius):
    import cv2
    import numpy as np
    m = np.zeros((h, w), np.uint8)
    r = max(2, int(radius))
    cv2.rectangle(m, (r, 0), (w - r - 1, h - 1), 255, -1)
    cv2.rectangle(m, (0, r), (w - 1, h - r - 1), 255, -1)
    for cx, cy in ((r, r), (w - r - 1, r), (r, h - r - 1), (w - r - 1, h - r - 1)):
        cv2.circle(m, (cx, cy), r, 255, -1)
    return m


def _background(w, h, t):
    """Dark vertical gradient with a slow warm glow that drifts with time."""
    import numpy as np
    ramp = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    base = np.zeros((h, w, 3), np.float32)
    for c in range(3):
        base[:, :, c] = BG_TOP[c] + (BG_BOTTOM[c] - BG_TOP[c]) * ramp
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    cx = w * (0.5 + 0.18 * np.sin(t * 0.55))
    cy = h * (0.26 + 0.05 * np.cos(t * 0.41))
    d = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
    glow = np.clip(1.0 - d / (0.75 * w), 0.0, 1.0) ** 2
    for c, amt in enumerate((26, 21, 9)):
        base[:, :, c] += glow * amt
    return base


def apply(src, dst, workdir="/tmp/jantem-popout", strength=1.0):
    """Write a copy of src with the pop-out framing. Returns dst."""
    import cv2
    import numpy as np

    info = probe(src)
    w, h = int(info["width"]), int(info["height"])
    fps = info.get("fps") or 30.0
    sw = w if w <= 1080 else 1080
    sh = int(round(h * sw / w / 2) * 2)
    log(f"popout at {sw}x{sh} (source {w}x{h} {fps:.2f}fps)")

    top = int(sh * CARD_TOP)
    bottom = int(sh * CARD_BOTTOM)
    side = int(sw * CARD_SIDE)
    card = _rounded_mask(sw - 2 * side, bottom - top, sw * 0.05)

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
            mask = np.clip(mask * float(strength), 0.0, 1.0)
            mask = cv2.GaussianBlur(mask, (0, 0), 1.5)

            out = _background(sw, sh, n / max(1.0, fps))
            region = out[top:bottom, side:sw - side]
            region[card > 0] = frame[top:bottom, side:sw - side][card > 0]
            # gold border around the card
            edge = cv2.morphologyEx(card, cv2.MORPH_GRADIENT,
                                    np.ones((3, 3), np.uint8))
            border_zone = out[top:bottom, side:sw - side]
            border_zone[edge > 0] = BORDER

            # the person goes on top: inside the card, and above its top edge
            # so the head pops out of the card
            # the person is drawn on top from the top of the frame down to the
            # card's bottom edge, at full width, so his head pops out above the
            # card and his shoulders are never clipped by the card's sides
            allow = np.zeros((sh, sw), np.float32)
            allow[:bottom, :] = 1.0
            m_eff = (mask[:, :, None] * allow[:, :, None]).astype(np.float32)
            out = out * (1.0 - m_eff) + frame.astype(np.float32) * m_eff
            enc.stdin.write(np.clip(out, 0, 255).astype(np.uint8).tobytes())
            n += 1
            if n % 300 == 0:
                log(f"popout: {n} frames")
    finally:
        try:
            enc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        dec.stdout.close()
        enc.wait()
        dec.wait()
    log(f"popout: {n} frames written to {dst}")
    return dst


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--workdir", default="/tmp/jantem-popout")
    a = ap.parse_args(argv)
    apply(a.input, a.output, a.workdir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
