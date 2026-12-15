"""One job: a video in the inbox folder -> an edited video in the outbox.

Runs inside GitHub Actions. Every credential comes from repo secrets.
"""
import json
import os
import sys
import time
import traceback

from . import drive as drivelib
from . import main as pipeline
from .util import log

APP_REPO = os.environ.get("APP_REPO", "baselcafka/jantem")
STATUS_BRANCH = os.environ.get("STATUS_BRANCH", "status")


def push_status(payload):
    """Write status.json on the app repo's status branch (no Pages rebuild)."""
    token = os.environ.get("STATUS_TOKEN")
    if not token:
        return
    import base64
    import urllib.error
    import urllib.request
    api = f"https://api.github.com/repos/{APP_REPO}/contents/status.json"
    body = json.dumps(payload, ensure_ascii=False, indent=1).encode()
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
               "User-Agent": "jantem"}
    sha = None
    try:
        req = urllib.request.Request(f"{api}?ref={STATUS_BRANCH}", headers=headers)
        with urllib.request.urlopen(req, timeout=30) as r:
            sha = json.load(r).get("sha")
    except urllib.error.HTTPError as e:
        if e.code != 404:
            log(f"status read failed: {e.code}")
    data = {"message": f"status {payload.get('state', '')}",
            "content": base64.b64encode(body).decode(),
            "branch": STATUS_BRANCH}
    if sha:
        data["sha"] = sha
    req = urllib.request.Request(api, data=json.dumps(data).encode(), headers=headers,
                                 method="PUT")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            r.read()
    except Exception as exc:  # noqa: BLE001
        log(f"status push failed: {exc}")


def main():
    file_id = os.environ.get("FILE_ID") or (sys.argv[1] if len(sys.argv) > 1 else None)
    if not file_id:
        raise SystemExit("no file_id")
    inbox = os.environ["INBOX_FOLDER_ID"]
    outbox = os.environ["OUT_FOLDER_ID"]
    workdir = "/tmp/jantem-work"
    os.makedirs(workdir, exist_ok=True)
    d = drivelib.Drive()

    meta = d.get(file_id)
    name = meta.get("name", "video.mp4")
    started = int(time.time())
    base = {"state": "processing", "stage": "download", "name": name,
            "file_id": file_id, "started": started, "updated": started}

    def st(state, stage, **extra):
        base.update({"state": state, "stage": stage, "updated": int(time.time())})
        base.update(extra)
        push_status(base)

    src = os.path.join(workdir, "source.mp4")
    try:
        st("processing", "download")
        d.download(file_id, src, progress=lambda n: log(f"downloaded {n >> 20} MB"))
        st("processing", "process")
        opts = {}
        try:
            raw = os.environ.get("JANTEM_OPTIONS") or "{}"
            opts = json.loads(raw) if raw.strip().startswith("{") else {}
        except ValueError:
            opts = {}
        argv = ["--input", src, "--workdir", workdir,
                "--name", os.path.splitext(name)[0]]
        if opts.get("cut") is False:
            argv.append("--no-cut")
        if opts.get("clean") is False:
            argv.append("--no-clean")
        if opts.get("captions") is False:
            argv.append("--no-captions")
        if opts.get("palette"):
            argv += ["--palette", str(opts["palette"])]
        if opts.get("style"):
            argv += ["--caption-style", str(opts["style"])]
        if isinstance(opts.get("grade"), (int, float)):
            argv += ["--grade-strength", str(float(opts["grade"]))]
        if opts.get("thumb_text"):
            argv += ["--thumb-text", str(opts["thumb_text"])[:80]]
        log(f"options: {opts}")
        code = pipeline.main(argv)
        outdir = os.path.join(workdir, "out")
        with open(os.path.join(outdir, "report.json"), encoding="utf-8") as f:
            report = json.load(f)
        st("processing", "upload", report=report)
        stem = os.path.splitext(name)[0]
        video = os.path.join(outdir, f"{stem} - جانتم.mp4")
        up = d.upload(video, outbox, name=f"{stem} - جانتم.mp4", mime="video/mp4",
                      description="Edited by Jantem")
        files = [{"kind": "video", "id": up.get("id"), "name": f"{stem} - جانتم.mp4"}]
        thumb = os.path.join(outdir, f"{stem} - ثمبنيل.jpg")
        if os.path.exists(thumb):
            t = d.upload(thumb, outbox, name=f"{stem} - ثمبنيل.jpg", mime="image/jpeg")
            files.append({"kind": "thumb", "id": t.get("id"), "name": f"{stem} - ثمبنيل.jpg"})
        d.set_app_properties(file_id, {"jantem_state": "done", "jantem_out": str(up.get("id"))})
        warn = None if report.get("asr_ok", True) else "no_transcript"
        st("done", "done", files=files, report=report, warning=warn,
           finished=int(time.time()), elapsed=int(time.time()) - started)
        return 0
    except Exception as exc:  # noqa: BLE001
        log(traceback.format_exc())
        try:
            d.set_app_properties(file_id, {"jantem_state": "error"})
        except Exception:  # noqa: BLE001
            pass
        st("error", "error", message=str(exc)[:400], finished=int(time.time()))
        return 1


if __name__ == "__main__":
    sys.exit(main())
