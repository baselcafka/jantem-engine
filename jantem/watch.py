"""Jantem watcher: one long-lived runner that processes the inbox as it fills.

GitHub throttles `schedule` crons hard (a 5-minute cron on a free repo really
fires every 1-2 hours), so a short poll cannot be the trigger. Instead one run
stays alive for ~5.4 hours, checks the inbox every 20 seconds, processes what
it finds, and re-arms itself before the 6-hour job ceiling.
"""
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request

from . import drive as drivelib
from . import job as joblib
from .util import log, ref

POLL_SECONDS = int(os.environ.get("JANTEM_POLL_SECONDS", "20"))
MAX_HOURS = float(os.environ.get("JANTEM_MAX_HOURS", "5.4"))
# a file marked queued this recently is assumed to be picked up already;
# older than this it is treated as abandoned and retried
STALE_QUEUE_SECONDS = int(os.environ.get("JANTEM_STALE_QUEUE_SECONDS", "900"))
# how many times one file may be handed to a worker before it is left alone
MAX_TRIES = int(os.environ.get("JANTEM_MAX_TRIES", "3"))
# Public repos run on GitHub-hosted runners for free, so a long job costs him
# nothing in minutes. This is a sanity ceiling, not a budget: his own phone
# footage is several hundred megabytes and has to go through.
MAX_BYTES = int(float(os.environ.get("JANTEM_MAX_MB", "2048")) * 1024 * 1024)
REPO = os.environ.get("ENGINE_REPO", "baselcafka/jantem-engine")
WORKFLOW = os.environ.get("WATCH_WORKFLOW", "watch.yml")
PROCESS_WORKFLOW = os.environ.get("PROCESS_WORKFLOW", "process.yml")
VIDEO = "video/"
# Ids the watcher must never dispatch, kept on our side so nothing has to be
# written on his file. A leftover test upload in his inbox would otherwise be
# processed on every poll and burn his free minutes.
SKIP_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "skip_ids.json")


def skip_ids():
    try:
        with open(SKIP_FILE, encoding="utf-8") as f:
            return set(str(i) for i in (json.load(f).get("ids") or []))
    except Exception:  # noqa: BLE001
        return set()


