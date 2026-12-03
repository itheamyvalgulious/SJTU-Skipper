from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from core.streams import MediaBufferLimiter


@pytest.mark.parametrize("cancel", [False, True])
def test_blocked_reader_resumes_on_release_or_close(monkeypatch, cancel: bool) -> None:
    limiter = MediaBufferLimiter("audio", limit=5.0)
    assert limiter.wait(5.0)
    waiting = threading.Event()
    wait = limiter._lock.wait

    def observe_wait(timeout: float):
        waiting.set()
        return wait(timeout)

    monkeypatch.setattr(limiter._lock, "wait", observe_wait)
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(limiter.wait, 10.0)
        try:
            assert waiting.wait(2)
            if cancel:
                limiter.close()
            else:
                limiter.release(5.0)
            assert result.result(timeout=2) is not cancel
        finally:
            limiter.close()
