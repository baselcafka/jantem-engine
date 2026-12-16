"""Animated word-by-word Arabic captions rendered as a transparent frame track.

One PNG per output frame, written as a numbered sequence that ffmpeg reads
directly. Frames repeat while a word is active, so the cost is one render per
word state, not per frame. Pillow with raqm does the Arabic shaping; libass on
the runner has no bidi, so it never touches text.
"""
import os
import shutil

from PIL import Image, ImageDraw, ImageFont

from .brand import FONTS_DIR
from .util import log

PALETTES = {
    "brand":  dict(text="FFFFFF", active="EFCF74", outline="0B0908", bar="0B0908", accent="C9A227"),
    "coffee": dict(text="F6EDE3", active="D9A566", outline="2A1B12", bar="2A1B12", accent="6F4E37"),
    "midnight": dict(text="EAF2FF", active="7FB2FF", outline="070B14", bar="070B14", accent="3F6FB5"),
    "bold":   dict(text="FFFFFF", active="FFD84D", outline="000000", bar="000000", accent="FFD84D"),
    "light":  dict(text="1A1614", active="8A5A2B", outline="F3EAE0", bar="F3EAE0", accent="8A5A2B"),
}

MAX_WORDS_PER_CARD = 3


LATIN_TTF = "NotoSans-Bold.ttf"
SYSTEM_LATIN = ("/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")


def _shape(language):
    """Pillow's direction and language tag for a caption language."""
    if language == "ar":
        return "rtl", "ar"
    return "ltr", (language or "en")


def _font(size, language="ar"):
    if language != "ar":
        # Cyrillic, Latin and Greek need a font that actually has the glyphs:
        # the Arabic face draws them as empty boxes
        for path in [os.path.join(FONTS_DIR, LATIN_TTF)] + list(SYSTEM_LATIN):
            if os.path.exists(path):
                try:
                    return ImageFont.truetype(path, size)
                except OSError:
                    continue
    for name in ("NotoNaskhArabic[wght].ttf", "NotoNaskhArabic-Bold.ttf", "ArefRuqaa-Bold.ttf"):
        p = os.path.join(FONTS_DIR, name)
        if os.path.exists(p):
            try:
                f = ImageFont.truetype(p, size)
                try:
                    f.set_variation_by_axes([700])
                except Exception:  # noqa: BLE001
                    pass
                return f
            except OSError:
                continue
    return ImageFont.load_default()


def _rgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def build_cards(words, start, end):
    """Group words inside the window into short cards, keeping real timings."""
    inside = [w for w in words if w["e"] > start and w["s"] < end]
    cards, cur = [], []
    for w in inside:
        cur.append(w)
        gap = 0.0
        if len(cur) > 1:
            gap = w["s"] - cur[-2]["e"]
        if len(cur) >= MAX_WORDS_PER_CARD or gap > 0.6:
            cards.append(cur)
            cur = []
    if cur:
        cards.append(cur)
    out = []
    for c in cards:
        s = max(start, c[0]["s"] - 0.05)
        e = min(end, c[-1]["e"] + 0.18)
        if e - s < 0.2:
            e = s + 0.2
        out.append({"start": s, "end": e, "words": c})
    return out


def _ink(path):
    """Fraction of non-transparent pixels — zero means nothing was drawn."""
    try:
        im = Image.open(path).convert("RGBA")
        alpha = im.getchannel("A")
        hist = alpha.histogram()
        solid = sum(hist[16:])
        return round(solid / float(im.size[0] * im.size[1]), 4)
    except Exception:  # noqa: BLE001
        return -1.0


def _layout(d, words, size, max_w, gap_ratio=0.30, stroke_ratio=0.09, language="ar"):
    """Shrink the type until the line fits, then split into two lines if needed."""
    dr, dl = _shape(language)

    def measure(ws, sz):
        f = _font(sz, language)
        gap = sz * gap_ratio
        stroke = sz * stroke_ratio
        w = sum(d.textlength(x["w"], font=f, direction=dr, language=dl) for x in ws)
        w += gap * max(0, len(ws) - 1) + stroke * 2
        return w

    sz = size
    while sz > size * 0.6 and measure(words, sz) > max_w:
        sz = int(sz * 0.94)
    if measure(words, sz) <= max_w or len(words) == 1:
        return sz, [words]
    half = (len(words) + 1) // 2
    lines = [words[:half], words[half:]]
    while sz > size * 0.6 and max(measure(l, sz) for l in lines) > max_w:
        sz = int(sz * 0.94)
    return sz, lines


