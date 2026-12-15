"""Single-pass edit: trim, concat, grade, subtitles, encode."""
import os
from .util import log, run, probe

GRADE_SAFE = dict(brightness=0.0, contrast=1.0, saturation=1.0, unsharp=0.0)


def measure_frames(src, duration, samples=9):
    """Average luma / saturation over a handful of frames (cheap signalstats)."""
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


def grade_filter(stats):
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
    return g


def grade_expr(g):
    parts = []
    if g["brightness"] or g["contrast"] != 1.0 or g["saturation"] != 1.0:
        parts.append(f"eq=brightness={g['brightness']:.3f}:contrast={g['contrast']:.3f}:"
                     f"saturation={g['saturation']:.3f}")
    if g["unsharp"]:
        parts.append(f"unsharp=5:5:{g['unsharp']:.2f}:5:5:0")
    return ",".join(parts)


def build_filtergraph(keeps, src_index=0):
    """trim/atrim each kept span and concat them. Kept as a script file: 300
    segments make a long graph."""
    parts = []
    labels = []
    for i, (s, e) in enumerate(keeps):
        parts.append(f"[{src_index}:v]trim=start={s:.3f}:end={e:.3f},setpts=PTS-STARTPTS[v{i}]")
        parts.append(f"[{src_index}:a]atrim=start={s:.3f}:end={e:.3f},asetpts=PTS-STARTPTS[a{i}]")
        labels.append(f"[v{i}][a{i}]")
    parts.append("".join(labels) + f"concat=n={len(keeps)}:v=1:a=1[cv][ca]")
    return ";\n".join(parts)


def output_size(iw, ih, cap=1080):
    """Final frame size: keep the source aspect, cap the long side at 1080."""
    if not iw or not ih:
        return 1920, 1080
    long_side = max(iw, ih)
    scale = min(1.0, cap / long_side)
    w = int(round(iw * scale / 2)) * 2
    h = int(round(ih * scale / 2)) * 2
    return max(w, 2), max(h, 2)


def render(src, out, keeps, subs_path, fonts_dir, grade, out_w, out_h, fps=30,
           has_audio=True, audio_from=None, timeout=14400):
    workdir = os.path.dirname(out)
    script = os.path.join(workdir, "graph.txt")
    graph = build_filtergraph(keeps)
    tail = []
    if subs_path:
        esc = subs_path.replace("\\", "/").replace(":", "\\:")
        fdir = fonts_dir.replace("\\", "/").replace(":", "\\:")
        tail.append(f"[cv]subtitles=filename='{esc}':fontsdir='{fdir}'[sv]")
        vlabel = "[sv]"
    else:
        vlabel = "[cv]"
    g = grade_expr(grade)
    chain = []
    if g:
        chain.append(g)
    chain.append(f"fps={fps}")
    chain.append(f"scale={out_w}:{out_h}:force_original_aspect_ratio=decrease")
    chain.append(f"pad={out_w}:{out_h}:(ow-iw)/2:(oh-ih)/2")
    chain.append("setsar=1")
    tail.append(f"{vlabel}{','.join(chain)}[vout]")
    tail.append("[ca]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000,aformat=sample_fmts=fltp:"
                "channel_layouts=stereo[aout]")
    graph = graph + ";\n" + ";\n".join(tail)
    with open(script, "w", encoding="utf-8") as f:
        f.write(graph)
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-nostats",
           "-i", src]
    if audio_from and audio_from != src:
        cmd += ["-i", audio_from]
    cmd += ["-filter_complex_script", script, "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-pix_fmt", "yuv420p", "-profile:v", "high", "-level", "4.1",
            "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
            "-movflags", "+faststart", "-shortest", out]
    run(cmd, timeout=timeout)
    return probe(out)
