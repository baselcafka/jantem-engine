"""Jantem pipeline entry point.

One video in, one edited video out. Everything here is free: ffmpeg, a local
whisper model and the user's own Drive. No paid API, no GPU, no per-edit step.
"""
import argparse
import json
import os
import sys
import time

from . import audio, asr, captions, cut, render, thumb
from .util import log, probe, Timer
from .brand import BRAND_AR

HERE = os.path.dirname(os.path.abspath(__file__))


def find_fonts():
    from .brand import FONTS_DIR
    if FONTS_DIR and os.path.isdir(FONTS_DIR) and any(
            f.endswith((".ttf", ".otf")) for f in os.listdir(FONTS_DIR)):
        return FONTS_DIR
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
    ap.add_argument("--input", required=True)
    ap.add_argument("--workdir", default="/tmp/jantem-work")
    ap.add_argument("--outdir", default=None)
    ap.add_argument("--name", default=None)
    ap.add_argument("--whisper", default=os.environ.get("JANTEM_WHISPER", "small"))
    ap.add_argument("--no-captions", action="store_true")
    ap.add_argument("--palette", default="brand")
    ap.add_argument("--caption-style", default="clean")
    ap.add_argument("--no-clean", action="store_true")
    ap.add_argument("--no-cut", action="store_true")
    ap.add_argument("--fillers", action="store_true")
    ap.add_argument("--audio-strength", default="normal",
                    choices=["soft", "normal", "strong"])
    ap.add_argument("--grade-strength", type=float, default=1.0)
    ap.add_argument("--no-thumb", action="store_true")
    ap.add_argument("--thumb-text", default="")
    ap.add_argument("--format", default="original",
                    choices=["original", "vertical", "square"])
    ap.add_argument("--transition", default="hard",
                    choices=["hard", "fade", "punch"])
    ap.add_argument("--speed", type=float, default=1.0)
    ap.add_argument("--quality", default="normal", choices=["normal", "high"])
    ap.add_argument("--cut-strength", default="normal",
                    choices=["light", "normal", "strong"])
    ap.add_argument("--silence-db", type=float, default=None)
    ap.add_argument("--min-silence", type=float, default=None)
    ap.add_argument("--words-json", default=None)
    args = ap.parse_args(argv)
    CUT_PRESETS = {"light": (-34.0, 0.85), "normal": (-30.0, 0.60), "strong": (-26.0, 0.45)}
    _db, _ms = CUT_PRESETS.get(args.cut_strength, CUT_PRESETS["normal"])
    if args.silence_db is None:
        args.silence_db = _db
    if args.min_silence is None:
        args.min_silence = _ms
    args.speed = max(0.5, min(1.5, float(args.speed)))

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

    wav = os.path.join(workdir, "speech.wav")
    if info["has_audio"]:
        with Timer("audio"):
            audio.extract(wav, None if args.no_clean else find_rnnn(), args.input,
                          strength=args.audio_strength)
        levels = audio.measure(wav)
        log(f"audio levels: {levels}")
    else:
        audio.audio_stream_copy(args.input, wav, duration)
        levels = {}
    st("audio", mean_db=levels.get("mean_db"))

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

    if args.no_cut:
        plan = {"cuts": [], "keeps": [(0.0, duration)], "removed": 0.0,
                "removed_pct": 0.0, "silence_cuts": 0, "repeat_cuts": 0, "risky": []}
    else:
        silences = audio.detect_silence(wav, args.silence_db, args.min_silence)
        plan = cut.plan(silences, words, duration, fillers=args.fillers)
    log(f"cuts: {len(plan['cuts'])} removing {plan['removed']}s "
        f"({plan['removed_pct']}%) -> {len(plan['keeps'])} segments")
    st("cuts", cuts=len(plan["cuts"]), removed=plan["removed"],
       removed_pct=plan["removed_pct"], segments=len(plan["keeps"]))

    out_w, out_h = render.output_size(info["width"], info["height"], fmt=args.format)
    cap_files = []
    if not args.no_captions and words:
        cues = captions.build_cues(words, plan["keeps"])
        vertical = args.format == "vertical"
        cap_files = captions.build(cues, os.path.join(workdir, "caps"), out_w, out_h,
                                   palette=args.palette, style=args.caption_style,
                                   size_ratio=0.070 if vertical else 0.052,
                                   bottom_ratio=0.150 if vertical else 0.055)
        if args.transition == "fade" or args.speed != 1.0:
            cap_files = [(p, render.remap_time(s0, plan["keeps"], args.transition, args.speed),
                          render.remap_time(e0, plan["keeps"], args.transition, args.speed))
                         for (p, s0, e0) in cap_files]
        log(f"captions: {len(cues)} cues -> {len(cap_files)} overlays")

    stats = render.measure_frames(args.input, duration)
    grade = render.grade_filter(stats, args.grade_strength)
    log(f"frame stats {stats} -> grade {grade}")

    out_video = os.path.join(outdir, f"{base} - جانتم.mp4")
    with Timer("render"):
        out_info = render.render(args.input, out_video, plan["keeps"], cap_files,
                                 grade, out_w, out_h, fmt=args.format,
                                 transition=args.transition, speed=args.speed,
                                 quality=args.quality)
    st("render", out_size=out_info["size"], out_duration=round(out_info["duration"], 1))

    thumb_path = None
    if not args.no_thumb:
        try:
            with Timer("thumbnail"):
                frame = thumb.pick_frame(args.input, duration, workdir)
                hook = (args.thumb_text or "").strip()
                if not hook:
                    hook = " ".join(w["w"] for w in words[:7]).strip() or BRAND_AR
                if len(hook) > 40:
                    hook = hook[:40].rsplit(" ", 1)[0]
                thumb_path = thumb.make(frame, os.path.join(outdir, f"{base} - ثمبنيل.jpg"),
                                        hook, workdir)
        except Exception as exc:  # noqa: BLE001
            log(f"thumbnail failed: {exc}")

    report = {
        "source": {"name": os.path.basename(args.input), "duration": round(duration, 1),
                   "width": info["width"], "height": info["height"],
                   "fps": round(info["fps"], 2), "size": info["size"]},
        "output": {"path": out_video, "size": out_info["size"],
                   "duration": round(out_info["duration"], 1)},
        "thumbnail": thumb_path,
        "cuts": {"total": len(plan["cuts"]), "silence": plan["silence_cuts"],
                 "repeat": plan["repeat_cuts"], "removed_seconds": plan["removed"],
                 "removed_pct": plan["removed_pct"], "segments": len(plan["keeps"]),
                 "fillers": plan.get("filler_cuts", 0)},
        "riskiest": plan["risky"],
        "grade": grade,
        "captions": len(cap_files),
        "options": {"palette": args.palette, "caption_style": args.caption_style,
                    "clean": not args.no_clean, "cut": not args.no_cut,
                    "grade_strength": args.grade_strength,
                    "thumb_text": args.thumb_text, "format": args.format,
                    "transition": args.transition, "speed": args.speed,
                    "quality": args.quality, "cut_strength": args.cut_strength,
                    "fillers": args.fillers,
                    "audio_strength": args.audio_strength},
        "frame": {"width": out_w, "height": out_h},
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
