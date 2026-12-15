"""Captions drawn with Pillow (raqm/harfbuzz), not libass.

libass on some builds has no bidi or harfbuzz, and on the runner it drew
nothing at all. Pillow shapes Arabic correctly and gives exact layout, so the
captions are rendered to transparent PNGs and overlaid by ffmpeg.
"""
import os
from .cut import remap

from PIL import Image, ImageDraw, ImageFont

from .brand import FONTS_DIR, BRAND_AR

MAX_CHARS = 34
MAX_LINE = 2
MAX_CUE = 3.6

PALETTES = {
    "brand":    {"text": "F3EAE0", "outline": "0B0908", "bar": None,     "accent": "C9A227"},
    "coffee":   {"text": "F3EAE0", "outline": "2A1B12", "bar": "6F4E37", "accent": "C9A227"},
    "midnight": {"text": "FFFFFF", "outline": "05070F", "bar": "101A2E", "accent": "7FB2FF"},
    "bold":     {"text": "FFD84D", "outline": "000000", "bar": "000000", "accent": "FFD84D"},
    "light":    {"text": "141110", "outline": "FFFFFF", "bar": "F3EAE0", "accent": "6F4E37"},
}

STYLES = ("clean", "bar", "chip")


def _rgb(hex_str):
    return tuple(int(hex_str[i:i + 2], 16) for i in (0, 2, 4))


def _font(size, bold=True):
    names = ["NotoNaskhArabic[wght].ttf", "NotoNaskhArabic-Bold.ttf", "ArefRuqaa-Bold.ttf"]
    for n in names:
        p = os.path.join(FONTS_DIR, n)
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _wrap(draw, text, font, max_w):
    words = text.split()
    lines, cur = [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if not cur or draw.textlength(trial, font=font, direction="rtl", language="ar") <= max_w:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    if len(lines) > 2:                     # keep captions to two lines
        lines = [" ".join(lines[:-1]), lines[-1]]
    return lines


def draw_caption(width, height, text, palette="brand", style="clean", size_ratio=0.052,
                 bottom_ratio=0.055):
    pal = PALETTES.get(palette, PALETTES["brand"])
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    size = max(14, int(round(height * size_ratio)))
    font = _font(size)
    max_w = int(width * 0.86)
    lines = _wrap(d, text, font, max_w)
    line_h = int(size * 1.32)
    block_h = line_h * len(lines)
    bottom = height - int(height * bottom_ratio)
    top = bottom - block_h

    if style == "bar" or pal["bar"]:
        pad_x, pad_y = int(size * 0.7), int(size * 0.35)
        widest = max(d.textlength(l, font=font, direction="rtl", language="ar") for l in lines)
        box = [int((width - widest) / 2) - pad_x, top - pad_y,
               int((width + widest) / 2) + pad_x, bottom + pad_y]
        d.rounded_rectangle(box, radius=max(6, size // 3), fill=_rgb(pal["bar"]) + (215,))

    outline = max(2, int(size * 0.10))
    y = top
    for line in lines:
        d.text((width // 2, y), line, font=font, fill=_rgb(pal["text"]), anchor="ma",
               direction="rtl", language="ar", stroke_width=outline,
               stroke_fill=_rgb(pal["outline"]))
        y += line_h

    if style == "chip":
        csize = max(10, int(round(height * 0.026)))
        cf = _font(csize)
        tw = d.textlength(BRAND_AR, font=cf, direction="rtl", language="ar")
        pad = max(6, csize // 2)
        box = [width - tw - pad * 3, int(height * 0.035),
               width - pad, int(height * 0.035) + csize + pad * 2]
        d.rounded_rectangle(box, radius=max(4, csize // 3), fill=_rgb(pal["bar"] or "0B0908") + (150,))
        d.text((box[0] + pad + tw // 2, box[1] + pad), BRAND_AR, font=cf,
               fill=_rgb(pal["accent"]), anchor="ma", direction="rtl", language="ar")
    return img


def build(cues, outdir, width, height, palette="brand", style="clean", max_overlays=200,
          size_ratio=0.052, bottom_ratio=0.055):
    """Render one transparent PNG per cue; merge cues if there are too many."""
    os.makedirs(outdir, exist_ok=True)
    if len(cues) > max_overlays:
        group = len(cues) // max_overlays + 1
        merged = []
        for i in range(0, len(cues), group):
            chunk = cues[i:i + group]
            merged.append((chunk[0][0], chunk[-1][1], " ".join(c[2] for c in chunk)))
        cues = merged
    out = []
    for i, (start, end, text) in enumerate(cues):
        img = draw_caption(width, height, text, palette=palette, style=style,
                           size_ratio=size_ratio, bottom_ratio=bottom_ratio)
        path = os.path.join(outdir, f"cap{i:04d}.png")
        img.save(path)
        out.append((path, start, end))
    return out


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
        text = " ".join(x["w"] for x in c).strip()
        if text.strip():
            out.append((s, e, text))
    return out
