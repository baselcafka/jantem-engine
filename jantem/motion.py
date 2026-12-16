"""Motion graphics driven by what is said: a hook title and counting numbers.

Rendered as a transparent frame track, same contract as capvideo.render_track.
"""
import os
import shutil

from PIL import Image, ImageDraw, ImageFont

from .brand import FONTS_DIR
from .util import log

NUMBERS = {
    "واحد": 1, "واحدة": 1, "اثنين": 2, "اتنين": 2, "اثنتين": 2, "تلاتة": 3, "ثلاثة": 3,
    "تلات": 3, "أربعة": 4, "اربعة": 4, "خمسة": 5, "ستة": 6, "سبعة": 7, "تمانية": 8,
    "ثمانية": 8, "تسعة": 9, "عشرة": 10, "مية": 100, "مئة": 100, "ألف": 1000, "الف": 1000,
    "مليون": 1000000, "نص": 0.5, "تلت": 0.33,
}
HOOK_SECONDS = 2.6


LATIN_TTF = "NotoSans-Bold.ttf"
SYSTEM_LATIN = ("/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")


def _shape(language):
    """Pillow's direction and language tag for the hook title."""
    if language == "ar":
        return "rtl", "ar"
    return "ltr", (language or "en")


def _font(size, weight=800, language="ar"):
    if language != "ar":
        # the Arabic face draws Cyrillic and Latin as empty boxes
        for path in [os.path.join(FONTS_DIR, LATIN_TTF)] + list(SYSTEM_LATIN):
            if os.path.exists(path):
                try:
                    return ImageFont.truetype(path, size)
                except OSError:
                    continue
    for name in ("NotoNaskhArabic[wght].ttf", "ArefRuqaa-Bold.ttf"):
        p = os.path.join(FONTS_DIR, name)
        if os.path.exists(p):
            try:
                f = ImageFont.truetype(p, size)
                try:
                    f.set_variation_by_axes([weight])
                except Exception:  # noqa: BLE001
                    pass
                return f
            except OSError:
                continue
    return ImageFont.load_default()


def _rgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def find_numbers(words, start, end):
    """Words that carry a number, in the window."""
    out = []
    for i, w in enumerate(words):
        if w["s"] < start or w["e"] > end:
            continue
        t = w["w"].strip()
        val = None
        if t.isdigit():
            val = int(t)
        else:
            val = NUMBERS.get(t)
        if val is not None and 1 <= val <= 1000000:
            out.append({"t": w["s"], "value": val})
    # keep at most three, spaced at least six seconds apart
    keep = []
    for n in out:
        if all(abs(n["t"] - k["t"]) > 6 for k in keep):
            keep.append(n)
        if len(keep) >= 3:
            break
    return keep


def hook_text(words, start, end, max_chars=34):
    """The opening line of the window, trimmed to something a title can hold."""
    inside = [w["w"] for w in words if w["s"] >= start - 0.1 and w["e"] <= end]
    if not inside:
        return ""
    line = []
    for w in inside[:9]:
        line.append(w)
        if len(" ".join(line)) > max_chars:
            line.pop()
            break
    return " ".join(line).strip(" ،.,")


def render_track(words, outdir, width, height, fps, start, end, palette="brand", hook=None,
                 language="ar"):
    """Hook title for the first seconds plus counting numbers. Returns frame count."""
    os.makedirs(outdir, exist_ok=True)
    total = int(round((end - start) * fps))
    if total <= 0:
        return 0
    hook = (hook or "").strip() or hook_text(words, start, end)
    nums = find_numbers(words, start, end)

    # each state: (kind, payload, progress) — cached and copied across frames
    cache = {}

    def frame_for(kind, payload, progress):
        key = (kind, payload, round(progress, 2))
        if key in cache:
            return cache[key]
        img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        if kind == "hook" and hook:
            dr, dl = _shape(language)
            size = int(height * 0.050)
            f = _font(size, 800, language)
            pad_x, pad_y = int(size * 0.55), int(size * 0.34)
            lines, cur = [], ""
            for word in hook.split():
                trial = (cur + " " + word).strip()
                if d.textlength(trial, font=f, direction=dr, language=dl) > width * 0.84:
                    lines.append(cur)
                    cur = word
                else:
                    cur = trial
            if cur:
                lines.append(cur)
            lines = lines[:2]
            widest = max(d.textlength(l, font=f, direction=dr, language=dl)
                         for l in lines)
            box_w = int(widest) + pad_x * 2
            box_h = int(size * 1.5) * len(lines) + pad_y * 2
            y = int(height * 0.10 + (1 - progress) * height * 0.05)
            x0 = int((width - box_w) / 2)
            d.rounded_rectangle([x0, y, x0 + box_w, y + box_h],
                                radius=max(14, size // 2), fill=_rgb("0B0908") + (205,))
            ty = y + pad_y
            for l in lines:
                d.text((width // 2, ty), l, font=f, fill=_rgb("EFCF74"), anchor="ma",
                       direction=dr, language=dl, stroke_width=max(2, size // 22),
                       stroke_fill=_rgb("0B0908"))
                ty += int(size * 1.5)
        elif kind == "num":
            size = int(height * 0.115)
            f = _font(size, 800)
            shown = payload * progress
            txt = str(int(round(shown)))
            scale = 1.0 + 0.08 * (1 - progress)
            f2 = _font(int(size * scale), 800)
            cx, cy = width // 2, int(height * 0.20)
            d.text((cx, cy), txt, font=f2, fill=_rgb("EFCF74"), anchor="mm",
                   stroke_width=max(3, size // 18), stroke_fill=_rgb("0B0908"))
        p = os.path.join(outdir, "_m_%s_%s_%.2f.png" % (kind, str(payload)[:12], progress))
        img.save(p)
        cache[key] = p
        return p

    hook_frames = int(HOOK_SECONDS * fps)
    num_windows = []
    for n in nums:
        f0 = int((n["t"] - start) * fps)
        num_windows.append((max(0, f0 - 6), min(total, f0 + int(1.1 * fps)), n["value"]))

    blank = os.path.join(outdir, "_blank.png")
    Image.new("RGBA", (width, height), (0, 0, 0, 0)).save(blank)
    written = 0
    prev_src = blank
    for f in range(total):
        src = None
        if hook and f < hook_frames:
            src = frame_for("hook", "h", min(1.0, f / max(1, int(0.35 * fps))))
        else:
            for a, b, val in num_windows:
                if a <= f < b:
                    src = frame_for("num", val, min(1.0, (f - a) / max(1, (b - a)) * 1.15))
                    break
        if src is None:
            src = blank
        shutil.copyfile(src, os.path.join(outdir, "mot_%05d.png" % f))
        written += 1
    log(f"motion track: hook={'yes' if hook else 'no'} numbers={len(nums)} frames={written}")
    return written
