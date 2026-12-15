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
from . import job as joblib
from .util import log
from .watch import pending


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
        return 0
    f = todo[0]
    fid = f["id"]
    name = f.get("name", "video.mp4")
    log(f"poll: picked up {fid} ({name}), {len(todo)} waiting")
    try:
        d.set_app_properties(fid, {"jantem_state": "queued"})
    except Exception as exc:  # noqa: BLE001
        log(f"poll: could not mark queued: {exc}")
    os.environ["FILE_ID"] = fid
    try:
        os.environ["JANTEM_OPTIONS"] = json.dumps(
            joblib.read_options(f), ensure_ascii=False)
    except Exception:  # noqa: BLE001
        os.environ["JANTEM_OPTIONS"] = "{}"
    try:
        code = joblib.main()
        log(f"poll: job finished (exit {code})")
        return code or 0
    except Exception as exc:  # noqa: BLE001
        log(f"poll: job crashed: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
