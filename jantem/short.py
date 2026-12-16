"""One upload in, one finished vertical short out.

Cuts pauses/repeats/fillers, burns animated word-by-word Arabic captions,
adds zooms on emphasis, a hook title, counting-number motion graphics and a
thumbnail. Everything runs on ffmpeg + Pillow; no paid service is involved.
"""
import argparse
import json
import json
import os
import time

from . import audio, asr, capvideo, cut, motion, thumb
from .util import log, log_report, probe, private, run, Timer

W, H, FPS = 1080, 1920, 30
CAPW, CAPH = 1080, 1920   # the caption and motion tracks are designed at this size
OUTW, OUTH = CAPW, CAPH   # final canvas (the format option changes this)
KEY_WORDS = ("أهم", "مهم", "خطأ", "غلط", "سر", "السر", "أكبر", "أصغر", "أول", "تاني",
             "فلوس", "جنيه", "دولار", "بالمية", "%")


def pick_window(words, duration, max_seconds):
    """Whole video when it is short; otherwise the densest speaking window."""
    if duration <= max_seconds:
        return 0.0, duration
    best, best_score = (0.0, min(max_seconds, duration)), -1.0
    step = 5.0
    t = 0.0
    while t + max_seconds <= duration:
        n = sum(1 for w in words if t <= w["s"] < t + max_seconds)
        if n > best_score:
            best_score, best = n, (t, t + max_seconds)
        t += step
    # snap the start back to the sentence-ish boundary just before it
    start, end = best
    for w in words:
        if w["s"] <= start < w["e"]:
            start = max(0.0, w["s"] - 0.25)
            break
    return start, min(end, duration)


def pick_windows(words, duration, max_seconds, count):
    """One window per short, chosen by where the talking actually is.

    Fixed offsets hand him the first thirty seconds of the video whether or not
    anything happens there; on a clip with a quiet opening that is a silent
    short. So the windows are picked in order of how many words they contain,
    and no two of them overlap.
    """
    count = max(1, int(count))
    if duration <= max_seconds:
        return [(0.0, duration)]
    taken = []
    step = 2.0
    for _ in range(count):
        best, best_score = None, -1.0
        t = 0.0
        while t + max_seconds <= duration + 0.01:
            end = min(t + max_seconds, duration)
            if not any(t < e and end > s for s, e in taken):
                n = sum(1 for w in words if t <= w["s"] < end)
                if n > best_score:
                    best_score, best = n, (t, end)
            t += step
        if best is None:
            break
        start, end = best
        for w in words:
            if w["s"] <= start < w["e"]:
                start = max(0.0, w["s"] - 0.25)
                break
        taken.append((start, min(end, duration)))
    if not taken:
        return [(0.0, min(max_seconds, duration))]
    return sorted(taken)


def emphasis_windows(words, keeps, win_start, win_end, limit=3):
    """Where to punch in: keyword and number words, mapped to edited time."""
    picked = []
    for w in words:
        if not (win_start <= w["s"] < win_end):
            continue
        t = w["w"].strip()
        if t in motion.NUMBERS or any(k in t for k in KEY_WORDS):
            picked.append(w["s"])
        if len(picked) >= limit * 2:
            break
    out = []
    for t in picked:
        if all(abs(t - p) > 4 for p in out):
            out.append(t)
        if len(out) >= limit:
            break
    windows = []
    for t in out:
        et = cut.remap(t, keeps)
        if et > 0.4:
            windows.append((int(max(0, et - 0.3) * FPS), int((et + 1.4) * FPS)))
    return windows


def zoom_expr(windows):
    if not windows:
        return None
    terms = []
    for f0, f1 in windows:
        terms.append(f"min(1,max(0,min((on-{f0})/10,({f1}-on)/10)))")
    shape = "+".join(terms)
    return f"1+0.085*min(1,{shape})"


def _target_size(fmt, info):
    """Output canvas for the requested format."""
    if fmt == "square":
        return 1080, 1080
    if fmt == "original":
        w = int(info.get("width") or 1080)
        h = int(info.get("height") or 1920)
        scale = min(1.0, 1080.0 / max(1, min(w, h)))
        w, h = int(round(w * scale)), int(round(h * scale))
        return max(2, w - w % 2), max(2, h - h % 2)
    return 1080, 1920


