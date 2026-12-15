from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

# Shown verbatim on the main screen whenever a remote URL cannot be parsed
# as a video. The detailed cause is logged (and kept in the persisted step /
# initialization error for the debug-window error log) but never shown.
REMOTE_VIDEO_FAILURE_MESSAGE = (
    "未解析到视频,请注意只支持视频原始文件url而不支持流媒体网站的页面url"
)


def friendly_remote_media_error(summary: str, detail: str = "") -> str:
    """Build the persisted error for a failed remote-video parse/download.

    No site-specific detection: any URL is attempted generically, and every
    failure carries the same fixed user-facing sentence followed by the
    technical summary/detail for the debug log.
    """
    clean_detail = " ".join(str(detail).strip().splitlines())
    if len(clean_detail) > 200:
        clean_detail = clean_detail[:197] + "..."
    logger.warning("remote video parse/download failed: %s: %s", summary, clean_detail)
    suffix = f"（{summary}"
    if clean_detail:
        suffix += f"：{clean_detail}"
    return f"{REMOTE_VIDEO_FAILURE_MESSAGE}{suffix}）"
