from core.agent_extensions import AgentExtension
from core.plugin import PluginContext
from core.video_frames import video_frame_tool


def frame_extension(ctx: PluginContext) -> AgentExtension:
    def resolve(call, video_number, timestamp_ms):
        media = ctx.service("input")
        if media is None or not call.get("class_id"):
            raise ValueError("本课次没有可用的录像．")
        try:
            path = media.recording_path(call["class_id"], video_number)
        except (KeyError, OSError, ValueError, OverflowError) as exc:
            raise ValueError("无法读取视频原帧．") from exc
        return path, timestamp_ms, 0

    tool = video_frame_tool(
        resolve,
        description="按视频编号和视频内的毫秒数读取最接近该时间的原帧．距离相同时取较早的帧．",
    )
    return AgentExtension(
        id="frames", roles=("note_writer", "note_assistant"), tools=(tool,)
    )
