"""One poll pass, as a safety net for the long-lived watcher.

The long-lived watcher is the primary trigger, but if it dies the queue stalls
silently. This module does a single pass and exits, so a scheduled workflow can
run it every 15 minutes as a second path: if a file is waiting, this picks it up
and processes it in-process (no dispatch, no token needed).

It shares the `jantem-process` concurrency group with the worker, so it can
never run at the same time as a process.yml job.
"""
import json
import os
import sys

from . import drive as drivelib
from .util import log, ref
from .watch import dispatch, fail_status, pending, SKIP_IDS, MAX_BYTES


def main():
    try:
        d = drivelib.Drive()
    except Exception as exc:  # noqa: BLE001
        log(f"poll: cannot open drive: {exc}")
        return 1
    try:
        todo = pending(d)
    except Exception as exc:  # noqa: BLE001
        log(f"poll: listing the inbox failed: {exc}")
        return 1
    if not todo:
        log("poll: nothing waiting")
        try:
            raw = d.list_folder(os.environ["INBOX_FOLDER_ID"], page_size=100)
            log(f"poll: debug folder={os.environ.get('INBOX_FOLDER_ID','')[:6]}... files={len(raw)}")
            for f in raw:
                log("poll: debug file " + str({
                    "id": f.get("id"), "mime": f.get("mimeType"), "size": f.get("size"),
                    "state": (f.get("appProperties") or {}).get("jantem_state"),
                    "props": f.get("appProperties"), "name": (f.get("name") or "")[:24]}))
            log(f"poll: debug skip={sorted(SKIP_IDS)} max={MAX_BYTES}")
        except Exception as exc:  # noqa: BLE001
            log(f"poll: debug listing failed: {exc}")
        return 0
    f = todo[0]
    fid = f["id"]
    name = f.get("name", "video.mp4")
    log(f"poll: picked up {ref(fid)}, {len(todo)} waiting")
    try:
        d.set_app_properties(fid, {"jantem_state": "queued"})
    except Exception as exc:  # noqa: BLE001
        log(f"poll: could not mark queued: {exc}")
    # prefer a worker run: it gets its own machine and its own timeout, and the
    # in-process path is the one that has hung before
    if dispatch(fid):
        log("poll: dispatched a worker")
        return 0
    log("poll: dispatch failed; marking the video as failed so it is visible")
    fail_status(d, fid, name, "the app could not start a worker for this video")
    return 1


if __name__ == "__main__":
    sys.exit(main())