def draw_card(width, height, card, active_idx, palette="brand", bottom_ratio=0.22,
              scale=1.0, language="ar"):
    dr, dl = _shape(language)
    pal = PALETTES.get(palette, PALETTES["brand"])
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    base = max(18, int(round(height * 0.058 * scale)))
    max_w = int(width * 0.86)
    size, lines = _layout(d, card["words"], base, max_w, language=language)

    en = (card.get("en") or "").strip()
    gap = size * 0.34
    stroke = max(2, int(size * 0.09))
    line_h = int(size * 1.45)
    en_size = max(14, int(size * 0.62))
    en_h = int(en_size * 1.55) if en else 0
    block_h = line_h * len(lines) + en_h
    bottom = int(height * (1 - bottom_ratio))
    top = bottom - block_h

    def line_width(line, at, first):
        """What the line actually paints: the active word is drawn a little
        larger, and the outline sits outside the measured advance."""
        w = 0.0
        for i, x in enumerate(line):
            fnt = _font(int(at * 1.05), language) if (first + i) == active_idx else _font(at, language)
            w += d.textlength(x["w"], font=fnt, direction=dr, language=dl)
        return w + gap * max(0, len(line) - 1) + 2 * stroke

    margin = int(width * 0.05)
    for _ in range(14):
        widest = 0
        first = 0
        for line in lines:
            widest = max(widest, line_width(line, size, first))
            first += len(line)
        gap = size * 0.34
        stroke = max(2, int(size * 0.09))
        pad_x = int(size * 0.7)
        if widest + 2 * pad_x <= width - 2 * margin:
            break
        # a long line must never touch the edge of the frame
        size = int(size * 0.92)
        if size < 12:
            break
        size, lines = _layout(d, card["words"], size, max_w, language=language)
    line_h = int(size * 1.45)
    block_h = line_h * len(lines) + en_h
    top = bottom - block_h
    pad_y = int(size * 0.30)
    box = [int((width - widest) / 2) - pad_x, top - pad_y,
           int((width + widest) / 2) + pad_x, bottom + pad_y]
    d.rounded_rectangle(box, radius=max(12, size // 3), fill=_rgb(pal["bar"]) + (178,))

    idx = 0
    for line in lines:
        total = sum(d.textlength(x["w"], font=_font(size, language), direction=dr, language=dl)
                    for x in line) + gap * max(0, len(line) - 1)
        # Arabic reads right to left; every other language reads left to right,
        # and the words have to be laid out in the direction they are read
        rtl = dr == "rtl"
        x = width / 2 + total / 2 if rtl else width / 2 - total / 2
        for w in line:
            txt = w["w"]
            active = idx == active_idx
            fnt = _font(int(size * 1.05), language) if active else _font(size, language)
            ww = d.textlength(txt, font=fnt, direction=dr, language=dl)
            col = _rgb(pal["active"] if active else pal["text"])
            cx = (x - ww / 2) if rtl else (x + ww / 2)
            d.text((cx, top + int(size * 1.02)),
                   txt, font=fnt, fill=col, anchor="ms", direction=dr, language=dl,
                   stroke_width=stroke, stroke_fill=_rgb(pal["outline"]))
            x += -(ww + gap) if rtl else (ww + gap)
            idx += 1
        top += line_h
    if en:
        d.text((width / 2, bottom - int(en_size * 0.35)), en,
               font=_font(en_size, "en"), fill=_rgb(pal["text"]) + (215,), anchor="ms",
               direction="ltr", language="en",
               stroke_width=max(1, int(en_size * 0.06)), stroke_fill=_rgb(pal["outline"]))
    return img


def render_track(words, outdir, width, height, fps, start, end, palette="brand",
                 bottom_ratio=0.22, style="clean", max_frames=4000, blank_before=0.0,
                 translate=None, language="ar"):
    """Write cap_%05d.png for every frame of [start, end). Returns the count."""
    os.makedirs(outdir, exist_ok=True)
    total = int(round((end - start) * fps))
    if total <= 0:
        return 0
    cards = build_cards(words, start, end)
    if translate and cards:
        try:
            texts = translate([" ".join(w["w"] for w in c["words"]) for c in cards])
            for c, t in zip(cards, texts):
                c["en"] = t
        except Exception as exc:  # noqa: BLE001
            log(f"caption translation failed, keeping Arabic only: {exc}")
    if not cards:
        return 0
    # frame -> (card index, active word index)
    plan = [None] * total
    for ci, card in enumerate(cards):
        f0 = max(0, int((card["start"] - start) * fps))
        f1 = min(total, int((card["end"] - start) * fps))
        if f1 <= f0:
            f1 = min(total, f0 + 1)
        n = len(card["words"])
        for f in range(f0, f1):
            # split the card's frames across its words by their real timing
            t = start + f / fps
            act = 0
            for wi, w in enumerate(card["words"]):
                if t >= w["s"] - 0.02:
                    act = wi
            plan[f] = (ci, act if n > 1 else 0)

    if total > max_frames:
        step = total / float(max_frames)
        for f in range(total):
            if plan[f] is None:
                continue
            src = plan[int(f / step) if int(f / step) < total else total - 1]
            plan[f] = src or plan[f]

    blank = os.path.join(outdir, "_blank.png")
    Image.new("RGBA", (width, height), (0, 0, 0, 0)).save(blank)
    cache, written = {}, 0
    BLANK = (-1, -1)
    prev = BLANK
    for f in range(total):
        if (f / fps) < blank_before:
            state = BLANK
        else:
            state = plan[f] if plan[f] is not None else prev
        if state[0] == -1:
            src = blank
        else:
            if state not in cache:
                card = cards[state[0]]
                img = draw_card(width, height, card, state[1], palette=palette,
                                bottom_ratio=bottom_ratio, language=language)
                pth = os.path.join(outdir, "_state_%d_%d.png" % state)
                img.save(pth)
                cache[state] = pth
            src = cache[state]
        shutil.copyfile(src, os.path.join(outdir, "cap_%05d.png" % f))
        prev = state
        written += 1
    sample = sorted(cache.values())[:3]
    inks = [_ink(p) for p in sample]
    log(f"caption track: {len(cards)} cards, {len(cache)} states, {written} frames, "
        f"font={_font(max(12, int(height * 0.058))).path if hasattr(_font(12), 'path') else '?'}, "
        f"ink={inks}")
    return written
