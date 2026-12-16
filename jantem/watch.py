"""Jantem watcher: one long-lived runner that processes the inbox as it fills.

GitHub throttles `schedule` crons hard (a 5-minute cron on a free repo really
fires every 1-2 hours), so a short poll cannot be the trigger. Instead one run
stays alive for ~5.4 hours, checks the inbox every 20 seconds, processes what
it finds, and re-arms itself before the 6-hour job ceiling.
"""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

from . import drive as drivelib
from . import job as joblib
from .util import log

POLL_SECONDS = int(os.environ.get("JANTEM_POLL_SECONDS", "20"))
MAX_HOURS = float(os.environ.get("JANTEM_MAX_HOURS", "5.4"))
# a file marked queued this recently is assumed to be picked up already;
# older than this it is treated as abandoned and retried
STALE_QUEUE_SECONDS = int(os.environ.get("JANTEM_STALE_QUEUE_SECONDS", "900"))
REPO = os.environ.get("ENGINE_REPO", "baselcafka/jantem-engine")
WORKFLOW = os.environ.get("WATCH_WORKFLOW", "watch.yml")
PROCESS_WORKFLOW = os.environ.get("PROCESS_WORKFLOW", "process.yml")
VIDEO = "video/"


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


def dispatch(fid):
    """Start a fresh worker run so every job executes the latest engine code."""
    body = json.dumps({"ref": "main", "inputs": {"file_id": fid}}).encode()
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
                log(f"dispatched worker for {fid}: {r.status} (token {i + 1})")
                return r.status in (201, 204)
        except urllib.error.HTTPError as exc:
            log(f"dispatch with token {i + 1} failed: {exc.code} {exc.read()[:200]!r}")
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
                log(f"worker finished {fid}: {state} after {waited}s")
                return state
        except Exception as exc:  # noqa: BLE001
            log(f"poll failed: {exc}")
        if waited % 300 == 0:
            log(f"still waiting on {fid} ({waited}s)")
    log(f"gave up waiting on {fid} after {waited}s")
    return None


def pending(d):
    files = d.list_folder(os.environ["INBOX_FOLDER_ID"], page_size=100)
    out = []
    for f in files:
        if not (f.get("mimeType") or "").startswith(VIDEO):
            continue
        state = (f.get("appProperties") or {}).get("jantem_state")
        if state in ("done", "error"):
            continue
        if state == "queued":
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
        log(f"wrote failure status for {fid}: {reason}")
    except Exception as exc:  # noqa: BLE001
        log(f"could not write failure status: {exc}")
    try:
        d.set_app_properties(fid, {"jantem_state": "error"})
    except Exception as exc:  # noqa: BLE001
        log(f"could not mark the file failed: {exc}")


def run_inprocess(d, fid, name, opts, timeout=None):
    """Run the job in a child process with a hard timeout.

    A child process can be killed; the old in-process call could hang forever and
    leave the status on 'processing' with nothing to see.
    """
    if timeout is None:
        timeout = int(os.environ.get("JANTEM_JOB_TIMEOUT", "1500"))
    env = os.environ.copy()
    env["FILE_ID"] = fid
    env["JANTEM_OPTIONS"] = json.dumps(opts or {}, ensure_ascii=False)
    log(f"running the job in-process with a {timeout}s timeout")
    try:
        p = subprocess.run([sys.executable, "-m", "jantem.job"], env=env,
                           timeout=timeout)
        code = p.returncode
    except subprocess.TimeoutExpired:
        log(f"job for {fid} hit the {timeout}s timeout; marking it failed")
        fail_status(d, fid, name, f"the job ran past {timeout // 60} minutes and was stopped")
        return "timeout"
    except Exception as exc:  # noqa: BLE001
        log(f"job for {fid} could not start: {exc}")
        fail_status(d, fid, name, f"the job could not start: {exc}")
        return "error"
    if code != 0:
        log(f"job for {fid} exited {code}")
        fail_status(d, fid, name, f"the job stopped with exit code {code}")
        return code
    return 0

def main():
    started = time.time()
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
                log(f"picked up {fid} ({name})")
                d.set_app_properties(fid, {"jantem_state": "queued"})
                if dispatch(fid):
                    # do not block on the worker: process.yml has its own
                    # concurrency group, so dispatching the next file is safe and
                    # one slow job can never wedge the watcher
                    log("dispatched; back to watching")
                    continue
                log("falling back to an in-process run")
                try:
                    opts = joblib.read_options(f)
                except Exception:  # noqa: BLE001
                    opts = {}
                code = run_inprocess(d, fid, name, opts)
                log(f"in-process job finished ({code}), back to watching")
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
