"""Measure the heavy steps on a real GitHub runner and print one JSON table."""
import json
import os
import subprocess
import sys
import time

OUT = {}


def sh(args, timeout=1800):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


def dur_of(path):
    p = sh(["ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=nw=1:nk=1", path])
    try:
        return float((p.stdout or "").strip().splitlines()[0])
    except Exception:  # noqa: BLE001
        return 0.0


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


AR = ("النهارده هنتكلم عن المونتاج السريع وازاي توفر وقتك في الشغل "
      "الطريقة سهلة جدا وبتوفر ساعات كل يوم لو جربتها بانتظام ")


def make_wav(path, seconds=60):
    """Real speech, so whisper actually runs instead of skipping silence."""
    txt = "/tmp/ar.txt"
    with open(txt, "w", encoding="utf-8") as f:
        f.write((AR * 40))
    sh(["espeak-ng", "-v", "ar", "-s", "150", "-f", txt, "-w", "/tmp/ar.wav"])
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", "/tmp/ar.wav", "-t", str(seconds),
        "-ac", "1", "-ar", "16000", path])


def bench_whisper(wav):
    from faster_whisper import WhisperModel
    m = WhisperModel("small", device="cpu", compute_type="int8", cpu_threads=4)
    d = dur_of(wav)
    t0 = time.time()
    segs, info = m.transcribe(wav, language="ar", vad_filter=True)
    words = 0
    for s in segs:
        words += len((s.text or "").split())
    el = time.time() - t0
    return {"audio_seconds": round(d, 1), "seconds_per_audio_minute": round(el / d * 60, 1),
            "words": words}


def bench_arnndn(wav):
    model = "assets/sh.rnnn"
    if not os.path.exists(model):
        sh(["curl", "-fsSL", "-o", model,
            "https://raw.githubusercontent.com/richardpl/arnndn-models/master/sh.rnnn"])
    d = dur_of(wav)
    t0 = time.time()
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", wav,
        "-af", f"highpass=f=80,lowpass=f=14000,arnndn=model={model}:mix=1",
        "-ac", "1", "-ar", "48000", "/tmp/dn.wav"])
    el = time.time() - t0
    return {"audio_seconds": round(d, 1), "seconds_per_audio_minute": round(el / d * 60, 1)}


def bench_encode(clip):
    d = dur_of(clip)
    t0 = time.time()
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", clip,
        "-vf", "scale=1080:1920", "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
        "-c:a", "aac", "/tmp/enc.mp4"])
    el = time.time() - t0
    return {"video_seconds": round(d, 1), "x_realtime": round(d / el, 2) if el else None,
            "seconds_per_video_minute": round(el / d * 60, 1) if d else None}


def bench_vidstab(clip):
    d = dur_of(clip)
    t0 = time.time()
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", clip,
        "-vf", "vidstabdetect=shakiness=6:result=/tmp/trf.trf", "-f", "null", "-"])
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", clip,
        "-vf", "vidstabtransform=input=/tmp/trf.trf:smoothing=12", "-c:v", "libx264",
        "-preset", "ultrafast", "-crf", "28", "/tmp/stab.mp4"])
    el = time.time() - t0
    return {"video_seconds": round(d, 1), "seconds_per_video_minute": round(el / d * 60, 1)}


def bench_rembg(clip):
    import numpy as np
    import onnxruntime as ort
    from PIL import Image
    if not os.path.exists("/tmp/u2net.onnx"):
        sh(["curl", "-fsSL", "-o", "/tmp/u2net.onnx",
            "https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2net.onnx"])
    sess = ort.InferenceSession("/tmp/u2net.onnx", providers=["CPUExecutionProvider"])
    name = sess.get_inputs()[0].name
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
    return {"frames": n, "fps": round(n / el, 2),
            "seconds_per_video_minute": round(el / n * 30 * 60, 1)}


def _mp_tasks():
    import mediapipe as mp
    from mediapipe.tasks import python as mpp
    from mediapipe.tasks.python import vision
    return mp, mpp, vision


def bench_mp_selfie(clip):
    mp, mpp, vision = _mp_tasks()
    model = "/tmp/selfie.tflite"
    if not os.path.exists(model):
        sh(["curl", "-fsSL", "-o", model,
            "https://storage.googleapis.com/mediapipe-models/image_segmenter/"
            "selfie_segmenter/float16/latest/selfie_segmenter.tflite"])
    seg = vision.ImageSegmenter.create_from_options(
        vision.ImageSegmenterOptions(base_options=mpp.BaseOptions(model_asset_path=model),
                                     running_mode=vision.RunningMode.IMAGE))
    sh(["ffmpeg", "-y", "-loglevel", "error", "-i", clip, "-vf", "fps=2,scale=512:512",
        "-frames:v", "30", "/tmp/sf_%03d.png"])
    frames = sorted(f for f in os.listdir("/tmp") if f.startswith("sf_") and f.endswith(".png"))
    t0 = time.time()
    for f in frames:
        img = mp.Image.create_from_file("/tmp/" + f)
        seg.segment(img)
    el = time.time() - t0
    n = max(1, len(frames))
    return {"frames": n, "fps": round(n / el, 2),
            "seconds_per_video_minute": round(el / n * 30 * 60, 1)}


def bench_mp_face(clip):
    mp, mpp, vision = _mp_tasks()
    model = "/tmp/face.tflite"
    if not os.path.exists(model):
        sh(["curl", "-fsSL", "-o", model,
            "https://storage.googleapis.com/mediapipe-models/face_detector/"
            "blaze_face_short_range/float16/latest/blaze_face_short_range.tflite"])
    det = vision.FaceDetector.create_from_options(
        vision.FaceDetectorOptions(base_options=mpp.BaseOptions(model_asset_path=model),
                                   running_mode=vision.RunningMode.IMAGE))
    frames = sorted(f for f in os.listdir("/tmp") if f.startswith("sf_") and f.endswith(".png"))
    t0 = time.time()
    for f in frames:
        img = mp.Image.create_from_file("/tmp/" + f)
        det.detect(img)
    el = time.time() - t0
    n = max(1, len(frames))
    return {"frames": n, "fps": round(n / el, 2),
            "seconds_per_video_minute": round(el / n * 30 * 60, 1)}


def main():
    os.makedirs("assets", exist_ok=True)
    clip, wav = "/tmp/bench.mp4", "/tmp/bench.wav"
    make_clip(clip)
    make_wav(wav)
    print("inputs ready: clip=%.1fs wav=%.1fs" % (dur_of(clip), dur_of(wav)), flush=True)
    timed("whisper_small", lambda: bench_whisper(wav))
    timed("denoise_arnndn", lambda: bench_arnndn(wav))
    timed("encode_1080x1920", lambda: bench_encode(clip))
    timed("stabilise_vidstab", lambda: bench_vidstab(clip))
    timed("rembg_u2net", lambda: bench_rembg(clip))
    timed("mp_selfie_seg", lambda: bench_mp_selfie(clip))
    timed("mp_face_detect", lambda: bench_mp_face(clip))
    print("BENCH_JSON " + json.dumps(OUT), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