def rearm():
    """Start the next watcher run so the queue never sleeps."""
    token = os.environ.get("WATCH_TOKEN") or os.environ.get("STATUS_TOKEN")
    if not token:
        log("no token to re-arm with")
        return False
    body = json.dumps({"ref": "main"}).encode()
    req = urllib.request.Request(
        f"https://api.github.com/repos/{REPO}/actions/workflows/{WORKFLOW}/dispatches",
        data=body, method="POST",
        headers={"Authorization": f"Bearer {token}",
                 "Accept": "application/vnd.github+json",
                 "User-Agent": "jantem", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            log(f"re-armed next watcher: {r.status}")
            return True
    except urllib.error.HTTPError as exc:
        log(f"re-arm failed: {exc.code} {exc.read()[:200]!r}")
    except Exception as exc:  # noqa: BLE001
        log(f"re-arm failed: {exc}")
    return False


def _age_seconds(stamp):
    if not stamp:
        return None
    try:
        import calendar
        return time.time() - calendar.timegm(time.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S"))
    except Exception:  # noqa: BLE001
        return None


DISPATCH_ERROR = ""


def dispatch(fid):
    """Start a fresh worker run so every job executes the latest engine code."""
    # source=inbox is what marks a real job: the worker writes the status his
    # page reads only for these, so a manual test dispatch cannot reach it
    ref_name = os.environ.get("JANTEM_DISPATCH_REF", "main")
    body = json.dumps({"ref": ref_name, "inputs": {"file_id": fid,
                                                   "source": "inbox"}}).encode()
    tokens = [t for t in (os.environ.get("WATCH_TOKEN"),
                          os.environ.get("STATUS_TOKEN")) if t]
    if not tokens:
        log("dispatch: no token available")
        return False
    for i, token in enumerate(tokens):
        req = urllib.request.Request(
            f"https://api.github.com/repos/{REPO}/actions/workflows/{PROCESS_WORKFLOW}/dispatches",
            data=body, method="POST",
            headers={"Authorization": f"Bearer {token}",
                     "Accept": "application/vnd.github+json",
                     "User-Agent": "jantem", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                log(f"dispatched a worker for {ref(fid)}: {r.status} (token {i + 1})")
                return r.status in (201, 204)
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:200]
            log(f"dispatch with token {i + 1} failed: {exc.code} {detail!r}")
            global DISPATCH_ERROR
            DISPATCH_ERROR = f"HTTP {exc.code}: {detail.decode('utf-8', 'replace')[:120]}"
        except Exception as exc:  # noqa: BLE001
            log(f"dispatch with token {i + 1} failed: {exc}")
    return False


def wait_for(d, fid):
    """Block until the worker marks the file done or error."""
    waited = 0
    while waited < JOB_TIMEOUT:
        time.sleep(15)
        waited += 15
        try:
            f = d.get(fid)
            state = (f.get("appProperties") or {}).get("jantem_state")
            if state in ("done", "error"):
                log(f"worker finished {ref(fid)}: {state} after {waited}s")
                return state
        except Exception as exc:  # noqa: BLE001
            log(f"poll failed: {exc}")
        if waited % 300 == 0:
            log(f"still waiting on {ref(fid)} ({waited}s)")
    log(f"gave up waiting on {ref(fid)} after {waited}s")
    return None


SKIP_IDS = skip_ids()


def pending(d):
    files = d.list_folder(os.environ["INBOX_FOLDER_ID"], page_size=100)
    out = []
    for f in files:
        if not (f.get("mimeType") or "").startswith(VIDEO):
            continue
        state = (f.get("appProperties") or {}).get("jantem_state")
        if state in ("done", "error"):
            continue
        if f.get("id") in SKIP_IDS:
            continue
        size = int(f.get("size") or 0)
        if size > MAX_BYTES:
            # a long upload would eat a big slice of his free minutes in one job,
            # and he has no card to buy more. Mark it and leave it alone, with a
            # reason he can read, rather than let the queue pick it up.
            if state != "skipped":
                try:
                    d.set_app_properties(f["id"], {
                        "jantem_state": "skipped",
                        "jantem_reason": f"too large: {size // (1024 * 1024)} MB, "
                                         f"the ceiling is {MAX_BYTES // (1024 * 1024)} MB"})
                    log(f"skipped {ref(f['id'])}: over the size cap")
                except Exception as exc:  # noqa: BLE001
                    log(f"could not mark the oversized file: {exc}")
            continue
        if state == "queued":
            # a file we already handed to a worker is not picked again until it
            # has been sitting queued for a long time. The stamp lives in the
            # file's own properties, so a restarted watcher still sees it.
            tries = (f.get("appProperties") or {}).get("jantem_n") or "0"
            try:
                if int(tries) >= MAX_TRIES:
                    # it has been handed to a worker this many times already:
                    # stop it blocking the queue behind it
                    continue
            except ValueError:
                pass
            stamp = (f.get("appProperties") or {}).get("jantem_q")
            try:
                waited = time.time() - float(stamp)
            except (TypeError, ValueError):
                waited = None
            if waited is not None and waited < STALE_QUEUE_SECONDS:
                continue
            if waited is None:
                age = _age_seconds(f.get("modifiedTime"))
                if age is not None and age < STALE_QUEUE_SECONDS:
                    continue
        out.append(f)
    return out



def fail_status(d, fid, name, reason):
    """Make a stuck or failed job visible instead of leaving it 'processing'."""
    payload = {"state": "error", "stage": "error", "name": name,
               "file_id": fid, "updated": int(time.time()),
               "error": reason, "message": reason,
               "history": []}
    try:
        d.put_text("jantem-status.json", json.dumps(payload, ensure_ascii=False),
                   os.environ["OUT_FOLDER_ID"])
        log(f"wrote failure status for {ref(fid)}: {reason}")
    except Exception as exc:  # noqa: BLE001
        log(f"could not write failure status: {exc}")
    try:
        d.set_app_properties(fid, {"jantem_state": "error"})
    except Exception as exc:  # noqa: BLE001
        log(f"could not mark the file failed: {exc}")


def _watchdog(max_seconds):
    """Hard stop: a blocked network call must not keep a runner alive and hold
    the queue. If the loop has not handed over by then, exit and re-arm."""
    def run():
        time.sleep(max_seconds)
        log("watchdog: the loop did not hand over in time, exiting so the next watcher can start")
        try:
            rearm()
        finally:
            os._exit(0)
    t = threading.Thread(target=run, daemon=True)
    t.start()


def main():
    started = time.time()
    wd = os.environ.get("JANTEM_WATCHDOG_SECONDS")
    _watchdog(int(wd) if wd else int((MAX_HOURS + 0.25) * 3600))
    log(f"watcher up: poll={POLL_SECONDS}s max={MAX_HOURS}h")
    idle = 0
    polls = 0
    while True:
        polls += 1
        elapsed_h = (time.time() - started) / 3600.0
        if elapsed_h >= MAX_HOURS:
            log(f"watcher handing over after {elapsed_h:.2f}h")
            rearm()
            return 0
        try:
            d = drivelib.Drive()
            todo = pending(d)
            if todo:
                f = todo[0]
                fid = f["id"]
                name = f.get("name", "video.mp4")
                log(f"picked up {ref(fid)}")
                tries = (f.get("appProperties") or {}).get("jantem_n") or "0"
                try:
                    tries = str(int(tries) + 1)
                except ValueError:
                    tries = "1"
                d.set_app_properties(fid, {"jantem_state": "queued",
                                           "jantem_q": str(int(time.time())),
                                           "jantem_n": tries})
                if dispatch(fid):
                    # do not block on the worker: process.yml has its own
                    # concurrency group, so dispatching the next file is safe and
                    # one slow job can never wedge the watcher
                    log("dispatched; back to watching")
                    continue
                # no in-process fallback: running the job inside the watcher
                # has hung before and left the status on "processing" forever.
                # A job that cannot be started fails loudly instead.
                log(f"could not dispatch a worker for {ref(fid)}")
                fail_status(d, fid, name,
                            "the app could not start a worker for this video")
                continue
            idle += 1
            # heartbeat: every poll says it ran, so a silent stall is visible
            log(f"poll #{polls} ok, 0 waiting, {elapsed_h:.2f}h, idle {idle}")
        except Exception as exc:  # noqa: BLE001
            log(f"poll #{polls} FAILED: {type(exc).__name__}: {exc}")
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    import sys
    sys.exit(main())