def build(args):
    global OUTW, OUTH
    _info = probe(args.input)
    OUTW, OUTH = _target_size(getattr(args, "format", "vertical"), _info)
    log(f"format: {getattr(args, 'format', 'vertical')} -> {OUTW}x{OUTH}")
    info = _info
    duration = info["duration"]
    log(f"source {info}")
    os.makedirs(args.workdir, exist_ok=True)
    outdir = os.path.join(args.workdir, "out")
    os.makedirs(outdir, exist_ok=True)
    wav = os.path.join(args.workdir, "speech.wav")
    with Timer("audio"):
        audio.extract(wav, args.rnnn, args.input, strength=args.audio_strength)
    cache = os.path.join(args.workdir, "words.json")
    words, tinfo = [], {}
    if os.path.exists(cache):
        try:
            with open(cache, encoding="utf-8") as f:
                saved = json.load(f)
            if saved.get("input") == os.path.basename(args.input) and saved.get("whisper") == args.whisper:
                words, tinfo = saved["words"], saved.get("info", {})
                log(f"transcript cache hit: {len(words)} words")
        except Exception as exc:  # noqa: BLE001
            log(f"transcript cache unreadable: {exc}")
    if not words:
        with Timer("asr"):
            words, tinfo = asr.transcribe(wav, args.whisper)
        try:
            with open(cache, "w", encoding="utf-8") as f:
                json.dump({"input": os.path.basename(args.input), "whisper": args.whisper,
                           "words": words, "info": tinfo}, f, ensure_ascii=False)
        except Exception as exc:  # noqa: BLE001
            log(f"transcript cache write failed: {exc}")
    log(f"transcript {len(words)} words lang={tinfo.get('language')}")

    if getattr(args, "part_count", 1) > 1 and getattr(args, "part_index", -1) >= 0:
        wins = pick_windows(words, duration, args.max_seconds, args.part_count)
        idx = min(args.part_index, len(wins) - 1)
        win_start, win_end = wins[idx]
    elif getattr(args, "window_start", -1) >= 0:
        win_start = float(args.window_start)
        win_end = min(win_start + args.max_seconds, duration)
    else:
        win_start, win_end = pick_window(words, duration, args.max_seconds)
    log(f"window {win_start:.1f}-{win_end:.1f}s")

    sil = audio.detect_silence(wav, -30.0, 0.6)
    sil_w = [(max(0.0, s - win_start), max(0.0, e - win_start)) for s, e in sil
             if e > win_start and s < win_end]
    words_w = [{"w": w["w"], "s": w["s"] - win_start, "e": w["e"] - win_start}
               for w in words if w["e"] > win_start and w["s"] < win_end]
    plan = cut.plan(sil_w, words_w, win_end - win_start, fillers=args.fillers)
    keeps = plan["keeps"]
    log(f"cuts {len(plan['cuts'])} removed {plan['removed']}s -> {len(keeps)} segments")
    edited_len = sum(e - s for s, e in keeps)

    capdir = os.path.join(args.workdir, "caps")
    motdir = os.path.join(args.workdir, "mot")
    broll_img = None
    broll_credit = ""
    if getattr(args, "broll", False):
        try:
            from . import broll as brlib
            toks = [w["w"] for w in words_w if w["w"].strip()]
            mid = len(toks) // 2
            # the subject the user typed wins: nothing free in the pipeline
            # knows what the speaker is talking about, so a phrase taken from
            # the transcript is only the fallback when no subject was given
            named = (getattr(args, "broll_q", "") or "").strip()
            if named:
                keyword = named
                private(keyword)
                log("broll: using the subject the user typed")
            else:
                # a two-word phrase beats a single word for search relevance
                keyword = " ".join(toks[max(0, mid - 1):mid + 1]) if toks else ""
                private(keyword)
                log("broll: no subject given, guessing from the transcript")
            # the stock index is English: a non-English keyword finds nothing,
            # so translate it first with the same free offline model the
            # captions use, and never fall back to an unrelated stock photo
            if keyword and not keyword.isascii():
                try:
                    from . import translate as trlib
                    en = trlib.translate_lines([keyword])[0].strip()
                    if en:
                        private(en)
                        log("broll: subject translated for the stock index")
                        keyword = en
                except Exception as exc:  # noqa: BLE001
                    log(f"broll: keyword translation unavailable: {exc}")
            # the search itself is bounded: a slow or empty stock lookup must
            # never stall the render. The clock starts after any translation,
            # whose first use downloads a model.
            deadline = time.time() + 45
            got = None
            if keyword and keyword.isascii():
                got = brlib.fetch(keyword, os.path.join(args.workdir, "broll"),
                                  deadline=deadline)
            if got:
                broll_img, broll_credit = got
            else:
                log("broll: no usable image, skipping the cutaway")
        except Exception as exc:  # noqa: BLE001
            log(f"broll skipped: {exc}")

    sfx_path = None
    sfx_credit = ""
    sfx_placed = 0
    if getattr(args, "sfx", False):
        try:
            from . import sfx as sfxlib
            got = sfxlib.fetch(os.path.join(args.workdir, "sfx"),
                               deadline=time.time() + 45)
            if got:
                clip, sfx_credit = got
                # one effect per cut, but never a machine-gun: a cut closer
                # than 1.2s to the last one gets nothing, and eight is plenty
                times, t = [], 0.0
                for (s0, e0) in keeps[:-1]:
                    t += max(0.0, e0 - s0)
                    if not times or t - times[-1] >= 1.2:
                        times.append(t)
                edited = sum(e - s for s, e in keeps)
                sfx_placed = sfxlib.track(os.path.join(args.workdir, "sfx.wav"),
                                          clip, times[:8], edited)
                if sfx_placed:
                    sfx_path = os.path.join(args.workdir, "sfx.wav")
            else:
                log("sfx: no usable effect, rendering without one")
        except Exception as exc:  # noqa: BLE001
            log(f"sfx skipped: {exc}")

    with Timer("captions"):
        translator = None
        lang_code = str(tinfo.get("language") or "ar")
        if getattr(args, "translate", False):
            if lang_code != "ar":
                # the English line is translated from Arabic; another source
                # language would produce nonsense, so say so and skip it
                log(f"translate: skipped, the transcript is {lang_code}, not Arabic")
            else:
                try:
                    from . import translate as trlib
                    translator = trlib.translate_lines
                except Exception as exc:  # noqa: BLE001
                    log(f"translation unavailable: {exc}")
        n_cap = capvideo.render_track(words_w, capdir, CAPW, CAPH, FPS, 0.0, win_end - win_start,
                                      palette=args.palette, bottom_ratio=0.20,
                                      blank_before=0.0 if args.no_motion else motion.HOOK_SECONDS,
                                      translate=translator, language=lang_code)
    n_mot = 0
    if not args.no_motion:
        with Timer("motion"):
            n_mot = motion.render_track(words_w, motdir, CAPW, CAPH, FPS, 0.0,
                                        win_end - win_start, palette=args.palette,
                                        hook=(args.thumb_text or "").strip() or None,
                                        language=lang_code)

    music_path = None
    if getattr(args, "music", False):
        try:
            from . import music as musiclib
            music_path = os.path.join(args.workdir, "bed.wav")
            musiclib.make(music_path, max(8.0, min(60.0, win_end - win_start + 2)))
            log(f"music bed: {music_path}")
        except Exception as exc:  # noqa: BLE001
            log(f"music bed failed, rendering without it: {exc}")
            music_path = None

    out = os.path.join(outdir, f"{args.name} - short.mp4")
    with Timer("render"):
        render_short(args.input, wav, out, keeps, capdir, motdir, n_cap, n_mot,
                     broll=broll_img, sfx=sfx_path,
                     flash=bool(getattr(args, "flash", False)),
                     music=music_path, music_level=float(getattr(args, "music_level", 0.22)),
                     zoom=zoom_expr(emphasis_windows(words_w, keeps, 0.0,
                                                     win_end - win_start)))

    thumb_path = None
    if not args.no_thumb:
        try:
            frame = thumb.pick_frame(args.input, duration, args.workdir)
            hook = (args.thumb_text or "").strip() or motion.hook_text(words_w, 0.0,
                                                                       win_end - win_start)
            thumb_path = thumb.make(frame, os.path.join(outdir, f"{args.name} - thumb.jpg"),
                                    hook, args.workdir, language=lang_code)
        except Exception as exc:  # noqa: BLE001
            log(f"thumbnail failed: {exc}")

    report = {
        "mode": "short",
        "source": {"duration": round(duration, 1), "width": info["width"],
                   "height": info["height"], "size": info["size"]},
        "window": [round(win_start, 1), round(win_end, 1)],
        "output": {"path": out, "size": os.path.getsize(out),
                   "duration": round(probe(out)["duration"], 1), "frame": [OUTW, OUTH]},
        "cuts": {"total": len(plan["cuts"]), "removed": plan["removed"],
                 "fillers": plan.get("filler_cuts", 0), "segments": len(keeps)},
        "captions": n_cap, "motion_frames": n_mot,
        "broll": {"credit": broll_credit or None},
        "sfx": {"credit": sfx_credit or None, "placed": sfx_placed},
        "thumbnail": thumb_path,
        "asr_ok": bool(words),
        # how much of what whisper heard it was not sure about: a shaky
        # transcript is worth saying out loud rather than passing off as fact
        "dropped": int(tinfo.get("dropped") or 0),
        "words": len(words),
        "language": {"code": lang_code,
                     "probability": round(float(tinfo.get("language_probability") or 0.0), 2),
                     "forced": bool(tinfo.get("forced"))},
        "elapsed": round(time.time() - args.t0, 1),
    }
    with open(os.path.join(outdir, "report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    log_report(report)
    return 0


def render_short(src, wav, out, keeps, capdir, motdir, n_cap, n_mot, zoom=None, music=None,
                 music_level=0.34, flash=False, broll=None, sfx=None):
    """One ffmpeg pass: trim/concat, vertical crop, zoom, caption and motion tracks."""
    work = os.path.dirname(out)
    parts, vlabels, alabels = [], [], []
    for i, (s, e) in enumerate(keeps):
        parts.append(f"[0:v]trim=start={s:.3f}:end={e:.3f},setpts=PTS-STARTPTS,fps={FPS},"
                     f"settb=AVTB,format=yuv420p[v{i}]")
        parts.append(f"[1:a]atrim=start={s:.3f}:end={e:.3f},asetpts=PTS-STARTPTS[a{i}]")
        vlabels.append(f"[v{i}]")
        alabels.append(f"[a{i}]")
    n = len(keeps)
    parts.append("".join(vlabels) + f"concat=n={n}:v=1:a=0[cv]")
    parts.append("".join(alabels) + f"concat=n={n}:v=0:a=1[ca]")
    parts.append(f"[cv]scale={W}:{H}:force_original_aspect_ratio=increase,"
                 f"crop={W}:{H},setsar=1[base]")
    label = "[base]"
    if zoom:
        parts.append(f"{label}zoompan=z='{zoom}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
                     f":d=1:s={W}x{H}:fps={FPS}[zoomed]")
        label = "[zoomed]"
    if broll:
        # drawn before the captions, so the caption stays readable over the
        # cutaway; over the first cut when there is one, else a beat in
        cut_at = (max(0.6, keeps[0][1] - keeps[0][0]) if len(keeps) > 1 else 1.2)
        idx = 2 + (1 if n_cap else 0) + (1 if n_mot else 0)
        parts.append(f"[{idx}:v]scale={W}:{H}:force_original_aspect_ratio=increase,"
                     f"crop={W}:{H},setsar=1,gblur=sigma=24[brbg]")
        parts.append(f"[{idx}:v]scale={W}:{H}:force_original_aspect_ratio=decrease[brfg]")
        parts.append("[brbg][brfg]overlay=(W-w)/2:(H-h)/2,setsar=1[br]")
        parts.append(f"{label}[br]overlay=0:0:enable='between(t,{cut_at:.2f},{cut_at + 2.0:.2f})'"
                     f"[withbroll]")
        label = "[withbroll]"
    if n_cap:
        parts.append(f"{label}[2:v]overlay=0:0:format=auto[withcaps]")
        label = "[withcaps]"
    if n_mot:
        idx = 3 if n_cap else 2
        parts.append(f"{label}[{idx}:v]overlay=0:0:format=auto[withmotion]")
        label = "[withmotion]"
    if flash and len(keeps) > 1:
        marks, t = [], 0.0
        for (s0, e0) in keeps[:-1]:
            t += max(0.0, e0 - s0)
            marks.append(f"between(t,{max(0.0, t - 0.02):.3f},{t + 0.05:.3f})")
        expr = "+".join(marks)
        parts.append(f"{label}drawbox=x=0:y=0:w={W}:h={H}:color=white@0.85:t=fill:"
                     f"enable='{expr}'[flash]")
        label = "[flash]"
    if (OUTW, OUTH) != (W, H):
        # fit the designed frame inside the requested canvas, with a blurred
        # fill behind it, so nothing is cropped or squashed
        parts.append(f"{label}split[bg][fg]")
        parts.append(f"[bg]scale={OUTW}:{OUTH}:force_original_aspect_ratio=increase,"
                     f"crop={OUTW}:{OUTH},gblur=sigma=28[bgb]")
        parts.append(f"[fg]scale={OUTW}:{OUTH}:force_original_aspect_ratio=decrease[fgs]")
        parts.append(f"[bgb][fgs]overlay=(W-w)/2:(H-h)/2[fit]")
        parts.append("[fit]null[vout]")
    else:
        parts.append(f"{label}null[vout]")
    # input slots, in the order they are added to the ffmpeg command below:
    # 0 src, 1 wav, then captions, motion, b-roll, music, sfx
    next_input = 2 + (1 if n_cap else 0) + (1 if n_mot else 0) + (1 if broll else 0)
    if music:
        midx = next_input
        next_input += 1
        parts.append("[ca]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000,"
                     "aformat=sample_fmts=fltp:channel_layouts=stereo[sp]")
        parts.append("[sp]asplit=2[spmix][spkey]")
        parts.append(f"[{midx}:a]volume={music_level:.3f},aresample=48000,"
                     "aformat=sample_fmts=fltp:channel_layouts=stereo[mus]")
        parts.append("[mus][spkey]sidechaincompress=threshold=0.06:ratio=4:"
                     "attack=20:release=350[musd]")
        parts.append("[spmix][musd]amix=inputs=2:duration=first:normalize=0:weights=1 0.9[aout]")
    else:
        parts.append("[ca]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000,"
                     "aformat=sample_fmts=fltp:channel_layouts=stereo[aout]")
    amap = "[aout]"
    if sfx:
        # after the speech is normalised, so the effects keep their own punch
        parts.append(f"[aout][{next_input}:a]amix=inputs=2:duration=first:normalize=0"
                     "[aoutsfx]")
        amap = "[aoutsfx]"
    log(f"cap files={len(os.listdir(capdir)) if n_cap else 0} "
        f"mot files={len(os.listdir(motdir)) if n_mot else 0} zoom={'yes' if zoom else 'no'}")
    log("graph: " + " ; ".join(parts)[:900])
    script = os.path.join(work, "graph.txt")
    with open(script, "w", encoding="utf-8") as f:
        f.write(";\n".join(parts))

    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-nostats", "-i", src,
           "-i", wav]
    if n_cap:
        cmd += ["-framerate", str(FPS), "-start_number", "0", "-i",
                os.path.join(capdir, "cap_%05d.png")]
    if n_mot:
        cmd += ["-framerate", str(FPS), "-start_number", "0", "-i",
                os.path.join(motdir, "mot_%05d.png")]
    if broll:
        # bound the still image: a looped input with no end can keep ffmpeg alive
        total = sum(e - s for s, e in keeps)
        cmd += ["-loop", "1", "-t", f"{max(1.0, total):.3f}", "-i", broll]
    if music:
        cmd += ["-stream_loop", "-1", "-i", music]
    if sfx:
        cmd += ["-i", sfx]
    cmd += ["-filter_complex_script", script, "-map", "[vout]", "-map", amap,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
            "-pix_fmt", "yuv420p", "-profile:v", "high", "-level", "4.2",
            "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
            "-movflags", "+faststart", "-shortest", out]
    run(cmd, timeout=7200)
    return probe(out)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.add_argument("--workdir", default="/tmp/jantem-work")
    ap.add_argument("--name", default="video")
    ap.add_argument("--whisper", default=os.environ.get("JANTEM_WHISPER", "small"))
    ap.add_argument("--max-seconds", type=float, default=90.0)
    ap.add_argument("--window-start", type=float, default=-1.0)
    ap.add_argument("--part-index", type=int, default=-1,
                    help="which short of a split: its window comes from speech density")
    ap.add_argument("--part-count", type=int, default=1)
    ap.add_argument("--translate", action="store_true")
    ap.add_argument("--music", action="store_true")
    ap.add_argument("--flash", action="store_true")
    ap.add_argument("--broll", action="store_true")
    ap.add_argument("--broll-q", default="",
                    help="the subject the user named for the cutaway image")
    ap.add_argument("--sfx", action="store_true",
                    help="place a sound effect on each cut")
    ap.add_argument("--format", default="vertical",
                    choices=["vertical", "square", "original"])
    ap.add_argument("--music-level", type=float, default=0.34)
    ap.add_argument("--palette", default="brand")
    ap.add_argument("--audio-strength", default="normal",
                    choices=["soft", "normal", "strong"])
    ap.add_argument("--thumb-text", default="")
    ap.add_argument("--rnnn", default=None)
    ap.add_argument("--fillers", action="store_true")
    ap.add_argument("--no-motion", action="store_true")
    ap.add_argument("--no-thumb", action="store_true")
    args = ap.parse_args(argv)
    args.t0 = time.time()
    return build(args)


if __name__ == "__main__":
    import sys
    sys.exit(main())
