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
from . import proof as prooflib
from . import short as shortpipe
from . import util
from .util import log, probe

APP_REPO = os.environ.get("APP_REPO", "baselcafka/montage")
STATUS_BRANCH = os.environ.get("STATUS_BRANCH", "status")
STATUS_NAME = os.environ.get("JANTEM_STATUS_NAME", "jantem-status.json")
HISTORY_MAX = 6


def _status_headers(token):
    return {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
            "User-Agent": "jantem"}


def read_status():
    """Current payload and blob sha on the status branch ({} when absent)."""
    import urllib.error
    import urllib.request
    token = os.environ.get("STATUS_TOKEN")
    if not token:
        return {}, None
    api = f"https://api.github.com/repos/{APP_REPO}/contents/status.json?ref={STATUS_BRANCH}"
    try:
        req = urllib.request.Request(api, headers=_status_headers(token))
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.load(r)
        import base64
        raw = base64.b64decode(data.get("content") or "")
        return json.loads(raw or b"{}"), data.get("sha")
    except Exception as exc:  # noqa: BLE001
        log(f"status read failed: {exc}")
        return {}, None


PUBLIC_FIELDS = ("state", "stage", "source", "started", "updated", "finished", "warning")


def public_status(payload):
    """The copy that goes on the public status branch.

    Anyone can read that file without a login, so it carries nothing that
    identifies him or his work: no file names, no Drive ids or links, no
    transcript, no options, no history, no exception text. Only the state, the
    step, timestamps and plain counts. The full document goes to the Drive
    status file, which only his own token can read.
    """
    out = {k: payload[k] for k in PUBLIC_FIELDS if k in payload}
    report = payload.get("report") or {}
    cuts = report.get("cuts") or {}
    if isinstance(cuts.get("total"), int):
        out["cuts"] = cuts["total"]
    if isinstance(report.get("captions"), int):
        out["captions"] = report["captions"]
    if isinstance(payload.get("elapsed"), int):
        out["elapsed"] = payload["elapsed"]
    if payload.get("state") == "error":
        out["error"] = True
    return out


def push_status(payload):
    """Write the public status.json on the app repo's status branch.

    The branch is public, so only the sanitised copy is written; see
    public_status.
    """
    import base64
    import urllib.error
    import urllib.request
    token = os.environ.get("STATUS_TOKEN")
    if not token:
        return False
    if STATUS_NAME != "jantem-status.json":
        # a test run under another status name must never touch the status the
        # live page falls back to
        return False
    public = public_status(payload)
    api = f"https://api.github.com/repos/{APP_REPO}/contents/status.json"
    body = json.dumps(public, ensure_ascii=False, indent=1).encode()
    for attempt in range(3):
        sha = read_status()[1]
        data = {"message": f"status {payload.get('state', '')}",
                "content": base64.b64encode(body).decode(),
                "branch": STATUS_BRANCH}
        if sha:
            data["sha"] = sha
        req = urllib.request.Request(api, data=json.dumps(data).encode(),
                                     headers=_status_headers(token), method="PUT")
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                r.read()
            return True
        except urllib.error.HTTPError as exc:
            if exc.code in (409, 422) and attempt < 2:
                time.sleep(1.5)
                continue
            log(f"status push failed: {exc.code}")
            return False
        except Exception as exc:  # noqa: BLE001
            log(f"status push failed: {exc}")
            return False
    return False


def job_source():
    """Where this job came from.

    Only a file the watcher picked out of his inbox is a real job. Anything
    else is a test, and a test must not be able to reach the page he looks at,
    so it writes its own status file and leaves his alone.
    """
    path = os.environ.get("GITHUB_EVENT_PATH")
    try:
        with open(path, encoding="utf-8") as f:
            event = json.load(f)
    except Exception:  # noqa: BLE001
        return "test"
    inputs = event.get("inputs") if isinstance(event.get("inputs"), dict) else {}
    payload = event.get("client_payload")
    if not isinstance(payload, dict):
        payload = {}
    return str(inputs.get("source") or payload.get("source") or "test").lower()


def event_file_id():
    """The job's Drive file id, from the event payload.

    Not an env var: a step's env block is printed in the Actions log, and that
    log is public.
    """
    path = os.environ.get("GITHUB_EVENT_PATH")
    if not path or not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            event = json.load(f)
    except Exception:  # noqa: BLE001
        return None
    return ((event.get("inputs") or {}).get("file_id")
            or (event.get("client_payload") or {}).get("file_id"))


