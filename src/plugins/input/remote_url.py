from __future__ import annotations

from urllib.parse import urlsplit

REMOTE_VIDEO_HINT = (
    "请填写视频文件直链（如 .mp4、.m3u8、.flv），不支持 Bilibili、YouTube 等流媒体网页链接．"
)

STREAMING_PAGE_HOSTS = (
    "bilibili.com",
    "b23.tv",
    "youtube.com",
    "youtu.be",
    "iqiyi.com",
    "youku.com",
    "v.qq.com",
    "mgtv.com",
    "douyin.com",
    "kuaishou.com",
    "twitch.tv",
    "vimeo.com",
    "nicovideo.jp",
)


def is_streaming_webpage_url(url: str) -> bool:
    parsed = urlsplit(url.strip())
    if parsed.scheme.lower() not in {"http", "https"}:
        return False
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    return any(host == item or host.endswith(f".{item}") for item in STREAMING_PAGE_HOSTS)


def validate_remote_media_url(url: str) -> None:
    stripped = url.strip()
    parsed = urlsplit(stripped)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"远程视频 URL 格式无效：{REMOTE_VIDEO_HINT}")
    if is_streaming_webpage_url(stripped):
        raise ValueError(f"不支持流媒体网页链接：{REMOTE_VIDEO_HINT}")


def friendly_remote_media_error(summary: str, detail: str = "", url: str = "") -> str:
    if url and is_streaming_webpage_url(url):
        return f"不支持流媒体网页链接：{REMOTE_VIDEO_HINT}"
    clean_detail = " ".join(detail.strip().splitlines())
    if len(clean_detail) > 200:
        clean_detail = clean_detail[:197] + "..."
    if clean_detail and REMOTE_VIDEO_HINT in clean_detail:
        return clean_detail
    suffix = f"（{clean_detail}）" if clean_detail else ""
    return f"{summary}{suffix}．{REMOTE_VIDEO_HINT}"
