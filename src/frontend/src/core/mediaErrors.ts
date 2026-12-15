// Main-screen rendering of media errors. Detailed causes only ever appear
// in the debug-window error log; the main screen shows either the fixed
// remote-video sentence below (when a remote URL could not be parsed as a
// video) or a bare "出错". There is deliberately no site/host detection:
// any URL is attempted generically by the backend/ffprobe/ffmpeg path.
export const REMOTE_VIDEO_FAILURE_MESSAGE =
  "未解析到视频,请注意只支持视频原始文件url而不支持流媒体网站的页面url";

export const GENERIC_ERROR_MESSAGE = "出错";

export function isRemoteVideoFailure(rawError?: string | null): boolean {
  return Boolean(rawError && rawError.includes(REMOTE_VIDEO_FAILURE_MESSAGE));
}

export function formatMediaError(rawError?: string | null, remoteUrl?: string | null): string {
  const text = (rawError ?? "").trim();
  if (!text) return GENERIC_ERROR_MESSAGE;
  if (isRemoteVideoFailure(text)) return REMOTE_VIDEO_FAILURE_MESSAGE;
  if (remoteUrl && /^https?:\/\//i.test(remoteUrl.trim())) {
    return REMOTE_VIDEO_FAILURE_MESSAGE;
  }
  return GENERIC_ERROR_MESSAGE;
}
