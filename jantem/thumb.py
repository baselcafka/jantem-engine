"""Thumbnail: the sharpest real frame + big Arabic text in brand colours.

Text is drawn with Pillow's raqm (harfbuzz + fribidi) path, not libass, so
Arabic is shaped and ordered correctly even where the ffmpeg build's libass
cannot do it.
"""
import os
import subprocess

from PIL import Image, ImageDraw, ImageFont

from .brand import (BLACK, COFFEE, COFFEE_LIGHT, CREAM, BRAND_AR, FONTS_DIR)

W, H = 1280, 720
TITLE_TTF = "ArefRuqaa-Bold.ttf"
BODY_TTF = "NotoNaskhArabic[wght].ttf"


LATIN_TTF = "NotoSans-Bold.ttf"
SYSTEM_LATIN = ("/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")


def _shape(language):
    if language == "ar":
        return "rtl", "ar"
    return "ltr", (language or "en")


def _font(name, size, language="ar"):
    if language != "ar":
        for path in [os.path.join(FONTS_DIR, LATIN_TTF)] + list(SYSTEM_LATIN):
            if os.path.exists(path):
                try:
                    return ImageFont.truetype(path, size)
                except OSError:
                    continue
    path = os.path.join(FONTS_DIR, name)
    try:
        return ImageFont.truetype(path, size)
    except OSError:
        return ImageFont.truetype("/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf", size)


def _sharpness(png):
    p = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", png,
                        "-vf", "format=gray,convolution='0 -1 0 -1 4 -1 0 -1 0':"
                               "convolution='0 -1 0 -1 4 -1 0 -1 0',signalstats,metadata=print",
                        "-f", "null", "-"], capture_output=True, text=True)
    vals = [float(l.split("=")[1]) for l in (p.stderr or "").splitlines()
            if "signalstats.YAVG" in l]
    return vals[-1] if vals else 0.0


def pick_frame(src, duration, workdir, count=12):
    best, best_score = None, -1
    start, end = min(2.0, duration * 0.1), max(duration - 1.0, duration * 0.5)
    span = max(end - start, 0.5)
    for i in range(count):
        t = start + span * (i + 0.5) / count
        png = os.path.join(workdir, f"cand{i}.png")
        subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss",
                        f"{t:.2f}", "-i", src, "-frames:v", "1", "-vf", "scale=1280:-2",
                        png], check=True)
        if not os.path.exists(png):
            continue
        score = _sharpness(png)
        if score > best_score:
            best, best_score = png, score
    return best


def _wrap(draw, text, font, max_w, direction="rtl", language="ar"):
    words = text.split()
    lines, cur = [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if draw.textlength(trial, font=font, direction=direction, language=language) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _hex(c):
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def make(frame_png, out_jpg, hook, workdir, width=W, height=H, language="ar"):
    img = Image.open(frame_png).convert("RGB")
    # cover-fit to the canvas
    scale = max(width / img.width, height / img.height)
    img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))),
                     Image.LANCZOS)
    left = (img.width - width) // 2
    top = (img.height - height) // 2
    img = img.crop((left, top, left + width, top + height))

    # bottom scrim so the text always reads
    scrim = Image.new("L", (1, height), 0)
    for y in range(height):
        v = 0 if y < height * 0.52 else int(210 * ((y - height * 0.52) / (height * 0.48)) ** 1.3)
        scrim.putpixel((0, y), min(v, 210))
    scrim = scrim.resize((width, height))
    img = Image.composite(Image.new("RGB", (width, height), _hex(BLACK)), img, scrim)

    draw = ImageDraw.Draw(img)
    dr, dl = _shape(language)
    hook = (hook or BRAND_AR).strip()

    # the brand chip owns the bottom-left corner: the headline block has to end
    # above it, and stay a real margin clear of both side edges, whatever length
    # he types. Shrinking to fit beats running off the frame or over the chip.
    chip_h = 60 + 14 * 2
    chip_top = height - 40 - chip_h
    side = int(width * 0.0625)
    # the glyphs hang below the line box, so reserve more than a hairline
    bottom_limit = chip_top - int(height * 0.075)
    size = 104
    while size > 40:
        font = _font(TITLE_TTF, size, language)
        lines = _wrap(draw, hook, font, width - side * 2, dr, dl)
        widest = max(draw.textlength(l, font=font, direction=dr, language=dl) for l in lines)
        block_h = int(size * 1.30) * len(lines)
        if widest <= width - side * 2 and bottom_limit - block_h >= int(height * 0.10):
            break
        size -= 4
    font = _font(TITLE_TTF, size, language)
    lines = _wrap(draw, hook, font, width - side * 2, dr, dl)
    line_h = int(size * 1.30)
    block_h = line_h * len(lines)
    y = bottom_limit - block_h
    for line in lines:
        draw.text((width // 2, y), line, font=font, fill=_hex(CREAM), anchor="ma",
                  direction=dr, language=dl, stroke_width=max(4, size // 18),
                  stroke_fill=_hex(BLACK))
        y += line_h

    # brand chip, bottom left
    chip_font = _font(TITLE_TTF, 40)
    cw = int(draw.textlength(BRAND_AR, font=chip_font, direction="rtl", language="ar"))
    pad_x, pad_y = 26, 14
    box = [40, height - 40 - 60 - pad_y * 2, 40 + cw + pad_x * 2, height - 40]
    draw.rounded_rectangle(box, radius=14, fill=_hex(COFFEE))
    draw.rounded_rectangle(box, radius=14, outline=_hex(COFFEE_LIGHT), width=3)
    draw.text((box[0] + pad_x + cw // 2, box[1] + pad_y), BRAND_AR, font=chip_font,
              fill=_hex(CREAM), anchor="ma", direction="rtl", language="ar")

    img.save(out_jpg, "JPEG", quality=90, optimize=True)
    return out_jpg
