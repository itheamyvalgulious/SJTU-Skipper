from __future__ import annotations

import io
import json
import queue
import threading
import wave
from itertools import count
from types import SimpleNamespace

import pytest

from core.context import user_context
from core.scheduler import GroupChannel, StepContext, StepWorkspace
from core.scheduler.models import CancellationEvent
from plugins.stt.errors import STTError
from plugins.stt.plugin import STTPlugin
from tests.support import FakeSettings, plugin_context


@pytest.fixture(autouse=True)
def progress_clock(monkeypatch):
    ticks = count(1)
    monkeypatch.setattr(
        "core.scheduler.models.time",
        SimpleNamespace(monotonic=lambda: next(ticks)),
    )


def context(workspace):
    return StepContext(
        workspace.user_id,
        workspace.scope,
        "prepare",
        "stt_0000",
        "stt_0000",
        workspace,
        GroupChannel(),
        CancellationEvent(),
    )


class Stream:
    def __init__(self, short=False):
        self.events = queue.Queue()
        self.sent = bytearray()
        self.offset = 0
        self.short = short
        self.frames = []

    def reset(self, offset):
        self.offset = offset

    def send(self, frame):
        self.frames.append(len(frame))
        self.sent.extend(frame)
        self.events.put(
            {"type": "accepted", "received_ms": self.offset + len(self.sent) / 32}
        )

    def receive(self, timeout):
        try:
            return self.events.get(timeout=timeout)
        except queue.Empty:
            raise TimeoutError from None

    def finish(self):
        end = self.offset + len(self.sent) / 32
        self.events.put(
            {"type": "final", "start_ms": self.offset, "end_ms": end, "text": "Words"}
        )
        self.events.put(
            {"type": "done", "processed_ms": end - (100 if self.short else 0)}
        )

    def close(self):
        self.events.put({"type": "done", "processed_ms": self.offset})


class StreamingProvider:
    supports_stream = True
    max_window = 120

    def __init__(self, short=False):
        self.socket = Stream(short)
        self.options = []
        self.closed = []

    def metadata(self, context):
        return {"language": "Chinese", "context": context}

    def stream(self, **kwargs):
        self.options.append(kwargs)
        return self.socket

    def transcribe(self, *args, **kwargs):
        raise AssertionError("A streaming provider must not receive HTTP uploads")

    def close_stream(self, stream):
        stream.close()

    def close(self):
        self.closed.append(True)
        self.socket.close()


@pytest.mark.parametrize("short", [False, True])
@user_context("u-alice")
def test_recording_stream_reads_prepared_audio(tmp_path, monkeypatch, short):
    provider = StreamingProvider(short)
    monkeypatch.setattr(
        "plugins.stt.plugin.providers.create_provider", lambda *args, **kwargs: provider
    )
    pcm = b"\x01\x00" * 8000

    plugin = STTPlugin()
    plugin.setup(plugin_context(tmp_path, "stt", services={"settings": FakeSettings()}))
    progress = []
    send = provider.socket.send

    def send_with_progress(frame):
        send(frame)
        provider.socket.events.put(
            {
                "type": "progress",
                "processed_ms": len(provider.socket.sent) / 32,
            }
        )

    provider.socket.send = send_with_progress
    try:
        with StepWorkspace(tmp_path, "lecture", "prepare", "stt_0000") as workspace:
            workspace.path("audio").mkdir()
            workspace.path("audio/stt_0000.pcm").write_bytes(pcm + pcm)
            ctx = context(workspace)
            outcomes = []
            ctx.report_outcome = lambda outcome, *, reason: outcomes.append(
                (outcome, reason)
            )
            ctx.progress_reporter = progress.append
            if short:
                plugin.run_stt_chunk(ctx, 0, 1)
                assert workspace.path("stt/stt_0000.jsonl").read_bytes() == b""
                assert not ctx.is_cancelled()
                assert outcomes == [("skip", "provider_error")]
            else:
                plugin.run_stt_chunk(ctx, 0, 1)
                records = [
                    json.loads(line)
                    for line in workspace.path("stt/stt_0000.jsonl")
                    .read_text()
                    .splitlines()
                ]
                assert records == [{"start": 0, "end": 1, "text": "Words"}]
                assert progress[0] == {"completed": 0, "total": 1, "unit": "seconds"}
                assert progress[-1] == {"completed": 1, "total": 1, "unit": "seconds"}
                assert any(0 < item["completed"] < 1 for item in progress)
        assert provider.socket.sent == pcm + pcm
        assert max(provider.socket.frames) <= 6400
        assert provider.options == [
            {"language": "Chinese", "context": "", "concurrency": 1, "offline": True}
        ]
        assert provider.closed == [True]
    finally:
        plugin.teardown()


