"""Jantem pipeline entry point.

One video in, one edited video out. Everything here is free: ffmpeg, a local
whisper model and the user's own Drive. No paid API, no GPU, no per-edit step.
"""
import argparse
import json
import os
import shutil
import sys
import time

from . import audio, asr, cut, render, subs, thumb
from .util import log, probe, run, Timer
from .brand import BRAND_AR

HERE = os.path.dirname(os.path.abspath(__file__))


def find_fonts():
    """A directory holding Arabic fonts for libass (shipped fonts first)."""
    from .brand import FONTS_DIR
    if FONTS_DIR and os.path.isdir(FONTS_DIR) and any(
            f.endswith((".ttf", ".otf")) for f in os.listdir(FONTS_DIR)):
        return FONTS_DIR
    candidates = [
        os.environ.get("JANTEM_FONTS_DIR"),
        "/usr/share/fonts/truetype/noto",
        "/usr/share/fonts/truetype/amiri",
        "/usr/share/fonts/opentype/noto",
        "/usr/share/fonts",
    ]
    for c in candidates:
        if c and os.path.isdir(c):
            for root, _, files in os.walk(c):
                if any(f.lower().endswith((".ttf", ".otf")) and
                       ("arab" in f.lower() or "amiri" in f.lower() or "ruqaa" in f.lower()
                        or "cairo" in f.lower()) for f in files):
                    return root if root != c else c
    return "/usr/share/fonts"


def find_rnnn():
    for c in (os.environ.get("JANTEM_RNNN"), os.path.join(HERE, "..", "assets", "sh.rnnn"),
              "/tmp/sh.rnnn", os.path.join(HERE, "assets", "sh.rnnn")):
        if c and os.path.exists(c):
            return c
    return None


