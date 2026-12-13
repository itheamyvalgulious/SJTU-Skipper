from __future__ import annotations

import base64
from fractions import Fraction
from io import BytesIO
from pathlib import Path

import av

from core.agent_extensions import AgentExtension, AgentExtensionTool
from core.plugin import PluginContext


def _closest(container, stream, origin, offset):
    # Compare in stream ticks. Round down only for the keyframe seek.
    target = origin + offset
    position = target
    backoff = Fraction(1, 1) / stream.time_base
    while True:
        container.seek(position // 1, stream=stream, backward=True)
        previous = None
        for frame in container.decode(stream):
            if frame.pts is None:
                continue
            if frame.pts < target:
                previous = frame
                continue
            if previous is not None:
                if target - previous.pts <= frame.pts - target:
                    return previous
                return frame
            if frame.pts == target or position == origin:
                return frame
            break
        else:
            if previous is not None:
                # A nonzero first PTS can inflate the reported container duration.
                if previous.duration:
                    if target >= previous.pts + previous.duration:
                        raise ValueError("Timestamp exceeds the recording")
                elif container.duration is None and stream.duration is None:
                    raise ValueError("Timestamp exceeds the last known frame")
                return previous
        if position == origin:
            raise ValueError("No frame has a presentation timestamp")
        # Some indices land after the target, even with backward seeking.
        position = max(origin, target - backoff)
        backoff *= 2


def nearest_frame(path: Path, timestamp_ms: int) -> tuple[int, bytes]:
    """Return the nearest frame's recording-local time and full-size PNG."""
    if type(timestamp_ms) is not int or timestamp_ms < 0:
        raise ValueError("Invalid timestamp")
    with av.open(str(path.absolute()), options={"protocol_whitelist": "file"}) as media:
        if not media.streams.video:
            raise ValueError("No video track")
        stream = media.streams.video[0]
        tick = stream.time_base
        if not tick:
            raise ValueError("Missing video time base")
        if media.start_time is not None:
            origin = Fraction(media.start_time, av.time_base) / tick
        elif stream.start_time is not None:
            origin = stream.start_time
        else:
            origin = next(
                (f.pts for f in media.decode(stream) if f.pts is not None), None
            )
            if origin is None:
                raise ValueError("No timestamped video frames")

        offset = Fraction(timestamp_ms, 1000) / tick
        if media.duration is not None:
            duration = Fraction(media.duration, av.time_base) / tick
        elif stream.duration is not None:
            duration = stream.duration + (
                stream.start_time - origin if stream.start_time is not None else 0
            )
        else:
            duration = None
        if duration is not None and offset >= duration:
            raise ValueError("Timestamp exceeds the recording")
        frame = _closest(media, stream, origin, offset)
        actual = round((frame.pts - origin) * tick * 1000)
        png = BytesIO()
        frame.to_image().save(png, format="PNG")
        return actual, png.getvalue()


def _error(message: str) -> dict:
    return {
        "isError": True,
        "content": [{"type": "text", "text": message}],
        "details": {},
    }


def frame_extension(ctx: PluginContext) -> AgentExtension:
    def get_video_frame(call):
        params = call.get("parameters")
        if not isinstance(params, dict) or set(params) != {
            "video_number",
            "timestamp_ms",
        }:
            return _error("只接受视频编号和视频内的毫秒数．")
        number, timestamp = params["video_number"], params["timestamp_ms"]
        if (
            type(number) is not int
            or number < 1
            or type(timestamp) is not int
            or timestamp < 0
        ):
            return _error("视频编号必须是正整数．毫秒数必须是非负整数．")
        media = ctx.service("input")
        if media is None or not call.get("class_id"):
            return _error("本课次没有可用的录像．")
        try:
            path = media.recording_path(call["class_id"], number)
            actual, png = nearest_frame(path, timestamp)
        except (KeyError, OSError, ValueError, OverflowError, av.error.FFmpegError):
            return _error("无法读取视频原帧．")
        return {
            "content": [
                {"type": "text", "text": f"视频 {number}，实际时间 {actual} ms"},
                {
                    "type": "image",
                    "mimeType": "image/png",
                    "data": base64.b64encode(png).decode("ascii"),
                },
            ],
            "details": {"video_number": number, "timestamp_ms": actual},
        }

    tool = AgentExtensionTool(
        name="get_video_frame",
        description="按视频编号和视频内的毫秒数读取最接近该时间的原帧．距离相同时取较早的帧．",
        parameters={
            "type": "object",
            "properties": {
                "video_number": {"type": "integer", "minimum": 1},
                "timestamp_ms": {"type": "integer", "minimum": 0},
            },
            "required": ["video_number", "timestamp_ms"],
            "additionalProperties": False,
        },
        handler=get_video_frame,
    )
    return AgentExtension(
        id="frames", roles=("note_writer", "note_assistant"), tools=(tool,)
    )