@pytest.mark.parametrize("offline", [False, True])
@pytest.mark.parametrize("stalled", [False, True])
@user_context("u-alice")
def test_finish_wait_respects_stream_mode(tmp_path, monkeypatch, stalled, offline):
    provider = StreamingProvider()
    clock = [0.0]
    updates = iter(
        [{"type": "progress", "processed_ms": 50}]
        if stalled
        else [
            {"type": "progress", "processed_ms": 50},
            {"type": "progress", "processed_ms": 100},
            {"type": "progress", "processed_ms": 150},
            {"type": "final", "start_ms": 0, "end_ms": 200, "text": "Words"},
            {"type": "done", "processed_ms": 200},
        ]
    )

    class Condition(threading.Condition):
        def wait(self, timeout=None):
            clock[0] += 0.6
            event = next(updates, None)
            if event is None:
                return super().wait(0.001)
            provider.socket.events.put(event)
            assert super().wait(1), "The receiver did not handle the scheduled event"
            return True

    monkeypatch.setattr(
        "plugins.stt.plugin.threading",
        SimpleNamespace(
            Condition=Condition,
            Event=threading.Event,
            Thread=threading.Thread,
            Lock=threading.Lock,
        ),
    )
    monkeypatch.setattr(
        "plugins.stt.plugin.time", SimpleNamespace(monotonic=lambda: clock[0])
    )
    monkeypatch.setattr(provider.socket, "send", provider.socket.sent.extend)
    monkeypatch.setattr(provider.socket, "finish", lambda: None)
    monkeypatch.setattr(
        "plugins.stt.plugin.providers.create_provider", lambda *args, **kwargs: provider
    )
    plugin = STTPlugin()
    plugin.setup(
        plugin_context(
            tmp_path, "stt", services={"settings": FakeSettings({"stt.timeout": 1})}
        )
    )
    progress = []
    try:
        with StepWorkspace(tmp_path, "lecture", "prepare", "stt_0000") as workspace:
            workspace.path("audio").mkdir()
            workspace.path("audio/stt_0000.pcm").write_bytes(b"\x01\x00" * 3200)
            ctx = context(workspace)
            ctx.progress_reporter = progress.append
            if stalled:
                with pytest.raises(STTError) as raised:
                    plugin._stream(
                        ctx,
                        provider,
                        [b"\x01\x00" * 3200],
                        0,
                        offline=offline,
                        publish=lambda records: None,
                        stop_input=lambda: None,
                        progress=lambda value: None,
                    )
                assert not raised.value.connection_failed
                assert not workspace.path("stt/stt_0000.jsonl").exists()
            else:
                records = []
                plugin._stream(
                    ctx,
                    provider,
                    [b"\x01\x00" * 3200],
                    0,
                    offline=offline,
                    publish=records.extend,
                    stop_input=lambda: None,
                    progress=lambda value: progress.append(value),
                )
                assert records == [{"start": 0, "end": 0.2, "text": "Words"}]
                assert progress[-1] == 0.2
            assert clock[0] > 1
    finally:
        plugin.teardown()


@user_context("u-alice")
def test_batch_provider_reuses_connection_for_prepared_audio(tmp_path, monkeypatch):
    calls = []
    closed = []

    class Provider:
        supports_stream = False
        max_window = 1

        def metadata(self, context):
            return {}

        def transcribe(self, data):
            with wave.open(io.BytesIO(data), "rb") as wav:
                duration = wav.getnframes() / wav.getframerate()
                calls.append(duration)
            return {
                "duration_ms": round(duration * 1000),
                "segments": [
                    {"start_ms": 0, "end_ms": round(duration * 1000), "text": "Words"},
                ],
            }

        def close(self):
            closed.append(True)

    created = []

    def create(*args, **kwargs):
        created.append(True)
        return Provider()

    monkeypatch.setattr("plugins.stt.plugin.providers.create_provider", create)

    plugin = STTPlugin()
    plugin.setup(plugin_context(tmp_path, "stt", services={"settings": FakeSettings()}))
    progress = []
    try:
        with StepWorkspace(tmp_path, "lecture", "prepare", "stt_0000") as workspace:
            workspace.path("audio").mkdir()
            workspace.path("audio/stt_0000.pcm").write_bytes(b"\x01\x00" * 24000)
            ctx = context(workspace)
            ctx.progress_reporter = progress.append
            plugin.run_stt_chunk(ctx, 10, 11.5)
            records = [
                json.loads(line)
                for line in workspace.path("stt/stt_0000.jsonl")
                .read_text()
                .splitlines()
            ]
        assert calls == [1, 0.5]
        assert [(row["start"], row["end"]) for row in records] == [(10, 11), (11, 11.5)]
        assert created == [True]
        assert closed == [True]
        assert progress == [
            {"completed": value, "total": 1.5, "unit": "seconds"}
            for value in (0, 1, 1.5)
        ]
    finally:
        plugin.teardown()