def status_cb(path):
    def cb(stage, **extra):
        data = {"stage": stage, "at": int(time.time()), **extra}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        log(f"stage={stage} {extra}")
    return cb


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True, help="local path of the source video")
    ap.add_argument("--workdir", default="/tmp/jantem-work")
    ap.add_argument("--outdir", default=None)
    ap.add_argument("--name", default=None, help="base name for outputs")
    ap.add_argument("--whisper", default=os.environ.get("JANTEM_WHISPER", "base"))
    ap.add_argument("--no-subs", action="store_true")
    ap.add_argument("--no-brand", action="store_true")
    ap.add_argument("--no-thumb", action="store_true")
    ap.add_argument("--silence-db", type=float, default=-30.0)
    ap.add_argument("--min-silence", type=float, default=0.6)
    ap.add_argument("--words-json", default=None, help="cache/reuse a transcript")
    args = ap.parse_args(argv)

    t_all = time.time()
    workdir = args.workdir
    outdir = args.outdir or os.path.join(workdir, "out")
    os.makedirs(workdir, exist_ok=True)
    os.makedirs(outdir, exist_ok=True)
    base = args.name or os.path.splitext(os.path.basename(args.input))[0]
    base = "".join(ch for ch in base if ch not in '\\/:*?"<>|').strip() or "video"
    st = status_cb(os.path.join(workdir, "status.json"))

    info = probe(args.input)
    log(f"source: {info}")
    st("probe", duration=round(info["duration"], 1), width=info["width"],
       height=info["height"], fps=round(info["fps"], 2))

    duration = info["duration"]
    if duration <= 0:
        raise RuntimeError("could not read the video duration")

    # 1. audio
    wav = os.path.join(workdir, "speech.wav")
    if info["has_audio"]:
        with Timer("audio"):
            audio.extract(wav, find_rnnn(), args.input)
        levels = audio.measure(wav)
        log(f"audio levels: {levels}")
    else:
        audio.audio_stream_copy(args.input, wav, duration)
        levels = {}
    st("audio", mean_db=levels.get("mean_db"))

    # 2. transcript
    words, tinfo = [], {"language": "ar", "language_probability": 0.0}
    asr_ok = True
    cache = args.words_json
    if cache and os.path.exists(cache):
        with open(cache, encoding="utf-8") as f:
            data = json.load(f)
        words, tinfo = data["words"], data.get("info", tinfo)
        log(f"reused transcript ({len(words)} words)")
    else:
        try:
            with Timer("asr"):
                words, tinfo = asr.transcribe(wav, args.whisper)
            if cache:
                with open(cache, "w", encoding="utf-8") as f:
                    json.dump({"words": words, "info": tinfo}, f, ensure_ascii=False)
        except Exception as exc:  # noqa: BLE001
            asr_ok = False
            log(f"TRANSCRIPT FAILED, cuts fall back to silence only: {exc}")
    st("transcript", words=len(words), language=tinfo.get("language"))

    # 3. cuts
    silences = audio.detect_silence(wav, args.silence_db, args.min_silence)
    plan = cut.plan(silences, words, duration)
    log(f"cuts: {len(plan['cuts'])} ({plan['silence_cuts']} silence, "
        f"{plan['repeat_cuts']} repeat) removing {plan['removed']}s "
        f"({plan['removed_pct']}%) -> {len(plan['keeps'])} segments")
    st("cuts", cuts=len(plan["cuts"]), removed=plan["removed"],
       removed_pct=plan["removed_pct"], segments=len(plan["keeps"]))

    # 4. subtitles + brand card
    out_w, out_h = render.output_size(info["width"], info["height"])
    subs_path = None
    if not args.no_subs and words:
        cues = subs.build_cues(words, plan["keeps"])
        subs_path = subs.write(os.path.join(workdir, "subs.ass"), cues, out_w, out_h)
        log(f"subtitles: {len(cues)} cues")

    # 5. grade
    stats = render.measure_frames(args.input, duration)
    grade = render.grade_filter(stats)
    log(f"frame stats {stats} -> grade {grade}")

    # 6. render
    out_video = os.path.join(outdir, f"{base} - جانتم.mp4")
    with Timer("render"):
        out_info = render.render(args.input, out_video, plan["keeps"], subs_path,
                                 find_fonts(), grade, out_w, out_h)
    st("render", out_size=out_info["size"], out_duration=round(out_info["duration"], 1))

    # 7. thumbnail
    thumb_path = None
    if not args.no_thumb:
        try:
            with Timer("thumbnail"):
                frame = thumb.pick_frame(args.input, duration, workdir)
                hook = " ".join(w["w"] for w in words[:7]).strip() or BRAND_AR
                if len(hook) > 40:
                    hook = hook[:40].rsplit(" ", 1)[0]
                thumb_path = thumb.make(frame, os.path.join(outdir, f"{base} - ثمبنيل.jpg"),
                                        hook, workdir)
        except Exception as exc:  # noqa: BLE001
            log(f"thumbnail failed: {exc}")

    # 8. report
    report = {
        "source": {"name": os.path.basename(args.input), "duration": round(duration, 1),
                   "width": info["width"], "height": info["height"],
                   "fps": round(info["fps"], 2), "size": info["size"]},
        "output": {"path": out_video, "size": out_info["size"],
                   "duration": round(out_info["duration"], 1)},
        "thumbnail": thumb_path,
        "cuts": {"total": len(plan["cuts"]), "silence": plan["silence_cuts"],
                 "repeat": plan["repeat_cuts"], "removed_seconds": plan["removed"],
                 "removed_pct": plan["removed_pct"], "segments": len(plan["keeps"])},
        "riskiest": plan["risky"],
        "grade": grade,
        "language": tinfo,
        "asr_ok": asr_ok,
        "elapsed_seconds": round(time.time() - t_all, 1),
    }
    with open(os.path.join(outdir, "report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    st("done", out_size=out_info["size"], elapsed=report["elapsed_seconds"])
    log(f"DONE in {report['elapsed_seconds']}s -> {out_video}")
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
