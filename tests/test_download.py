from __future__ import annotations

import http.server
import threading
from pathlib import Path

import pytest

from plugins.input.download import MediaDownloader


class _Handler(http.server.BaseHTTPRequestHandler):
    payload = b"0123456789" * 1024
    parallel: threading.Barrier | None = None

    def do_GET(self) -> None:  # noqa: N802 - stdlib naming
        if self.path == "/missing.mp4":
            self.send_response(500)
            self.end_headers()
            return
        header = self.headers.get("Range")
        if self.path == "/sequential":
            header = None
        if header and header.startswith("bytes="):
            start_text, _, end_text = header[6:].partition("-")
            start = int(start_text or 0)
            end = int(end_text) if end_text else len(self.payload) - 1
            end = min(end, len(self.payload) - 1)
            if self.path == "/parallel" and start and self.parallel is not None:
                self.parallel.wait(timeout=2)
            body = self.payload[start : end + 1]
            self.send_response(206)
            self.send_header("Content-Type", "video/mp4")
            self.send_header(
                "Content-Range", f"bytes {start}-{end}/{len(self.payload)}"
            )
            self.send_header("Content-Length", str(len(body)))
            if self.path == "/changed":
                self.send_header(
                    "ETag", '"first"' if header == "bytes=0-0" else '"second"'
                )
            self.end_headers()
            if self.path == "/truncated" and header != "bytes=0-0":
                self.wfile.write(body[: max(1, len(body) // 2)])
                self.close_connection = True
                return
            self.wfile.write(body)
            return
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Length", str(len(self.payload)))
        self.end_headers()
        self.wfile.write(self.payload)

    def log_message(self, *args: object) -> None:
        return


@pytest.fixture()
def http_base(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def test_downloads_to_final_path(http_base: str, tmp_path: Path) -> None:
    progress: list[tuple[int, int]] = []
    downloader = MediaDownloader()
    result = downloader.download(
        f"{http_base}/lecture.mp4",
        tmp_path / "media" / "lecture.mp4",
        on_progress=lambda received, total: progress.append((received, total)),
    )
    assert result.ok is True
    assert result.path == tmp_path / "media" / "lecture.mp4"
    assert result.path.read_bytes() == _Handler.payload
    assert not (tmp_path / "media" / "lecture.mp4.part").exists()
    assert progress and progress[-1][0] == len(_Handler.payload)


def test_reuses_complete_file_without_network(tmp_path: Path, monkeypatch) -> None:
    dest = tmp_path / "lecture.mp4"
    dest.write_bytes(b"cached")
    progress: list[tuple[int, int]] = []
    downloader = MediaDownloader()

    def unexpected_client(*args, **kwargs):
        pytest.fail("Reuse must not contact the source.")

    monkeypatch.setattr(downloader, "_make_client", unexpected_client)

    handle = downloader.start(
        "https://example.test/lecture.mp4",
        dest,
        on_progress=lambda received, total: progress.append((received, total)),
    )
    try:
        result = handle.wait()
    finally:
        handle.close()

    assert result.ok
    assert result.path == dest
    assert result.total == 6
    assert progress == [(6, 6)]


def test_failure_keeps_no_partial_file(http_base: str, tmp_path: Path) -> None:
    result = MediaDownloader().download(
        f"{http_base}/missing.mp4", tmp_path / "media" / "x.mp4"
    )
    assert result.ok is False
    assert not (tmp_path / "media" / "x.mp4").exists()
    assert not (tmp_path / "media" / "x.mp4.part").exists()


def test_cancel_before_download(tmp_path: Path, monkeypatch) -> None:
    stop = threading.Event()
    stop.set()
    downloader = MediaDownloader()

    def unexpected_client(*args, **kwargs):
        pytest.fail("A cancelled download must not contact the source.")

    monkeypatch.setattr(downloader, "_make_client", unexpected_client)
    result = downloader.download(
        "https://example.test/lecture.mp4", tmp_path / "x.mp4", stop_event=stop
    )
    assert not result.ok
    assert result.error == "cancelled"
    assert not list(tmp_path.iterdir())


def test_downloads_multiple_ranges_in_parallel(
    http_base: str, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr("plugins.input.media_cache.BLOCK_SIZE", 4096)
    monkeypatch.setattr(_Handler, "parallel", threading.Barrier(2))

    result = MediaDownloader(connections=2).download(
        f"{http_base}/parallel", tmp_path / "lecture.mp4"
    )

    assert result.ok, result.error
    assert result.path.read_bytes() == _Handler.payload
    assert list(tmp_path.iterdir()) == [result.path]


def test_cache_ranges(http_base: str, tmp_path: Path) -> None:
    import httpx2

    handle = MediaDownloader().start(
        f"{http_base}/lecture.mp4", tmp_path / "lecture.mp4"
    )
    try:
        with httpx2.Client() as client:
            response = client.get(handle.input_url, headers={"Range": "bytes=-17"})
            assert response.status_code == 206
            assert response.content == _Handler.payload[-17:]
            assert (
                response.headers["content-range"]
                == f"bytes {len(_Handler.payload) - 17}-{len(_Handler.payload) - 1}/{len(_Handler.payload)}"
            )
            for value in ("bytes=0-1,4-5", "bytes=-0", "bytes=900000-", "bytes=4-2"):
                assert (
                    client.get(handle.input_url, headers={"Range": value}).status_code
                    == 416
                )
            response = client.head(handle.input_url)
            assert response.status_code == 200
            assert int(response.headers["content-length"]) == len(_Handler.payload)
        assert handle.wait().ok
    finally:
        handle.close()


def test_sequential_source(http_base: str, tmp_path: Path) -> None:
    result = MediaDownloader().download(
        f"{http_base}/sequential", tmp_path / "media.mp4"
    )
    assert result.ok
    assert result.path.read_bytes() == _Handler.payload


def test_truncated_source_fails(http_base: str, tmp_path: Path) -> None:
    result = MediaDownloader().download(
        f"{http_base}/truncated", tmp_path / "media.mp4"
    )
    assert not result.ok
    assert not (tmp_path / "media.mp4").exists()
    assert not list(tmp_path.glob("*.part*"))


def test_changed_resource_fails(http_base: str, tmp_path: Path) -> None:
    result = MediaDownloader().download(f"{http_base}/changed", tmp_path / "media.mp4")
    assert not result.ok
    assert "changed" in result.error
    assert not list(tmp_path.iterdir())
