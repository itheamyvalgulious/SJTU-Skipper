from __future__ import annotations

import http.server
import logging
import os
import re
import secrets
import tempfile
import threading
from pathlib import Path

import httpx2

from .remote_url import friendly_remote_media_error

BLOCK_SIZE = 8 * 1024 * 1024
IO_SIZE = 64 * 1024


class MediaCache:
    def __init__(self, downloader, url, path, stop_event, progress):
        self.downloader = downloader
        self.url = url
        self.path = Path(path)
        self.published = False
        self.stop_event = stop_event
        self.progress = progress
        self.condition = threading.Condition()
        self.complete = set()
        self.active = set()
        self.demand = []
        self.total = 0
        self.sequential_end = 0
        self.prefetch = False
        self.ranged = False
        self.validator = None
        self.error = ""
        self.closed = False
        self.close_lock = threading.Lock()
        self.done = threading.Event()
        self.workers = []
        self.server = None
        self.server_thread = None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fd, name = tempfile.mkstemp(
            prefix=self.path.name + ".", suffix=".part", dir=self.path.parent
        )
        self.part = Path(name)

    def cancelled(self):
        return self.closed or (self.stop_event is not None and self.stop_event.is_set())

    def check(self):
        if self.cancelled():
            raise OSError("cancelled")
        if self.error:
            raise OSError(self.error)

    def start(self):
        try:
            self.check()
            try:
                with (
                    self.downloader._make_client() as client,
                    client.stream(
                        "GET", self.url, headers={"Range": "bytes=0-0"}
                    ) as response,
                ):
                    response.raise_for_status()
                    content_type = (
                        (response.headers.get("content-type") or "")
                        .split(";", 1)[0]
                        .strip()
                        .lower()
                    )
                    if content_type in {"text/html", "application/xhtml+xml"}:
                        raise OSError(
                            friendly_remote_media_error(
                                "该远程 URL 返回的是网页内容而非视频文件",
                                content_type,
                                self.url,
                            )
                        )
                    self.validator = response.headers.get(
                        "etag"
                    ) or response.headers.get("last-modified")
                    if response.status_code == 206:
                        match = re.fullmatch(
                            r"bytes 0-0/(\d+)",
                            response.headers.get("content-range", ""),
                        )
                        if (
                            not match
                            or not int(match[1])
                            or sum(map(len, response.iter_bytes())) != 1
                        ):
                            raise OSError(
                                friendly_remote_media_error(
                                    "远程视频不支持有效的分段读取",
                                    "Invalid range probe",
                                    self.url,
                                )
                            )
                        self.total = int(match[1])
                        self.ranged = True
                    elif response.status_code == 200:
                        length = response.headers.get("content-length")
                        if length is not None:
                            if not length.isdecimal() or not int(length):
                                raise OSError(
                                    friendly_remote_media_error(
                                        "远程视频文件大小无效",
                                        "Invalid media length",
                                        self.url,
                                    )
                                )
                            self.total = int(length)
                    else:
                        raise OSError(
                            friendly_remote_media_error(
                                "远程视频返回异常响应",
                                f"HTTP {response.status_code}",
                                self.url,
                            )
                        )
            except httpx2.HTTPStatusError as exc:
                raise OSError(
                    friendly_remote_media_error(
                        f"远程视频请求失败（HTTP {exc.response.status_code}）",
                        url=self.url,
                    )
                ) from exc
            except httpx2.HTTPError as exc:
                raise OSError(
                    friendly_remote_media_error(
                        "无法连接远程视频地址",
                        str(exc),
                        self.url,
                    )
                ) from exc
            self.check()
            self.progress.total = self.total
            if self.ranged:
                self.downloader.acquire_connection(self, True)
                try:
                    with self.downloader._make_client() as client:
                        self.fetch(0, client)
                finally:
                    self.downloader.release_connection()
            target = self.range_worker if self.ranged else self.stream_worker
            count = 1
            if self.ranged:
                remaining = (self.total - 1) // BLOCK_SIZE
                count = min(remaining, self.downloader._connections)
                if not count:
                    self.finish()
            self.workers = [
                threading.Thread(target=target, name="media-cache", daemon=True)
                for _ in range(count)
            ]
            for worker in self.workers:
                worker.start()
            if not self.total:
                self.done.wait()
                self.check()
                return str(self.path)
            self.serve()
            return self.input_url
        except Exception as exc:
            self.fail(exc)
            self.close()
            raise

    def fail(self, exc):
        with self.condition:
            if self.done.is_set():
                return
            self.error = str(exc) or type(exc).__name__
            self.condition.notify_all()
            self.done.set()

    def _write(self, data, offset):
        view = memoryview(data)
        while view:
            self.check()
            written = os.pwrite(self.fd, view, offset)
            if not written:
                raise OSError("Cannot write the media cache")
            offset += written
            view = view[written:]

    def fetch(self, index, client):
        start = index * BLOCK_SIZE
        end = min(self.total, start + BLOCK_SIZE) - 1
        headers = {"Range": f"bytes={start}-{end}"}
        if self.validator:
            headers["If-Range"] = self.validator
        for attempt in range(4):
            self.check()
            try:
                with client.stream("GET", self.url, headers=headers) as response:
                    expected = f"bytes {start}-{end}/{self.total}"
                    if (
                        response.status_code != 206
                        or response.headers.get("content-range") != expected
                    ):
                        raise OSError("Source range or resource changed")
                    validator = response.headers.get("etag") or response.headers.get(
                        "last-modified"
                    )
                    if self.validator and validator != self.validator:
                        raise OSError("Source resource changed")
                    # Readers cannot see this block until the full range is valid.
                    offset = start
                    for data in response.iter_bytes(IO_SIZE):
                        if offset + len(data) > end + 1:
                            raise OSError("Oversized range response")
                        self._write(data, offset)
                        offset += len(data)
                    if offset != end + 1:
                        raise OSError("Truncated range response")
                break
            except Exception:
                if attempt == 3 or self.cancelled() or self.error:
                    raise
        self.progress.add(end - start + 1)
        with self.condition:
            self.check()
            self.complete.add(index)
            self.active.discard(index)
            self.condition.notify_all()

    def finish(self):
        with self.condition:
            if self.done.is_set():
                return
            self.check()
            if not self.total or os.fstat(self.fd).st_size != self.total:
                raise OSError("Incomplete media cache")
            os.replace(self.part, self.path)
            self.published = True
            self.done.set()
            self.condition.notify_all()
        self.progress.finish()

    def _next_available(self, candidates):
        return next(
            (i for i in candidates if i not in self.complete and i not in self.active),
            None,
        )

    def range_worker(self):
        # One client per worker: its connection pool keeps a single keep-alive
        # connection for every block this thread fetches.
        count = (self.total + BLOCK_SIZE - 1) // BLOCK_SIZE
        client = None
        try:
            client = self.downloader._make_client()
            while True:
                with self.condition:
                    if self.done.is_set():
                        return
                    self.check()
                    if len(self.complete) == count:
                        break
                    index = self._next_available(self.demand)
                    demanded = index is not None
                    if index is None:
                        index = self._next_available(range(count))
                        if index is None:
                            self.condition.wait(0.1)
                            continue
                    else:
                        self.demand.remove(index)
                    self.active.add(index)
                self.downloader.acquire_connection(self, demanded)
                try:
                    with self.condition:
                        urgent = None if demanded else self._next_available(self.demand)
                        if urgent is not None:
                            self.active.discard(index)
                            index = urgent
                            self.active.add(index)
                            self.demand.remove(index)
                    self.fetch(index, client)
                finally:
                    self.downloader.release_connection()
            self.finish()
        except Exception as exc:  # noqa: BLE001 - Notify all waiting readers of worker failure.
            self.fail(exc)
        finally:
            if client is not None:
                client.close()

    def stream_worker(self):
        acquired = False
        try:
            self.downloader.acquire_connection(self, False)
            acquired = True
            with (
                self.downloader._make_client() as client,
                client.stream("GET", self.url) as response,
            ):
                response.raise_for_status()
                if response.status_code != 200:
                    raise OSError("Expected a complete media response")
                validator = response.headers.get("etag") or response.headers.get(
                    "last-modified"
                )
                if self.validator and validator != self.validator:
                    raise OSError("Source resource changed")
                for data in response.iter_bytes(IO_SIZE):
                    self.check()
                    if self.total and self.sequential_end + len(data) > self.total:
                        raise OSError("Oversized media response")
                    self._write(data, self.sequential_end)
                    with self.condition:
                        self.sequential_end += len(data)
                        self.condition.notify_all()
                    self.progress.add(len(data))
            if self.total and self.sequential_end != self.total:
                raise OSError("Truncated media response")
            self.total = self.sequential_end
            self.finish()
        except Exception as exc:  # noqa: BLE001 - Notify all waiting readers of worker failure.
            self.fail(exc)
        finally:
            if acquired:
                self.downloader.release_connection()

    def read(self, offset, size):
        with self.condition:
            while True:
                self.check()
                if offset < 0 or size < 0 or (self.total and offset >= self.total):
                    raise OSError("Invalid media read")
                if not size:
                    return b""
                if self.total:
                    size = min(size, self.total - offset)
                if self.ranged:
                    index = offset // BLOCK_SIZE
                    if index in self.complete:
                        size = min(size, BLOCK_SIZE - offset % BLOCK_SIZE)
                        break
                    if index not in self.demand:
                        self.demand.insert(0, index)
                        self.condition.notify_all()
                elif self.sequential_end > offset:
                    size = min(size, self.sequential_end - offset)
                    break
                self.condition.wait(0.1)
            data = os.pread(self.fd, size, offset)
        if len(data) != size:
            raise OSError("Incomplete cached range")
        return data

    def serve(self):
        cache = self
        token = "/" + secrets.token_urlsafe(24)

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):
                pass

            def do_HEAD(self):
                self.respond(False)

            def do_GET(self):
                self.respond(True)

            def respond(self, body):
                if self.path != token:
                    self.send_error(404)
                    return
                start, end = 0, cache.total - 1
                value = self.headers.get("Range")
                if value:
                    match = re.fullmatch(r"bytes=(\d*)-(\d*)", value)
                    if not match or not any(match.groups()):
                        self.send_error(416)
                        return
                    if match[1]:
                        start = int(match[1])
                        end = min(end, int(match[2])) if match[2] else end
                    else:
                        start = max(0, cache.total - int(match[2]))
                    if start > end:
                        self.send_error(416)
                        return
                try:
                    first = (
                        cache.read(start, min(IO_SIZE, end - start + 1))
                        if body
                        else b""
                    )
                except OSError:
                    self.send_error(503)
                    return
                self.send_response(206 if value else 200)
                self.send_header("Content-Length", str(end - start + 1))
                self.send_header("Accept-Ranges", "bytes")
                if value:
                    self.send_header(
                        "Content-Range", f"bytes {start}-{end}/{cache.total}"
                    )
                self.end_headers()
                if not body:
                    return
                try:
                    while start <= end:
                        data = first or cache.read(start, min(IO_SIZE, end - start + 1))
                        first = b""
                        self.wfile.write(data)
                        start += len(data)
                except OSError as exc:
                    logging.getLogger(__name__).debug(
                        "Cache response interrupted: %s", exc
                    )
                    self.close_connection = True

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.input_url = f"http://127.0.0.1:{self.server.server_port}{token}"
        self.server_thread = threading.Thread(
            target=self.server.serve_forever, name="media-http", daemon=True
        )
        self.server_thread.start()

    def close(self):
        with self.close_lock:
            with self.condition:
                self.closed = True
                self.condition.notify_all()
            for worker in self.workers:
                if (
                    worker.ident is not None
                    and worker is not threading.current_thread()
                ):
                    worker.join()
            if self.server:
                if self.server_thread is not None and self.server_thread.is_alive():
                    self.server.shutdown()
                    self.server_thread.join()
                self.server.server_close()
                self.server = None
            with self.condition:
                if self.fd >= 0:
                    os.close(self.fd)
                    self.fd = -1
            self.part.unlink(missing_ok=True)
            self.done.set()
