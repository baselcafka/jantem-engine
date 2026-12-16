"""B-roll cutaway: one Creative Commons image over a cut, fetched without a key.

Uses Openverse (api.openverse.org), which answers anonymously with a rate limit
of 100 requests a minute. The credit line is returned so it can be written next
to the output instead of burned into the frame.
"""
import json
import os
import urllib.parse
import urllib.request

from .util import log

API = "https://api.openverse.org/v1/images/"
UA = "montage-video-app/1.0 (personal project)"


def search(keyword, limit=5):
    q = urllib.parse.urlencode({"q": keyword, "license_type": "commercial",
                                "page_size": limit})
    req = urllib.request.Request(API + "?" + q, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=10) as r:
        data = json.loads(r.read().decode("utf-8"))
    out = []
    for item in data.get("results", []):
        url = item.get("url")
        if not url:
            continue
        w = item.get("width") or 0
        h = item.get("height") or 0
        out.append({"url": url, "creator": item.get("creator") or "",
                    "license": item.get("license") or "",
                    "page": item.get("foreign_landing_url") or "",
                    "w": int(w), "h": int(h),
                    "landscape": bool(w and h and w > h)})
    # a cutaway looks right when it is landscape and big enough to fill a
    # vertical frame without upscaling mush
    out.sort(key=lambda r: (r["landscape"], r["w"] * r["h"]), reverse=True)
    return out


def fetch(keyword, workdir, limit=5, deadline=None):
    """Download the first usable image for keyword. Returns (path, credit) or None."""
    os.makedirs(workdir, exist_ok=True)
    try:
        hits = search(keyword, limit)
    except Exception as exc:  # noqa: BLE001
        log(f"broll: search failed: {exc}")
        return None
    import time as _time
    for i, hit in enumerate(hits):
        if deadline is not None and _time.time() > deadline:
            log("broll: out of time, stopping the search")
            return None
        path = os.path.join(workdir, f"broll_{i}.img")
        try:
            req = urllib.request.Request(hit["url"], headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=10) as r, open(path, "wb") as f:
                f.write(r.read(6 << 20))
            if os.path.getsize(path) < 8000:
                continue
            credit = f"B-roll: {hit['creator'] or 'unknown'} / {hit['license']} / {hit['page']}"
            # the keyword is his words and the picture says what it is about:
            # neither goes into a public log. The credit rides in the report.
            log("broll: image downloaded, credit recorded in the report")
            return path, credit
        except Exception as exc:  # noqa: BLE001
            log(f"broll: download failed: {exc}")
    return None
