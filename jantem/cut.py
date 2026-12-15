"""Decide what to remove: silence, and repeated speech (local rules, no API).

Rules follow the plan: cut only in real pauses, keep a 0.2 s safety margin
around speech, and never let a text-based guess move a cut off an audio pause.
"""
import re
from difflib import SequenceMatcher

MARGIN = 0.20          # seconds of silence kept before/after speech
MIN_CUT = 0.22         # do not bother with cuts shorter than this
MAX_SEGMENTS = 340     # keeps the ffmpeg filter graph and its buffers sane

_AR_DIACRITICS = re.compile(r"[\u064B-\u0652\u0670\u0640]")


def norm(t):
    t = _AR_DIACRITICS.sub("", t)
    t = re.sub(r"[^\w\u0600-\u06FF]+", " ", t)
    return t.strip()


def silence_cuts(silences, duration):
    cuts = []
    for s, e in silences:
        e = min(e, duration)
        cs, ce = s + MARGIN, e - MARGIN
        if ce - cs >= MIN_CUT:
            cuts.append({"start": round(cs, 3), "end": round(ce, 3),
                         "kind": "silence", "removed": round(ce - cs, 3),
                         "gap": round(e - s, 3)})
    return cuts


def repeat_cuts(words, duration):
    """A false start sounds like the same words twice in quick succession.

    We cut the *first* attempt when the second starts soon after it and the
    wording nearly matches. Everything else is left alone.
    """
    n = len(words)
    if n < 6:
        return []
    texts = [norm(w["w"]) for w in words]
    cuts = []
    i = 0
    while i < n - 3:
        best = None
        for size in (6, 5, 4, 3, 2):
            if i + size >= n:
                continue
            first = texts[i:i + size]
            if sum(len(x) for x in first) < 6:
                continue
            for j in range(i + size, min(n - size + 1, i + size + 26)):
                second = texts[j:j + size]
                ratio = SequenceMatcher(None, first, second).ratio()
                if ratio >= 0.84:
                    gap = words[j]["s"] - words[i + size - 1]["e"]
                    if gap > 3.5:
                        continue
                    cand = {"start": words[i]["s"], "end": words[j]["s"],
                            "kind": "repeat", "ratio": round(ratio, 2),
                            "text": " ".join(w["w"] for w in words[i:i + size])[:90]}
                    if best is None or cand["end"] - cand["start"] > best["end"] - best["start"]:
                        best = cand
                    break
            if best:
                break
        if best and best["end"] - best["start"] >= 0.35:
            cuts.append({"start": round(best["start"], 3), "end": round(best["end"], 3),
                         "removed": round(best["end"] - best["start"], 3),
                         "kind": "repeat", "ratio": best["ratio"], "text": best["text"]})
            i = max(i + 2, next((k for k, w in enumerate(words) if w["s"] >= best["end"]), i + 2))
        else:
            i += 1
    return cuts


FILLERS = {"امم", "أمم", "اممم", "أممم", "مم", "ممم", "ااا", "آآ", "اا"}


def filler_cuts(words):
    """Standalone hesitation sounds. Opt-in: they are short and can be meaningful."""
    cuts = []
    for w in words or []:
        t = norm(w.get("w", ""))
        if t in FILLERS:
            d = w["e"] - w["s"]
            if 0.08 <= d <= 1.0:
                cuts.append({"start": round(max(0.0, w["s"] - 0.05), 3),
                             "end": round(w["e"] + 0.05, 3), "kind": "filler",
                             "removed": round(d + 0.1, 3), "text": w.get("w", "")})
    return cuts


def merge(cuts):
    cuts = sorted(cuts, key=lambda c: c["start"])
    out = []
    for c in cuts:
        if out and c["start"] <= out[-1]["end"] + 0.05:
            out[-1]["end"] = max(out[-1]["end"], c["end"])
            out[-1]["removed"] = round(out[-1]["end"] - out[-1]["start"], 3)
            if c["kind"] not in out[-1]["kind"]:
                out[-1]["kind"] = "silence+repeat"
        else:
            out.append(dict(c))
    return out


def keep_intervals(cuts, duration):
    keeps = []
    cur = 0.0
    for c in cuts:
        if c["start"] > cur + 0.02:
            keeps.append((cur, min(c["start"], duration)))
        cur = max(cur, c["end"])
    if cur < duration - 0.02:
        keeps.append((cur, duration))
    keeps = [(s, e) for s, e in keeps if e - s > 0.12]
    if not keeps:
        return [(0.0, duration)]
    # Trim the graph down if a noisy file produced a huge number of cuts.
    while len(keeps) > MAX_SEGMENTS:
        gaps = sorted(range(1, len(keeps)), key=lambda k: keeps[k][0] - keeps[k - 1][1])
        k = gaps[0]
        merged = (keeps[k - 1][0], keeps[k][1])
        keeps = keeps[:k - 1] + [merged] + keeps[k + 1:]
    return keeps


def plan(silences, words, duration, fillers=False):
    scuts = silence_cuts(silences, duration)
    rcuts = repeat_cuts(words, duration) if words else []
    fcuts = filler_cuts(words) if (fillers and words) else []
    cuts = merge(scuts + rcuts + fcuts)
    keeps = keep_intervals(cuts, duration)
    removed = duration - sum(e - s for s, e in keeps)
    risky = sorted([c for c in cuts if c["kind"] == "silence"],
                   key=lambda c: c.get("gap", 99))[:5]
    return {
        "cuts": cuts,
        "keeps": keeps,
        "removed": round(removed, 2),
        "removed_pct": round(100 * removed / duration, 1) if duration else 0,
        "silence_cuts": len(scuts),
        "repeat_cuts": len(rcuts),
        "filler_cuts": len(fcuts),
        "risky": risky,
    }


def remap(t, keeps):
    """Map a source timestamp onto the edited timeline."""
    out = 0.0
    for s, e in keeps:
        if t < s:
            return out
        if t <= e:
            return out + (t - s)
        out += e - s
    return out
