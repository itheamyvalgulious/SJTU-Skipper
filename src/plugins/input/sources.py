from __future__ import annotations

import subprocess
import threading
from contextlib import closing
from dataclasses import dataclass, field
from tempfile import TemporaryFile

import numpy as np

from core.media import FrameSampler
from core.scheduler import StepContext

from .ffmpeg import build_audio_cmd, build_video_cmd


@dataclass(slots=True)
class SourceSpec:
    url: str
    headers: dict[str, str] = field(default_factory=dict)


def _decode(command: list[str], ctx: StepContext, *, video=False):
    # A full stderr pipe can block FFmpeg while we stream stdout.
    if video:
        yield from _stream_decoder(command, ctx, video=True, errors=None)
    else:
        with TemporaryFile() as errors:
            yield from _stream_decoder(command, ctx, video=False, errors=errors)


def _stream_decoder(command, ctx, *, video, errors):
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=errors if errors is not None else subprocess.DEVNULL,
    )

    def stop():
        if process.poll() is None:
            process.kill()

    remove = ctx.on_cancel(stop)
    try:
        if video:
            yield from _video_frames(process.stdout, ctx)
        else:
            while not ctx.is_cancelled():
                data = process.stdout.read1(65536)
                if not data:
                    break
                yield data
        code = process.wait()
        if code and not ctx.is_cancelled():
            if errors is not None:
                errors.seek(0)
                if any(b"does not contain any stream" in line for line in errors):
                    return
            raise OSError(f"Media decoder exited with status {code}")
    finally:
        stop()
        process.wait()
        process.stdout.close()
        remove()


def _seek(command: list[str], start: float) -> None:
    index = command.index("-i")
    command[index:index] = ["-seek_timestamp", "1", "-ss", str(start)]


def read_video(
    path: str,
    start: float,
    duration: float,
    *,
    offset: float,
    fps: float,
    ctx: StepContext,
):
    from plugins.vlm.plugin import VideoFrame

    command = build_video_cmd(path, fps=fps, width=0, extra_args=["-t", str(duration)])
    _seek(command, start)
    with closing(_decode(command, ctx, video=True)) as decoded:
        for index, image in enumerate(decoded):
            yield VideoFrame(image, offset + index / fps)


def read_audio(path: str, start: float, duration: float, *, ctx: StepContext):
    command = build_audio_cmd(path, extra_args=["-t", str(duration)])
    _seek(command, start)
    remaining = round(duration * 16000) * 2
    pending = b""
    with closing(_decode(command, ctx)) as decoded:
        for block in decoded:
            data = pending + block if pending else block
            end = min(remaining, len(data) - len(data) % 2)
            yield data[:end]
            remaining -= end
            if remaining == 0:
                return
            pending = data[end:]


def _video_frames(stream, ctx):
    while not ctx.is_cancelled():
        header = stream.readline()
        if not header:
            return
        if header != b"P5\n":
            raise OSError("The video decoder returned an invalid PGM header.")
        width, height = map(int, stream.readline().split())
        if stream.readline() != b"255\n":
            raise OSError("The video decoder returned an invalid grayscale depth.")
        image = np.empty((height, width), dtype=np.uint8)
        target = memoryview(image).cast("B")
        offset = 0
        while offset < len(target):
            count = stream.readinto(target[offset:])
            if not count:
                if ctx.is_cancelled():
                    return
                raise OSError("The video decoder returned an incomplete frame.")
            offset += count
        yield image


