<script setup lang="ts">
import Hls from "hls.js";
import mpegts from "mpegts.js";
import { inject, onBeforeUnmount, onMounted, readonly, ref, watch } from "vue";
import { formatMediaError } from "../core/mediaErrors";
import { viewActiveKey } from "../core/viewUpdates";
import { appStore } from "../stores/app";

const props = defineProps<{ src: string; kind?: "hls" | "mpegts" | "native"; live?: boolean }>();
const video = ref<HTMLVideoElement | null>(null);
const error = ref("");
const active = inject(viewActiveKey, readonly(ref(true)));
let hls: Hls | null = null;
let player: mpegts.Player | null = null;
function reportMediaError(raw: string): void {
  const text = raw.trim();
  if (text) appStore.logDebugError(text);
  error.value = formatMediaError(text, props.src);
}
function attach(): void {
  if (!video.value) return;
  error.value = "";
  hls?.destroy();
  hls = null;
  player?.destroy();
  player = null;
  video.value.removeAttribute("src");
  if (!active.value || !appStore.can("input.media.read")) {
    video.value.pause();
    video.value.load();
    return;
  }
  video.value.load();
  if (!props.src) return;
  const kind =
    props.kind ??
    (props.src.includes(".m3u8") ? "hls" : props.src.includes(".flv") ? "mpegts" : "native");
  const sourceUrl = new URL(props.src, location.href);
  const relay =
    kind !== "hls" &&
    ["http:", "https:"].includes(sourceUrl.protocol) &&
    (sourceUrl.hostname === "sjtu.edu.cn" || sourceUrl.hostname.endsWith(".sjtu.edu.cn"));
  const url = relay ? `/api/media?src=${encodeURIComponent(props.src)}` : props.src;
  if (kind === "hls" && Hls.isSupported()) {
    hls = new Hls({ workerPath: "/static/hls.worker.js" });
    hls.on(Hls.Events.ERROR, (_event, data) => {
      if (data.fatal) reportMediaError(`视频加载失败：${data.details}`);
    });
    hls.loadSource(url);
    hls.attachMedia(video.value);
  } else if (kind === "mpegts" && mpegts.isSupported()) {
    player = mpegts.createPlayer({ type: "flv", url, isLive: props.live ?? false });
    player.on(mpegts.Events.ERROR, () => {
      reportMediaError("视频加载失败");
    });
    player.attachMediaElement(video.value);
    player.load();
  } else video.value.src = url;
}
watch(
  () => [props.src, props.kind, props.live, active.value, appStore.can("input.media.read")],
  attach,
);
onMounted(attach);
onBeforeUnmount(() => {
  hls?.destroy();
  player?.destroy();
});
</script>

<template>
  <div class="video-player">
    <video
      ref="video"
      controls
      playsinline
      preload="metadata"
      @error="reportMediaError('视频加载失败')"
    />
    <p v-if="error" role="alert">{{ error }}</p>
  </div>
</template>

<style scoped>
video {
  display: block;
  width: 100%;
  max-height: 70vh;
  background: #000;
}
[role="alert"] {
  color: var(--error);
}
</style>
