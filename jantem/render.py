"""Single-pass edit: trim, concat/xfade, grade, caption overlays, encode."""
import os
from .util import log, run, probe

GRADE_SAFE = dict(brightness=0.0, contrast=1.0, saturation=1.0, unsharp=0.0)
FADE_D = 0.12          # crossfade length at each cut, seconds
PUNCH = 1.07           # zoom factor for jump-cut masking
MAX_FADE_SEGMENTS = 30  # xfade chains get expensive; past this we cut hard


def measure_frames(src, duration, samples=9):
    ys, sats = [], []
    step = duration / (samples + 1)
    for i in range(1, samples + 1):
        t = step * i
        p = run(["ffmpeg", "-hide_banner", "-nostats", "-ss", f"{t:.2f}", "-i", src,
                 "-frames:v", "1", "-vf", "signalstats,metadata=print", "-f", "null", "-"],
                capture=True, check=False)
        err = p.stderr or ""
        for line in err.splitlines():
            if "lavfi.signalstats.YAVG" in line:
                try:
                    ys.append(float(line.split("=")[1]))
                except ValueError:
                    pass
            if "lavfi.signalstats.SATAVG" in line:
                try:
                    sats.append(float(line.split("=")[1]))
                except ValueError:
                    pass
    return {"yavg": sum(ys) / len(ys) if ys else None,
            "satavg": sum(sats) / len(sats) if sats else None}


def grade_filter(stats, strength=1.0):
    """One fixed, gentle curve for the whole video: consistency beats per-scene."""
    g = dict(GRADE_SAFE)
    y = stats.get("yavg")
    s = stats.get("satavg")
    if y is not None:
        if y < 78:
            g["brightness"] = 0.05
            g["contrast"] = 1.07
        elif y < 100:
            g["brightness"] = 0.025
            g["contrast"] = 1.04
        elif y > 170:
            g["brightness"] = -0.03
            g["contrast"] = 0.97
        else:
            g["contrast"] = 1.02
    if s is not None:
        if s < 42:
            g["saturation"] = 1.10
        elif s > 105:
            g["saturation"] = 0.94
        else:
            g["saturation"] = 1.03
    g["unsharp"] = 0.35
    k = max(0.0, min(1.0, strength))
    g["brightness"] *= k
    g["contrast"] = 1.0 + (g["contrast"] - 1.0) * k
    g["saturation"] = 1.0 + (g["saturation"] - 1.0) * k
    g["unsharp"] *= k
    return g


def grade_expr(g):
    parts = []
    if g["brightness"] or g["contrast"] != 1.0 or g["saturation"] != 1.0:
        parts.append(f"eq=brightness={g['brightness']:.3f}:contrast={g['contrast']:.3f}:"
                     f"saturation={g['saturation']:.3f}")
    if g["unsharp"]:
        parts.append(f"unsharp=5:5:{g['unsharp']:.2f}:5:5:0")
    return ",".join(parts)


def output_size(iw, ih, cap=1080, fmt="original"):
    """Target frame size. vertical/square crop to fill; original letterboxes."""
    iw, ih = iw or 0, ih or 0
    if fmt == "vertical":
        return (1080, 1920) if min(iw, ih) >= 720 else (720, 1280)
    if fmt == "square":
        return (1080, 1080) if min(iw, ih) >= 540 else (720, 720)
    if not iw or not ih:
        return 1920, 1080
    long_side = max(iw, ih)
    scale = min(1.0, cap / long_side)
    w = int(round(iw * scale / 2)) * 2
    h = int(round(ih * scale / 2)) * 2
    return max(w, 2), max(h, 2)