@user_context("u-alice")
def test_live_cancellation_interrupts_receiver_and_channel_wait(tmp_path, monkeypatch):
    opened = threading.Event()
    provider = StreamingProvider()
    stream = provider.stream

    def start(**kwargs):
        opened.set()
        return stream(**kwargs)

    provider.stream = start
    monkeypatch.setattr(
        "plugins.stt.plugin.providers.create_provider", lambda *args, **kwargs: provider
    )
    plugin = STTPlugin()
    plugin.setup(plugin_context(tmp_path, "stt", services={"settings": FakeSettings()}))
    failures = []
    try:
        with StepWorkspace(tmp_path, "lecture", "prepare", "stt_0000") as workspace:
            ctx = context(workspace)

            def run():
                try:
                    plugin.run_stt_live(ctx)
                except (RuntimeError, OSError, ValueError) as exc:
                    failures.append(exc)

            worker = threading.Thread(target=run)
            worker.start()
            try:
                assert opened.wait(3)
            finally:
                ctx.cancel_event.set()
                worker.join(3)
            assert not worker.is_alive()
            assert not failures
            assert provider.closed
    finally:
        plugin.teardown()


@pytest.mark.parametrize("seconds", [0, 0.1])
@pytest.mark.parametrize("streaming", [False, True])
@user_context("u-alice")
def test_live_silence_and_empty_eof_publish_committed_readiness(
    tmp_path, monkeypatch, seconds, streaming
):
    from core.scheduler import PhaseWorkspace

    class Provider:
        supports_stream = False
        max_window = 1

        def metadata(self, context):
            return {}

        def transcribe(self, data):
            with wave.open(io.BytesIO(data), "rb") as wav:
                duration = wav.getnframes() / wav.getframerate()
            return {"duration_ms": round(duration * 1000), "segments": []}

        def close(self):
            pass

    provider = StreamingProvider() if streaming else Provider()
    if streaming:

        def finish():
            provider.socket.events.put(
                {
                    "type": "done",
                    "processed_ms": len(provider.socket.sent) / 32,
                }
            )

        provider.socket.finish = finish
    monkeypatch.setattr(
        "plugins.stt.plugin.providers.create_provider",
        lambda *args, **kwargs: provider,
    )
    plugin = STTPlugin()
    plugin_ctx = plugin_context(tmp_path, "stt", services={"settings": FakeSettings()})
    plugin.setup(plugin_ctx)
    updates = []

    def emit(kind, **payload):
        assert kind == "stt.updated"
        assert (
            PhaseWorkspace(tmp_path, "lecture", "prepare")
            .resolve("transcript.jsonl")
            .read_text()
            == ""
        )
        updates.append(payload)

    plugin_ctx.events.emit = emit
    progress = []
    try:
        with StepWorkspace(tmp_path, "lecture", "prepare", "stt_0000") as workspace:
            ctx = context(workspace)
            ctx.progress_reporter = progress.append
            channel = ctx.channel.channel("audio", maxsize=2)
            if seconds:
                channel.put({"pcm": b"\x00\x00" * round(seconds * 16000)})
            channel.close()
            plugin.run_stt_live(ctx)
        expected = (
            [
                {
                    "user_id": "u-alice",
                    "class_id": "lecture",
                    "end": seconds,
                    "final": False,
                }
            ]
            if seconds or streaming
            else []
        )
        expected.append(
            {"user_id": "u-alice", "class_id": "lecture", "end": seconds, "final": True}
        )
        assert updates == expected
        assert progress[-1] == {
            "completed": seconds,
            "total": seconds,
            "unit": "seconds",
        }
    finally:
        plugin.teardown()
