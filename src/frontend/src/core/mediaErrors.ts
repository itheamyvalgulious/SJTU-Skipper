export const REMOTE_VIDEO_URL_HINT =
  "请填写视频文件直链（如 .mp4、.m3u8、.flv），不支持 Bilibili、YouTube 等流媒体网页链接．";

const STREAMING_PAGE_HOSTS = [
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
];

function matchesStreamingHost(hostname: string): boolean {
  const host = hostname.toLowerCase();
  return STREAMING_PAGE_HOSTS.some((item) => host === item || host.endsWith(`.${item}`));
}

export function isStreamingWebpageUrl(rawUrl: string): boolean {
  try {
    const parsed = new URL(rawUrl.trim());
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return false;
    return matchesStreamingHost(parsed.hostname);
  } catch {
    return false;
  }
}

export function formatMediaError(rawError?: string | null, remoteUrl?: string | null): string {
  const text = (rawError ?? "").trim();
  if (text.includes("视频文件直链")) return text;
  if (remoteUrl && isStreamingWebpageUrl(remoteUrl)) {
    return `不支持流媒体网页链接：${REMOTE_VIDEO_URL_HINT}`;
  }
  if (
    /ffprobe|ffmpeg|invalid data found|invalid range probe|invalid media|protocol not found|end of file|moov atom not found|text\/html|xhtml|403|404|405|5\d{2}|http error|networkerror|hls|mpegts|load|视频加载失败/i.test(
      text,
    )
  ) {
    return `远程视频解析或加载失败（${text || "请检查链接是否可直连播放"}）．${REMOTE_VIDEO_URL_HINT}`;
  }
  return text || `视频加载失败．${REMOTE_VIDEO_URL_HINT}`;
}
