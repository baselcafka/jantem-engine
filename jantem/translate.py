"""Offline caption translation with Argos Translate (free, no key).

The package is installed and its Arabic->English model downloaded the first
time a job asks for translation, so ordinary jobs do not pay the cost. Dialect
Arabic translates loosely: expect the gist, not a polished line.
"""
import subprocess
import sys

from .util import log

_PKG = None
_CACHE = {}


def _ensure():
    global _PKG
    if _PKG is not None:
        return _PKG
    try:
        import argostranslate.package  # noqa: F401
    except ImportError:
        log("translate: installing argostranslate")
        subprocess.run([sys.executable, "-m", "pip", "install", "-q",
                        "argostranslate==1.9.6"], check=False)
    import argostranslate.package as package
    import argostranslate.translate as translate
    have = [p for p in package.get_installed_packages()
            if p.from_code == "ar" and p.to_code == "en"]
    if not have:
        log("translate: downloading the ar->en model")
        package.update_package_index()
        cand = [p for p in package.get_available_packages()
                if p.from_code == "ar" and p.to_code == "en"]
        if not cand:
            raise RuntimeError("no ar->en model available")
        package.install_from_path(cand[0].download())
    _PKG = translate
    return _PKG


def translate_lines(lines):
    """Translate a list of Arabic strings to English, keeping order."""
    tr = _ensure()
    out = []
    for line in lines:
        key = (line or "").strip()
        if not key:
            out.append("")
            continue
        if key in _CACHE:
            out.append(_CACHE[key])
            continue
        try:
            en = tr.translate(key, "ar", "en").strip()
        except Exception as exc:  # noqa: BLE001
            log(f"translate failed on {key[:20]!r}: {exc}")
            en = ""
        _CACHE[key] = en
        out.append(en)
    log(f"translate: {len([x for x in out if x])}/{len(out)} lines")
    return out


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("text", nargs="+")
    a = ap.parse_args(argv)
    print("\n".join(translate_lines(a.text)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