class FFmpegSource:
    """Send bounded audio and video batches to a group channel."""

    def __init__(
        self,
        spec: SourceSpec,
        ctx: StepContext,
        *,
        audio: bool,
        video: bool,
        audio_seconds: float = 30,
        video_seconds: float = 300,
        video_interval: float | None = None,
        fps: float = 4,
        max_frames: int = 12,
        fusion: bool = True,
    ):
        self.spec = spec
        self.ctx = ctx
        self.audio = audio
        self.video = video
        self.audio_seconds = min(0.2, max(1 / 16000, audio_seconds))
        self.video_seconds = max(1.0, video_seconds)
        self.video_interval = (
            self.video_seconds if video_interval is None else max(1.0, video_interval)
        )
        self.video_seconds = min(self.video_seconds, self.video_interval)
        self.fps = max(0.1, fps)
        self.max_frames = max_frames
        self.fusion = fusion
        self._lock = threading.Lock()
        self._processes: list[subprocess.Popen] = []
        self._stopped = False

        self._received = 0.0
        self._reported = 0.0
        self._progress_lock = threading.Lock()

    def _report_received(self, end, *, final=False):
        with self._progress_lock:
            self._received = max(self._received, end)
            if final or self._received - self._reported >= 0.5:
                self.ctx.report_progress(self._received, unit="seconds")
                self._reported = self._received

    def stop(self):
        with self._lock:
            self._stopped = True
            for process in self._processes:
                if process.poll() is None:
                    process.kill()
        self.ctx.channel.close_all()

    def _process(self, command):
        process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        )
        with self._lock:
            self._processes.append(process)
            if self._stopped or self.ctx.is_cancelled():
                process.kill()
        return process

    def run(self):
        self.ctx.report_progress(0, unit="seconds")
        errors: list[Exception] = []

        def run(target):
            try:
                target()
            except Exception as exc:  # noqa: BLE001 - Forward worker failures to the caller.
                errors.append(exc)
                self.ctx.cancel_event.set()
                self.stop()

        threads = []
        threads.append(threading.Thread(target=run, args=(self._record,)))
        if self.audio:
            threads.append(threading.Thread(target=run, args=(self._audio,)))
        if self.video:
            threads.append(threading.Thread(target=run, args=(self._video,)))
        remove_cancel = self.ctx.on_cancel(self.stop)
        try:
            for thread in threads:
                if self.ctx.is_cancelled() or self._stopped:
                    break
                thread.start()
            for thread in threads:
                if thread.ident is not None:
                    thread.join()
        finally:
            self.stop()
            remove_cancel()
            for thread in threads:
                if thread.is_alive():
                    thread.join()
            for process in self._processes:
                if process.poll() is None:
                    process.wait()
                process.stdout.close()
        if errors:
            raise errors[0]
        if not self.ctx.is_cancelled():
            self._report_received(self._received, final=True)

    def _record(self):
        target = self.ctx.workspace.path("media/live.mkv")
        target.parent.mkdir(parents=True, exist_ok=True)
        command = ["ffmpeg", "-v", "error", "-y"]
        if self.spec.headers:
            command.extend(
                [
                    "-headers",
                    "".join(
                        f"{key}: {value}\r\n"
                        for key, value in self.spec.headers.items()
                    ),
                ]
            )
        command.extend(
            [
                "-i",
                self.spec.url,
                "-map",
                "0:v:0?",
                "-map",
                "0:a:0?",
                "-c",
                "copy",
                "-flush_packets",
                "1",
                "-f",
                "matroska",
                str(target),
            ]
        )
        process = self._process(command)
        code = process.wait()
        if code and not self.ctx.is_cancelled():
            raise OSError(f"Live recorder exited with status {code}")
        if target.is_file() and target.stat().st_size:
            self.ctx.workspace.commit(("media/live.mkv",))

    def _audio(self):
        channel = self.ctx.channel.channel("audio", maxsize=2)
        process = self._process(
            build_audio_cmd(self.spec.url, headers=self.spec.headers)
        )
        size = round(self.audio_seconds * 16000) * 2
        start = 0.0
        try:
            while not self.ctx.is_cancelled():
                data = bytearray()
                while len(data) < size:
                    chunk = process.stdout.read(size - len(data))
                    if not chunk:
                        break
                    data.extend(chunk)
                if not data:
                    break
                end = start + len(data) / 32000
                self._report_received(end)
                if not channel.put(
                    {
                        "pcm": bytes(data),
                        "sample_rate": 16000,
                        "start": start,
                        "end": end,
                    },
                    self.ctx.cancel_event,
                ):
                    self.stop()
                    return
                start = end
            code = process.wait()
            if code and not self.ctx.is_cancelled():
                raise OSError(f"Audio decoder exited with status {code}")
        finally:
            channel.close()

    def _video(self):
        channel = self.ctx.channel.channel("video", maxsize=2)
        process = self._process(
            build_video_cmd(
                self.spec.url,
                fps=self.fps,
                width=0,
                headers=self.spec.headers,
                live=True,
            )
        )
        # The window is capped at the interval, so only one can be open.
        sampler = None
        next_start = 0.0
        index = 0
        try:
            for image in _video_frames(process.stdout, self.ctx):
                stamp = index / self.fps
                if stamp >= next_start:
                    sampler = FrameSampler(
                        next_start,
                        next_start + self.video_seconds,
                        self.max_frames,
                        last_only=not self.fusion or self.max_frames in (1, 2),
                    )
                    next_start += self.video_interval
                if sampler is not None and sampler.start <= stamp < sampler.end:
                    sampler.add(stamp, image)
                index += 1
                received = index / self.fps
                self._report_received(received)
                if sampler is not None and received >= sampler.end:
                    if not channel.put(
                        {
                            "frames": sampler.frames,
                            "start": sampler.start,
                            "end": sampler.end,
                        },
                        self.ctx.cancel_event,
                    ):
                        self.stop()
                        return
                    sampler = None
            if sampler is not None and sampler.frames and not self.ctx.is_cancelled():
                channel.put(
                    {
                        "frames": sampler.frames,
                        "start": sampler.start,
                        "end": index / self.fps,
                    },
                    self.ctx.cancel_event,
                )
            code = process.wait()
            if code and not self.ctx.is_cancelled():
                raise OSError(f"Video decoder exited with status {code}")
        finally:
            channel.close()
