"""Single-pass edit: trim, concat, grade, caption overlays, encode."""
import os
from .util import log, run, probe

GRADE_SAFE = dict(brightness=0.0, contrast=1.0, saturation=1.0, unsharp=0.0)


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


def output_size(iw, ih, cap=1080):
    if not iw or not ih:
        return 1920, 1080
    long_side = max(iw, ih)
    scale = min(1.0, cap / long_side)
    w = int(round(iw * scale / 2)) * 2
    h = int(round(ih * scale / 2)) * 2
    return max(w, 2), max(h, 2)


def build_filtergraph(keeps, src_index=0):
    parts, labels = [], []
    for i, (s, e) in enumerate(keeps):
        parts.append(f"[{src_index}:v]trim=start={s:.3f}:end={e:.3f},setpts=PTS-STARTPTS[v{i}]")
        parts.append(f"[{src_index}:a]atrim=start={s:.3f}:end={e:.3f},asetpts=PTS-STARTPTS[a{i}]")
        labels.append(f"[v{i}][a{i}]")
    parts.append("".join(labels) + f"concat=n={len(keeps)}:v=1:a=1[cv][ca]")
    return ";\n".join(parts)


def render(src, out, keeps, captions, grade, out_w, out_h, fps=30,
           audio_from=None, timeout=14400):
    """captions: [(png_path, start, end), ...] already sized to out_w x out_h."""
    workdir = os.path.dirname(out)
    script = os.path.join(workdir, "graph.txt")
    graph = build_filtergraph(keeps)

    chain = [c for c in [grade_expr(grade), f"fps={fps}",
                         f"scale={out_w}:{out_h}:force_original_aspect_ratio=decrease",
                         f"pad={out_w}:{out_h}:(ow-iw)/2:(oh-ih)/2", "setsar=1"] if c]
    tail = [f"[cv]{','.join(chain)},format=yuv420p[base]"]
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
    cmd += ["-filter_complex_script", script, "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-pix_fmt", "yuv420p", "-profile:v", "high", "-level", "4.1",
            "-c:a", "aac", "-b:a", "160k", "-ar", "48000",
            "-movflags", "+faststart", "-shortest", out]
    run(cmd, timeout=timeout)
    return probe(out)
