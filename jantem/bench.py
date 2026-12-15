"""Measure the heavy steps on a real GitHub runner and print one JSON table.

Nothing here is a guess: every number is wall-clock seconds measured on the
free runner, so a one-hour input can be estimated from it honestly.
"""
import json
import os
import subprocess
import sys
import time

OUT = {}


def sh(args, timeout=1800):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


def timed(name, fn):
    t0 = time.time()
    try:
        extra = fn()
        OUT[name] = {"seconds": round(time.time() - t0, 2), **(extra or {})}
    except Exception as exc:  # noqa: BLE001
        OUT[name] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
    print(name, OUT[name], flush=True)


def make_clip(path, seconds=20, size="1080x1920"):
    sh(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
        "-i", f"testsrc2=s={size}:r=30:d={seconds}",
        "-f", "lavfi", "-i", f"sine=f=220:d={seconds}",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
        "-c:a", "aac", "-shortest", path])


def make_wav(path, seconds=60):
    sh(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
        "-i", f"anoisesrc=d={seconds}:c=pink:a=0.05", "-ac", "1", "-ar", "16000", path])


def bench_whisper(wav):
    from faster_whisper import WhisperModel
    m = WhisperModel("small", device="cpu", compute_type="int8", cpu_threads=4)
    dur = float(sh(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                    "-of", "default=nw=1:nk=1", wav]).stdout.strip())
    t0 = time.time()
    segs, info = m.transcribe(wav, language="ar", vad_filter=True)
    n = sum(1 for _ in segs)
    el = time.time() - t0
    return {"audio_seconds": round(dur, 1), "seconds_per_audio_minute": round(el / dur * 60, 1),
            "segments": n}


def bench_arnndn(wav):
    model = "assets/sh.rnnn"
    if not os.path.exists(model):
        sh(["curl", "-fsSL", "-o", model,
            "https://raw.githubusercontent.com/richardpl/arnndn-models/master/sh.rnnn"])
    dur = float(sh(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                    "-of", "default=nw=1:nk=1", wav]).stdout.strip())
    t0 = time.time()
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", wav,
        "-af", f"highpass=f=80,lowpass=f=14000,arnndn=model={model}:mix=1",
        "-ac", "1", "-ar", "48000", "/tmp/dn.wav"])
    el = time.time() - t0
    return {"audio_seconds": round(dur, 1), "seconds_per_audio_minute": round(el / dur * 60, 1)}


def bench_rembg(clip):
    import numpy as np
    import onnxruntime as ort
    from PIL import Image
    url = ("https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2net.onnx")
    if not os.path.exists("/tmp/u2net.onnx"):
        sh(["curl", "-fsSL", "-o", "/tmp/u2net.onnx", url])
    sess = ort.InferenceSession("/tmp/u2net.onnx", providers=["CPUExecutionProvider"])
    name = sess.get_inputs()[0].name
    # 20 frames of the clip, 320x320 like rembg does internally
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", clip, "-vf", "fps=1,scale=320:320",
        "-frames:v", "20", "/tmp/fr_%03d.png"])
    frames = sorted(f for f in os.listdir("/tmp") if f.startswith("fr_") and f.endswith(".png"))
    t0 = time.time()
    for f in frames:
        img = Image.open("/tmp/" + f).convert("RGB")
        x = np.asarray(img, dtype=np.float32) / 255.0
        x = np.transpose(x, (2, 0, 1))[None]
        sess.run(None, {name: x})
    el = time.time() - t0
    n = max(1, len(frames))
    return {"frames": n, "fps": round(n / el, 2), "seconds_per_video_minute": round(el / n * 30 * 60, 1)}


def bench_mediapipe_selfie(clip):
    import mediapipe as mp
    import numpy as np
    from PIL import Image
    seg = mp.solutions.selfie_segmentation.SelfieSegmentation(model_selection=1)
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", clip, "-vf", "fps=2,scale=512:512",
        "-frames:v", "30", "/tmp/sf_%03d.png"])
    frames = sorted(f for f in os.listdir("/tmp") if f.startswith("sf_") and f.endswith(".png"))
    t0 = time.time()
    for f in frames:
        img = np.asarray(Image.open("/tmp/" + f).convert("RGB"))
        seg.process(img)
    el = time.time() - t0
    n = max(1, len(frames))
    return {"frames": n, "fps": round(n / el, 2), "seconds_per_video_minute": round(el / n * 30 * 60, 1)}


def bench_face(clip):
    import mediapipe as mp
    import numpy as np
    from PIL import Image
    det = mp.solutions.face_detection.FaceDetection(model_selection=0, min_detection_confidence=0.5)
    frames = sorted(f for f in os.listdir("/tmp") if f.startswith("sf_") and f.endswith(".png"))
    t0 = time.time()
    for f in frames:
        img = np.asarray(Image.open("/tmp/" + f).convert("RGB"))
        det.process(img)
    el = time.time() - t0
    n = max(1, len(frames))
    return {"frames": n, "fps": round(n / el, 2), "seconds_per_video_minute": round(el / n * 30 * 60, 1)}


def bench_vidstab(clip):
    dur = float(sh(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                    "-of", "default=nw=1:nk=1", clip]).stdout.strip())
    t0 = time.time()
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", clip,
        "-vf", "vidstabdetect=shakiness=6:result=/tmp/trf.trf", "-f", "null", "-"])
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", clip,
        "-vf", "vidstabtransform=input=/tmp/trf.trf:smoothing=12", "-c:v", "libx264",
        "-preset", "ultrafast", "-crf", "28", "/tmp/stab.mp4"])
    el = time.time() - t0
    return {"video_seconds": round(dur, 1), "seconds_per_video_minute": round(el / dur * 60, 1)}


def bench_encode(clip):
    dur = float(sh(["ffprobe", "-v", "error", "-show_entries", "format/duration",
                    "-of", "default=nw=1:nk=1", clip]).stdout.strip())
    t0 = time.time()
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", clip,
        "-vf", "scale=1080:1920", "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
        "-c:a", "aac", "/tmp/enc.mp4"])
    el = time.time() - t0
    return {"video_seconds": round(dur, 1), "x_realtime": round(dur / el, 2)}


def bench_piper():
    sh([sys.executable, "-m", "pip", "install", "-q", "piper-tts"], timeout=900)
    from piper import PiperVoice  # noqa: F401  (import check only)
    return {"installed": True}


def main():
    os.makedirs("assets", exist_ok=True)
    clip, wav = "/tmp/bench.mp4", "/tmp/bench.wav"
    make_clip(clip)
    make_wav(wav)
    print("clip and wav ready", flush=True)
    timed("whisper_small", lambda: bench_whisper(wav))
    timed("denoise_arnndn", lambda: bench_arnndn(wav))
    timed("encode_1080x1920", lambda: bench_encode(clip))
    timed("stabilise_vidstab", lambda: bench_vidstab(clip))
    timed("rembg_u2net", lambda: bench_rembg(clip))
    timed("mediapipe_selfie", lambda: bench_mediapipe_selfie(clip))
    timed("mediapipe_face", lambda: bench_face(clip))
    print("BENCH_JSON " + json.dumps(OUT), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
