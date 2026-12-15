"""Arabic subtitles as ASS (libass handles RTL shaping correctly)."""
import os
from .brand import (CREAM, BLACK, COFFEE, COFFEE_LIGHT, BRAND_AR, BRAND_HANDLE,
                    FONT_TITLE, FONT_BODY, ass_color, CHIP_ALPHA)
from .cut import remap

MAX_CHARS = 40
MAX_LINE = 2
MAX_CUE = 3.4


def _fmt(t):
    if t < 0:
        t = 0
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = t % 60
    return f"{h:d}:{m:02d}:{s:05.2f}"


def _wrap(text):
    words = text.split()
    lines, cur = [], ""
    for w in words:
        if len(cur) + len(w) + 1 <= 22 and len(lines) < MAX_LINE - 1:
            cur = (cur + " " + w).strip()
        elif len(cur) + len(w) + 1 <= MAX_CHARS and len(lines) == MAX_LINE - 1:
            cur = (cur + " " + w).strip()
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return "\\N".join(lines[:MAX_LINE])


def build_cues(words, keeps):
    cues = []
    cur = []
    for w in words:
        if not cur:
            cur = [w]
            continue
        gap = w["s"] - cur[-1]["e"]
        text = " ".join(x["w"] for x in cur + [w])
        if gap > 0.55 or len(text) > MAX_CHARS or (w["e"] - cur[0]["s"]) > MAX_CUE:
            cues.append(cur)
            cur = [w]
        else:
            cur.append(w)
    if cur:
        cues.append(cur)
    out = []
    for c in cues:
        s = remap(c[0]["s"], keeps)
        e = remap(c[-1]["e"], keeps)
        if e - s < 0.35:
            e = s + 0.35
        text = _wrap(" ".join(x["w"] for x in c))
        if text.strip():
            out.append((s, e, text))
    return out


def write(path, cues, width, height, offset=0.0):
    size = max(14, int(round(height / 1080 * 58)))
    if height < 500:
        size = max(16, int(round(height * 0.055)))
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 0
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,{FONT_BODY},{size},{ass_color(CREAM)},{ass_color(COFFEE_LIGHT)},{ass_color(BLACK)},{ass_color(BLACK,'C0')},-1,0,0,0,100,100,0,0,1,3.2,1.6,2,90,90,{max(40, int(height/1080*66))},1
Style: Brand,{FONT_TITLE},{max(11, int(round(height/1080*34)))},{ass_color(COFFEE_LIGHT,'28')},&H000000FF,{ass_color(BLACK,'00')},{ass_color(BLACK,'00')},-1,0,0,0,100,100,0,0,1,0,0,9,40,40,34,1
Style: Title,{FONT_TITLE},{max(22, int(round(height/1080*120)))},{ass_color(COFFEE_LIGHT)},&H000000FF,{ass_color(BLACK)},{ass_color(BLACK)},-1,0,0,0,100,100,2,0,1,4,0,5,60,60,0,1
Style: Sub2,{FONT_BODY},{max(15, int(round(height/1080*46)))},{ass_color(COFFEE_LIGHT)},&H000000FF,{ass_color(BLACK)},{ass_color(BLACK)},-1,0,0,0,100,100,1,0,1,3,0,5,60,60,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [head]
    for s, e, text in cues:
        lines.append(f"Dialogue: 0,{_fmt(s + offset)},{_fmt(e + offset)},Sub,,0,0,0,,{text}\n")
    with open(path, "w", encoding="utf-8") as f:
        f.writelines(lines)
    return path


def write_title(path, width, height, brand=BRAND_AR, handle=BRAND_HANDLE, dur=2.6):
    """Intro card + a small persistent brand chip, as one ASS file."""
    head = open(path, encoding="utf-8").read() if os.path.exists(path) else None
    extra = [
        f"Dialogue: 1,{_fmt(0.25)},{_fmt(dur)},Title,,0,0,0,,{brand}\n",
        f"Dialogue: 2,{_fmt(0.55)},{_fmt(dur)},Sub2,,0,0,0,,{handle}\n",
    ]
    if head:
        txt = "".join(extra) + head
        with open(path, "w", encoding="utf-8") as f:
            f.write(txt)