def event_options():
    """Options carried by the event itself (a test override).

    They ride in the event payload file, never in an env var: a step's env
    block is printed in the Actions log and that log is public, so a value
    there would publish whatever the user typed.
    """
    path = os.environ.get("GITHUB_EVENT_PATH")
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            event = json.load(f)
    except Exception:  # noqa: BLE001
        return {}
    raw = ((event.get("inputs") or {}).get("options")
           or (event.get("client_payload") or {}).get("options"))
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip().startswith("{"):
        try:
            return json.loads(raw)
        except ValueError:
            return {}
    return {}


def read_options(meta):
    """Options ride in the Drive file description as 'jantem:{...}'."""
    raw = (meta.get("description") or "").strip()
    if raw.startswith("jantem:"):
        try:
            return json.loads(raw[len("jantem:"):])
        except ValueError:
            return {}
    old = (meta.get("appProperties") or {}).get("jantem_options")
    if old:
        try:
            return json.loads(old)
        except ValueError:
            return {}
    return {}


def main():
    file_id = (event_file_id() or os.environ.get("FILE_ID")
               or (sys.argv[1] if len(sys.argv) > 1 else None))
    if not file_id:
        raise SystemExit("no file_id")
    inbox = os.environ["INBOX_FOLDER_ID"]
    outbox = os.environ["OUT_FOLDER_ID"]
    workdir = "/tmp/jantem-work"
    os.makedirs(workdir, exist_ok=True)
    d = drivelib.Drive()

    global STATUS_NAME
    source = job_source()
    if source != "inbox":
        # a test run keeps its status to itself: the file his page reads is
        # written only by a job that came from his inbox
        STATUS_NAME = "jantem-status-test.json"

    meta = d.get(file_id)
    name = meta.get("name", "video.mp4")
    # the Actions log of this repo is public: keep his file name, its stem and
    # the Drive id out of it
    util.private(name, os.path.splitext(name)[0], file_id)
    started = int(time.time())
    prev, _ = read_status()
    base = {"state": "processing", "stage": "download", "name": name,
            "source": source,
            "file_id": file_id, "started": started, "updated": started,
            "last": prev.get("last"), "history": prev.get("history") or []}

    def st(state, stage, **extra):
        base.update({"state": state, "stage": stage, "updated": int(time.time())})
        base.update(extra)
        push_status(base)
        try:
            d.put_text(STATUS_NAME, json.dumps(base, ensure_ascii=False), outbox)
        except Exception as exc:  # noqa: BLE001
            log(f"drive status failed: {exc}")

    src = os.path.join(workdir, "source.mp4")
    try:
        st("processing", "download")
        d.download(file_id, src, progress=lambda n: log(f"downloaded {n >> 20} MB"))
        st("processing", "process")
        opts = event_options()
        if not opts:
            opts = read_options(meta)
        if opts.get("vad") is False:
            os.environ["JANTEM_VAD"] = "0"
        if opts.get("reframe"):
            try:
                st("processing", "reframe")
                from . import reframe as rflib
                tracked = os.path.join(workdir, "reframed.mp4")
                rflib.reframe(src, tracked, os.path.join(workdir, "rfwork"))
                src = tracked
                st("processing", "process")
            except Exception as exc:  # noqa: BLE001
                log(f"reframe failed, keeping the original framing: {exc}")
        if opts.get("stabilise"):
            try:
                st("processing", "stabilise")
                from . import stabilise as stblib
                steady = os.path.join(workdir, "steady.mp4")
                src = stblib.apply(src, steady, os.path.join(workdir, "stabwork"))
                st("processing", "process")
            except Exception as exc:  # noqa: BLE001
                log(f"stabilise failed, keeping the original: {exc}")
        try:
            spd = float(opts.get("speed") or 1.0)
        except (TypeError, ValueError):
            spd = 1.0
        if abs(spd - 1.0) > 0.01:
            try:
                st("processing", "speed")
                from . import speed as splib
                fast = os.path.join(workdir, "speed.mp4")
                src = splib.apply(src, fast, spd)
                st("processing", "process")
            except Exception as exc:  # noqa: BLE001
                log(f"speed change failed, keeping the original: {exc}")
        if opts.get("ramp") is True:
            try:
                st("processing", "speed")
                from . import ramp as ramplib
                ramped = os.path.join(workdir, "ramp.mp4")
                src = ramplib.apply(src, ramped)
                st("processing", "process")
            except Exception as exc:  # noqa: BLE001
                log(f"speed ramp failed, keeping the original: {exc}")
        bg_mode = str(opts.get("bg") or "").strip()
        if bg_mode in ("blur", "pixel", "dark", "ink", "sand"):
            try:
                st("processing", "background")
                from . import bg as bglib
                replaced = os.path.join(workdir, "bg.mp4")
                bglib.replace(src, replaced, bg_mode, os.path.join(workdir, "bgwork"))
                src = replaced
                st("processing", "process")
            except Exception as exc:  # noqa: BLE001
                log(f"background replace failed, keeping the original: {exc}")
        if opts.get("popout") is True:
            try:
                st("processing", "background")
                from . import popout as polib
                popped = os.path.join(workdir, "popout.mp4")
                polib.apply(src, popped, os.path.join(workdir, "popwork"))
                src = popped
                st("processing", "process")
            except Exception as exc:  # noqa: BLE001
                log(f"pop out failed, keeping the original: {exc}")
        argv = ["--input", src, "--workdir", workdir,
                "--name", os.path.splitext(name)[0]]
        if opts.get("cut") is False:
            argv.append("--no-cut")
        if opts.get("flash") is True:
            argv.append("--flash")
        if opts.get("fillers") is True:
            argv.append("--fillers")
        if opts.get("audio_strength") in ("soft", "normal", "strong"):
            argv += ["--audio-strength", str(opts["audio_strength"])]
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
        if opts.get("format") in ("original", "vertical", "square"):
            argv += ["--format", str(opts["format"])]
        if opts.get("transition") in ("hard", "fade", "punch"):
            argv += ["--transition", str(opts["transition"])]
        if opts.get("quality") in ("normal", "high"):
            argv += ["--quality", str(opts["quality"])]
        if opts.get("cut_strength") in ("light", "normal", "strong"):
            argv += ["--cut-strength", str(opts["cut_strength"])]
        if isinstance(opts.get("speed"), (int, float)):
            argv += ["--speed", str(float(opts["speed"]))]
        util.private(opts.get("thumb_text"), opts.get("broll_q"))
        log(f"options: {opts}")
        if opts.get("mode", "short") == "short":
            parts = 1
            try:
                parts = max(1, min(6, int(opts.get("parts") or 1)))
            except (TypeError, ValueError):
                parts = 1
            total = probe(src)["duration"] or 0.0
            common = ["--input", src, "--workdir", workdir,
                    "--palette", str(opts.get("palette", "brand")),
                    "--audio-strength", str(opts.get("audio_strength", "normal")),
                    "--max-seconds", str(float(opts.get("max_seconds", 90)))]
            if opts.get("asr") in ("tiny", "base", "small", "medium", "large-v3"):
                common += ["--whisper", str(opts["asr"])]
            if opts.get("translate"):
                common.append("--translate")
            if opts.get("music"):
                common.append("--music")
            if opts.get("fillers"):
                common.append("--fillers")
            if opts.get("flash") is True:
                common.append("--flash")
            if opts.get("format") in ("vertical", "square", "original"):
                common += ["--format", str(opts["format"])]
            if opts.get("broll") is True:
                common.append("--broll")
            broll_q = str(opts.get("broll_q") or "").strip()
            if broll_q:
                common += ["--broll-q", broll_q[:80]]
            if opts.get("sfx") is True:
                common.append("--sfx")
            if opts.get("motion") is False:
                common.append("--no-motion")
            if opts.get("thumb_text"):
                common += ["--thumb-text", str(opts["thumb_text"])[:80]]
            if os.environ.get("JANTEM_RNNN"):
                common += ["--rnnn", os.environ["JANTEM_RNNN"]]
            stem = os.path.splitext(name)[0]
            span = float(opts.get("max_seconds", 90))
            produced = []
            quiet_parts = []
            for i in range(parts):
                tag = "" if parts == 1 else f" p{i + 1}"
                sargv = list(common) + ["--name", stem + tag]
                if parts > 1:
                    # the window comes from where the talking is, not from a
                    # fixed offset: a quiet opening must not become a silent short
                    sargv += ["--part-index", str(i), "--part-count", str(parts)]
                log(f"part {i + 1}/{parts}: {stem + tag}")
                code = shortpipe.main(sargv)
                if code != 0:
                    log(f"part {i + 1} exited {code}")
                    continue
                for cand in (f"{stem + tag} - short.mp4", f"{stem + tag} - cut.mp4"):
                    path = os.path.join(workdir, "out", cand)
                    if os.path.exists(path):
                        produced.append((tag, path))
                        break
                # a part whose window held no speech comes out with no captions:
                # that has to reach him as a reason, not as a silent video
                try:
                    with open(os.path.join(workdir, "out", "report.json"),
                              encoding="utf-8") as f:
                        if int(json.load(f).get("captions") or 0) == 0:
                            quiet_parts.append(tag.strip() or "1")
                except Exception:  # noqa: BLE001
                    pass
            if not produced:
                raise RuntimeError("render produced no video file")
        else:
            quiet_parts = []
            code = pipeline.main(argv)
        outdir = os.path.join(workdir, "out")
        with open(os.path.join(outdir, "report.json"), encoding="utf-8") as f:
            report = json.load(f)
        st("processing", "upload", report=report)
        stem = os.path.splitext(name)[0]
        if opts.get("mode", "short") == "short":
            uploads = produced
        else:
            uploads = [("", os.path.join(outdir, f"{stem} - cut.mp4"))]
        files = []
        up = None
        for tag, path in uploads:
            label = f"{stem}{tag} - cut.mp4"
            # keep the photo credit with the finished file, not only in the log
            desc = "Edited by the app"
            broll_credit = (report.get("broll") or {}).get("credit")
            if broll_credit:
                desc = (desc + " · " + broll_credit)[:900]
            up = d.upload(path, outbox, name=label, mime="video/mp4",
                          description=desc)
            files.append({"kind": "video", "id": up.get("id"), "name": label})
        thumb = None
        for cand in (f"{stem} - thumb.jpg", f"{stem} - ثمبنيل.jpg"):
            if os.path.exists(os.path.join(outdir, cand)):
                thumb = os.path.join(outdir, cand)
                break
        if thumb:
            t = d.upload(thumb, outbox, name=f"{stem} - thumb.jpg", mime="image/jpeg")
            files.append({"kind": "thumb", "id": t.get("id"), "name": f"{stem} - thumb.jpg"})
        # proof stills out of the finished file: a few small frames so the
        # render can be looked at without pulling the video down
        is_short = opts.get("mode", "short") == "short"
        budget = 6
        for tag, path in uploads:
            if budget <= 0:
                break
            try:
                for label, at, jpg in prooflib.stills(path, workdir, stem,
                                                     is_short=is_short)[:budget]:
                    pname = f"{stem}{tag} - proof {label}.jpg"
                    p = d.upload(jpg, outbox, name=pname, mime="image/jpeg")
                    files.append({"kind": "proof", "id": p.get("id"),
                                  "name": pname, "at": at})
                    budget -= 1
            except Exception as exc:  # noqa: BLE001
                log(f"proof stills failed: {exc}")
        d.set_app_properties(file_id, {"jantem_state": "done",
                                       "jantem_out": str((up or {}).get("id"))})
        if quiet_parts:
            warn = "no_captions"
        elif not report.get("asr_ok", True):
            warn = "no_transcript"
        elif (opts.get("mode", "short") == "short" and int(opts.get("parts") or 1) == 1
              and float((report.get("source") or {}).get("duration") or 0) > 300):
            # a long upload is fine, but he should know the short is a slice of it
            warn = "long_video"
        elif int(report.get("dropped") or 0) >= 5:
            # whisper was unsure about whole stretches: the captions are still
            # drawn, but he should know they are rough rather than trust them
            warn = "shaky_transcript"
        else:
            warn = None
        elapsed = int(time.time()) - started
        entry = {"name": name, "file_id": file_id, "files": files,
                 "finished": int(time.time()), "elapsed": elapsed,
                 "cuts": report.get("cuts"), "captions": report.get("captions"),
                 "frame": report.get("frame"), "options": report.get("options"),
                 "broll": report.get("broll"), "sfx": report.get("sfx"),
                 "quiet_parts": quiet_parts if opts.get("mode", "short") == "short" else [],
                 "language": report.get("language")}
        history = [entry] + [h for h in (base.get("history") or [])][:HISTORY_MAX - 1]
        st("done", "done", files=files, report=report, warning=warn,
           finished=int(time.time()), elapsed=elapsed, last=entry, history=history)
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