def build_filtergraph(keeps, src_index=0, transition="hard", speed=1.0, fps=30):
    n = len(keeps)
    fade = transition == "fade" and 1 < n <= MAX_FADE_SEGMENTS
    punch = transition == "punch"
    parts = []
    for i, (s, e) in enumerate(keeps):
        v = (f"[{src_index}:v]trim=start={s:.3f}:end={e:.3f},setpts=PTS-STARTPTS,"
             f"fps={fps},settb=AVTB,format=yuv420p")
        if punch and i % 2 == 1:
            v += (f",crop=trunc(iw/{PUNCH:.4f}/2)*2:trunc(ih/{PUNCH:.4f}/2)*2")
        parts.append(v + f"[v{i}]")
        a = (f"[{src_index}:a]atrim=start={s:.3f}:end={e:.3f},asetpts=PTS-STARTPTS,"
             f"aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo")
        if speed != 1.0:
            a += f",atempo={speed:.4f}"
        parts.append(a + f"[a{i}]")

    if fade:
        cur, length = "[v0]", keeps[0][1] - keeps[0][0]
        for i in range(1, n):
            off = max(0.0, length - FADE_D)
            parts.append(f"{cur}[v{i}]xfade=transition=fade:duration={FADE_D:.3f}:"
                         f"offset={off:.3f}[x{i}]")
            cur = f"[x{i}]"
            length = length + (keeps[i][1] - keeps[i][0]) - FADE_D
        parts.append(f"{cur}null[cv]")
        acur = "[a0]"
        for i in range(1, n):
            parts.append(f"{acur}[a{i}]acrossfade=d={FADE_D:.3f}:c1=tri:c2=tri[ax{i}]")
            acur = f"[ax{i}]"
        parts.append(f"{acur}anull[ca]")
    else:
        parts.append("".join(f"[v{i}][a{i}]" for i in range(n))
                     + f"concat=n={n}:v=1:a=1[cv][ca]")
    if speed != 1.0:
        parts.append(f"[cv]setpts=PTS/{speed:.4f}[cv2]")
    return ";\n".join(parts)


def remap_time(t, keeps, transition="hard", speed=1.0):
    """Map a time on the plain concatenated timeline to the final one."""
    if transition == "fade" and 1 < len(keeps) <= MAX_FADE_SEGMENTS:
        acc = final = 0.0
        last = len(keeps) - 1
        for i, (s, e) in enumerate(keeps):
            d = e - s
            if t <= acc + d:
                return (final + (t - acc)) / speed
            acc += d
            final += d - (FADE_D if i < last else 0.0)
        return t / speed
    return t / speed


def render(src, out, keeps, captions, grade, out_w, out_h, fps=30,
           audio_from=None, timeout=14400, fmt="original", transition="hard",
           speed=1.0, quality="normal"):
    """captions: [(png_path, start, end), ...] already sized to out_w x out_h."""
    workdir = os.path.dirname(out)
    script = os.path.join(workdir, "graph.txt")
    graph = build_filtergraph(keeps, transition=transition, speed=speed, fps=fps)

    cover = fmt in ("vertical", "square")
    fit = (f"scale={out_w}:{out_h}:force_original_aspect_ratio=increase,"
           f"crop={out_w}:{out_h}" if cover else
           f"scale={out_w}:{out_h}:force_original_aspect_ratio=decrease,"
           f"pad={out_w}:{out_h}:(ow-iw)/2:(oh-ih)/2")
    chain = [c for c in [grade_expr(grade), fit, "setsar=1"] if c]
    label = "[cv2]" if speed != 1.0 else "[cv]"
    tail = [f"{label}{','.join(chain)},format=yuv420p[base]"]
    label = "[base]"
    for i, (png, start, end) in enumerate(captions):
        idx = i + 1                      # input 0 is the video
        tail.append(f"{label}[{idx}:v]overlay=0:0:enable='between(t,{start:.2f},{end:.2f})'"
                    f":format=auto[o{i}]")
        label = f"[o{i}]"
    tail.append(f"{label}null[vout]")
    tail.append("[ca]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000,"
                "aformat=sample_fmts=fltp:channel_layouts=stereo[aout]")
    graph = graph + ";\n" + ";\n".join(tail)
    with open(script, "w", encoding="utf-8") as f:
        f.write(graph)

    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-nostats", "-i", src]
    for png, _, _ in captions:
        cmd += ["-i", png]
    if audio_from and audio_from != src:
        cmd += ["-i", audio_from]
    preset, crf = ("medium", "20") if quality == "high" else ("veryfast", "23")
    cmd += ["-filter_complex_script", script, "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", preset, "-crf", crf,
            "-pix_fmt", "yuv420p", "-profile:v", "high", "-level", "4.1",
            "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
            "-movflags", "+faststart", "-shortest", out]
    run(cmd, timeout=timeout)
    return probe(out)
