"""Local progress reporting without prompts, responses or credentials."""

import sys
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime

_stage_observer = ContextVar("lecture_video_stage_observer", default=None)


@contextmanager
def observe_stages(observer):
    token = _stage_observer.set(observer)
    try:
        yield
    finally:
        _stage_observer.reset(token)


def report_stage(message):
    observer = _stage_observer.get()
    if observer is not None:
        observer(message)


def report(message):
    print(
        f"[{datetime.now().astimezone().isoformat(timespec='seconds')}] {message}",
        file=sys.stderr,
        flush=True,
    )


@contextmanager
def activity(label, interval=30):
    start = time.monotonic()
    done = threading.Event()

    def heartbeat():
        while not done.wait(interval):
            report(f"{label}: waiting ({time.monotonic() - start:.0f}s elapsed)")

    report(f"{label}: started")
    worker = threading.Thread(target=heartbeat, daemon=True)
    worker.start()
    try:
        yield
    except BaseException:
        report(f"{label}: interrupted or failed ({time.monotonic() - start:.0f}s)")
        raise
    else:
        report(f"{label}: finished ({time.monotonic() - start:.0f}s)")
    finally:
        done.set()
        worker.join(timeout=1)
