/* ==========================================================================
   进度演示：课次页进度卡（左）+ 任务队列日志（右）同屏
   --------------------------------------------------------------------------
   - createProgressScene(options) 构建同屏视图，暴露 reset / applyEvent / settleEnd；
   - buildProgressTimeline(seq, {duration, scene}) 生成约 5 秒的进度时间线；
   - 数据优先使用 public/assets/content/progress-real.json（frames schema），
     其次 progress-sequence.json（events schema）。
   ========================================================================== */
import { gsap } from 'gsap';
import '../styles/tokens.css';
import '../styles/components.css';
import './course-page.css';
import './queue-log.css';
import './progress.css';
import {
  createCoursePage,
  formatMediaSizeProgress,
  formatMediaTime,
  overallToMediaText,
  type CoursePageView,
  type ProgressRowKey,
} from './course-page';
import {
  createQueueLog,
  type LogLevel,
  type QueueLogView,
} from './queue-log';

export type SkTimeline = ReturnType<typeof gsap.timeline>;

export interface ProgressEvent {
  t: number;
  progress: number;
  level: LogLevel;
  line: string;
  note?: string;
}

/** progress-real.json 的一帧（百分比字段为 0..100）。 */
export interface ProgressFrame {
  /** 归一化时间 0..1 */
  t: number;
  /** 总进度 0..100 */
  total: number;
  /** 下载进度 0..100 */
  download: number;
  /** STT 进度 0..100 */
  stt: number;
  /** VLM 进度 0..100 */
  vlm: number;
  /** 分段笔记进度 */
  segments: { done: number; total: number };
  /** running | completed 等 */
  note?: string;
  /** 该帧新增的日志行 */
  logs: string[];
}

export interface ProgressSequence {
  source?: string;
  source_class: {
    class_id: string;
    course: string;
    label: string;
    mode?: string;
    media_seconds: number;
    chunks: number;
  };
  note?: string;
  wall_clock: {
    start: string;
    end: string;
    real_span_seconds: number;
  };
  animation_seconds?: number;
  duration_seconds?: number | null;
  sampled_every_seconds?: number | null;
  /** progress-real.json 的帧序列（存在时优先于 events 驱动 5 条进度条） */
  frames?: ProgressFrame[];
  events: ProgressEvent[];
}

export interface ProgressSceneOptions {
  totalChunks?: number;
  course?: CoursePageView;
  queue?: QueueLogView;
  /** 去掉场景自带 padding / 背景，便于挂进应用壳（默认 false） */
  flush?: boolean;
  sequence?: ProgressSequence;
}

export interface ProgressSceneView {
  el: HTMLElement;
  course: CoursePageView;
  queue: QueueLogView;
  /** 重置到起始态（0/N，五条进度归零） */
  reset(seq?: ProgressSequence): void;
  /** 起始态 + 首屏日志（真实首帧起点） */
  showStart(seq: ProgressSequence): void;
  setOverall(progress: number): void;
  setChunkCount(done: number, total: number): void;
  /** 直接驱动某条进度（供时间线 / 外部控制） */
  setRowProgress(key: ProgressRowKey, percent: number, value?: string): void;
  applyEvent(event: ProgressEvent, seq?: ProgressSequence, overall?: number, animate?: boolean): void;
  /** 同步回放全部事件，用于 ?state=end 截图 */
  applyAll(seq: ProgressSequence): void;
  settleEnd(seq?: ProgressSequence): void;
  buildTimeline(seq: ProgressSequence, opts?: { duration?: number }): ProgressTimeline;
  dispose(): void;
}

export type ProgressTimeline = SkTimeline & { scene: ProgressSceneView };

export interface BuildProgressTimelineOptions {
  duration?: number;
  scene?: ProgressSceneView;
  totalChunks?: number;
}

const DATA_FILES = ['progress-real.json', 'progress-sequence.json'];

let sequenceCache: Promise<ProgressSequence> | null = null;

function clampPct(value: unknown): number {
  const n = typeof value === 'number' ? value : Number(value);
  if (!Number.isFinite(n)) return 0;
  return Math.min(100, Math.max(0, n));
}

function frameLogLevel(line: string): LogLevel {
  if (line.includes('审阅报告')) return 'warn';
  if (
    line.includes('输入就绪') ||
    line.includes('第 2 阶段') ||
    line.includes('全局整合写作') ||
    line.includes('独立只读审阅')
  ) {
    return 'info';
  }
  return 'ok';
}

/** 把 progress-real.json 的 frames schema 适配成统一的 ProgressSequence。 */
function adaptFrameData(raw: Record<string, unknown>): ProgressSequence | null {
  const rawFrames = raw.frames;
  if (!Array.isArray(rawFrames) || rawFrames.length === 0) return null;
  const frames: ProgressFrame[] = [];
  for (const item of rawFrames) {
    if (!item || typeof item !== 'object') continue;
    const f = item as Record<string, unknown>;
    const segRaw = (f.segments ?? {}) as Record<string, unknown>;
    const logs = Array.isArray(f.logs)
      ? f.logs.filter((line): line is string => typeof line === 'string' && line.trim().length > 0)
      : [];
    const totalChunks = Math.max(0, Number(segRaw.total) || 0);
    const frame: ProgressFrame = {
      t: Math.min(1, Math.max(0, Number(f.t) || 0)),
      total: clampPct(f.total),
      download: clampPct(f.download ?? 100),
      stt: clampPct(f.stt ?? 100),
      vlm: clampPct(f.vlm ?? 100),
      segments: {
        done: Math.max(
          0,
          Math.min(totalChunks > 0 ? totalChunks : Number(segRaw.done) || 0, Number(segRaw.done) || 0),
        ),
        total: totalChunks,
      },
      ...(typeof f.note === 'string' ? { note: f.note } : {}),
      logs,
    };
    frames.push(frame);
  }
  frames.sort((a, b) => a.t - b.t);
  if (frames.length === 0) return null;

  // 由真实日志派生事件（保留原始帧时间 t，供队列/执行日志使用）
  const events: ProgressEvent[] = [];
  for (const frame of frames) {
    for (const line of frame.logs) {
      events.push({
        t: frame.t,
        progress: frame.total / 100,
        level: frameLogLevel(line),
        line,
      });
    }
  }

  const sourceClass = (raw.source_class ?? {}) as ProgressSequence['source_class'];
  const wallClock = (raw.wall_clock ?? {}) as ProgressSequence['wall_clock'];
  return {
    source: typeof raw.source === 'string' ? raw.source : undefined,
    source_class: sourceClass,
    note: typeof raw.note === 'string' ? raw.note : undefined,
    wall_clock: wallClock,
    animation_seconds: typeof raw.animation_seconds === 'number' ? raw.animation_seconds : 5,
    duration_seconds:
      typeof raw.duration_seconds === 'number' ? raw.duration_seconds : null,
    sampled_every_seconds:
      typeof raw.sampled_every_seconds === 'number' ? raw.sampled_every_seconds : null,
    frames,
    events,
  };
}

function adaptProgressData(raw: unknown): ProgressSequence | null {
  if (!raw || typeof raw !== 'object') return null;
  const data = raw as Record<string, unknown>;
  // 优先 frames（progress-real.json）；没有再回落 events（progress-sequence.json）
  if (Array.isArray(data.frames) && data.frames.length > 0) {
    return adaptFrameData(data);
  }
  if (Array.isArray(data.events) && data.events.length > 0) {
    return data as unknown as ProgressSequence;
  }
  return null;
}

/** 读取真实进度序列（优先 progress-real.json 的 frames schema）。 */
export function loadProgressSequence(): Promise<ProgressSequence> {
  if (sequenceCache) return sequenceCache;
  sequenceCache = (async () => {
    const bases = [
      new URL('assets/content/', document.baseURI),
      new URL('/assets/content/', window.location.origin),
    ];
    let lastError: unknown = null;
    for (const file of DATA_FILES) {
      for (const base of bases) {
        try {
          const res = await fetch(new URL(file, base).href, { cache: 'no-store' });
          if (!res.ok) continue;
          const data = adaptProgressData(await res.json());
          if (data) return data;
        } catch (err) {
          lastError = err;
        }
      }
    }
    throw new Error(`无法加载进度序列（${String(lastError ?? '404')}）`);
  })();
  return sequenceCache;
}

function tl(): SkTimeline {
  return gsap.timeline({ paused: true });
}

function parseClock(value: string): number {
  // 支持 "HH:MM:SS" 与 "2026-12-09T16:08:55" 两种来源
  const timePart = value.includes('T') ? value.slice(value.indexOf('T') + 1) : value;
  const [h, m, s] = timePart.split(':').map((part) => Number(part));
  return (h || 0) * 3600 + (m || 0) * 60 + (s || 0);
}

function formatClock(totalSeconds: number): string {
  const total = Math.max(0, Math.round(totalSeconds)) % 86400;
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

function eventClock(seq: ProgressSequence, t: number): string {
  return formatClock(parseClock(seq.wall_clock.start) + t * seq.wall_clock.real_span_seconds);
}

/** 把序列内归一化时间 t 映射为真实墙钟时间（HH:MM:SS）。 */
export function progressEventTime(seq: ProgressSequence, t: number): string {
  return eventClock(seq, t);
}

function parseChunkProgress(line: string): { done: number; total: number } | null {
  const match = line.match(/分段进度\s*(\d+)\s*\/\s*(\d+)/);
  if (!match) return null;
  return { done: Number(match[1]), total: Number(match[2]) };
}

function parseChunkRange(line: string): string | null {
  const match = line.match(/冻结区间\s*([\d:]+)\s*[–-]\s*([\d:]+)/);
  if (!match) return null;
  return `${match[1]}–${match[2]}`;
}

function parsePoolLine(line: string): { used: number; total: number } | null {
  const match = line.match(/并发池\s*llm\s*(\d+)\s*\/\s*(\d+)/);
  if (!match) return null;
  return { used: Number(match[1]), total: Number(match[2]) };
}

/** 把日志阶段映射为用于展示的总进度（事件与日志本身全部来自真实序列）。 */
function overallForLine(line: string): number | null {
  const chunk = parseChunkProgress(line);
  if (chunk) {
    const ratio = chunk.total > 1 ? (chunk.done - 1) / (chunk.total - 1) : 1;
    return 0.08 + ratio * 0.42;
  }
  if (line.includes('第 1 阶段完成')) return 0.55;
  if (line.includes('第 2 阶段启动')) return 0.57;
  if (line.includes('生成四分类大纲')) return 0.64;
  if (line.includes('全局整合写作')) return 0.74;
  if (line.includes('补充说明与自测题生成')) return 0.81;
  if (line.includes('独立只读审阅')) return 0.88;
  if (line.includes('审阅报告')) return 0.92;
  if (line.includes('按审阅意见定点修订')) return 0.97;
  if (line.includes('发布锁')) return 1;
  return null;
}

function firstChunkEventIndex(seq: ProgressSequence): number {
  const index = seq.events.findIndex((event) => /分段进度\s+1\s*\//.test(event.line));
  return index >= 0 ? index : Math.max(0, seq.events.findIndex((event) => event.level === 'ok'));
}

function hasFrames(seq: ProgressSequence | undefined | null): seq is ProgressSequence & {
  frames: ProgressFrame[];
} {
  return Boolean(seq && Array.isArray(seq.frames) && seq.frames.length > 0);
}

/** 判断某指标在帧序列中是否为恒定值；返回该恒定值（0..1），否则返回 null。 */
function constantFrameMetric(
  frames: ProgressFrame[],
  key: 'download' | 'stt' | 'vlm',
): number | null {
  const first = frames[0][key];
  for (const frame of frames) {
    if (Math.abs(frame[key] - first) > 0.01) return null;
  }
  return first / 100;
}

export function createProgressScene(options: ProgressSceneOptions = {}): ProgressSceneView {
  const source = options.sequence?.source_class;
  const totalChunks = options.totalChunks ?? source?.chunks ?? 12;
  const sourceTitle = source ? `${source.course} ${source.label} 录播` : undefined;
  const sourceDuration = source ? formatMediaTime(source.media_seconds) : undefined;
  const course =
    options.course ??
    createCoursePage({
      title: sourceTitle,
      durationLabel: sourceDuration,
      chunks: totalChunks,
      preset: 'progress-start',
      buildRight: false,
    });
  const customCourseTitle = options.course?.titleEl.textContent?.trim();
  const queue =
    options.queue ??
    createQueueLog({
      preset: 'progress-start',
      compact: true,
      openGroups: ['chunks', 'writing', 'review'],
      classTitle: customCourseTitle || source?.course || '数学分析（荣誉）III',
      classSubtitle: customCourseTitle ? undefined : source ? `${source.label} 录播` : '12-09 07:55-09:45 录播',
    });

  const root = document.createElement('div');
  root.className = `pg${options.flush ? ' pg--flush' : ''}`;
  root.innerHTML = `
    <div class="pg__grid">
      <div class="pg__left" data-scene-left></div>
      <div class="pg__rightcol" data-scene-right></div>
    </div>
  `;

  const leftHost = root.querySelector<HTMLElement>('[data-scene-left]') as HTMLElement;
  const rightHost = root.querySelector<HTMLElement>('[data-scene-right]') as HTMLElement;
  const labelEl = root.querySelector<HTMLElement>('[data-scene-label]');
  const phaseEl = root.querySelector<HTMLElement>('[data-scene-phase]');
  const overallEl = root.querySelector<HTMLElement>('[data-scene-overall]');
  const clockEl = root.querySelector<HTMLElement>('[data-scene-clock]');
  const tickEls = Array.from(root.querySelectorAll<HTMLElement>('.pg__tick'));

  leftHost.appendChild(course.el);
  rightHost.appendChild(queue.el);

  let seq: ProgressSequence | undefined = options.sequence;
  let currentOverall = 0;
  let currentChunks = 0;
  let currentTotal = totalChunks;
  let currentMediaSeconds = source?.media_seconds ?? course.durationSeconds;

  function mediaText(progress: number): string {
    const seconds = seq?.source_class.media_seconds ?? currentMediaSeconds;
    return overallToMediaText(progress, seconds);
  }

  function setRowProgress(key: ProgressRowKey, percent: number, value?: string): void {
    course.setRow(key, { value, percent });
  }

  function rowValueFor(key: ProgressRowKey, p: number): string | undefined {
    const value = Math.min(1, Math.max(0, p));
    switch (key) {
      case 'download':
        return formatMediaSizeProgress(value, course.mediaSize ?? '1.5GB');
      case 'stt':
      case 'vlm':
        return mediaText(value);
      default:
        return undefined;
    }
  }

  function setOverall(progress: number): void {
    const p = Math.min(1, Math.max(0, progress));
    currentOverall = p;
    course.setRow('total', {
      value: mediaText(p),
      percent: p,
    });
    if (overallEl) overallEl.textContent = `${Math.round(p * 100)}%`;
  }

  function setChunkCount(done: number, total: number): void {
    const d = Math.min(total, Math.max(0, Math.round(done)));
    currentChunks = d;
    currentTotal = total;
    course.setChunkCount(d, total);
    if (labelEl) {
      labelEl.textContent =
        d >= total ? `分段笔记 ${d}/${total} · 已全部产出` : `分段笔记 ${d}/${total}`;
    }
    for (let i = 0; i < tickEls.length; i += 1) {
      tickEls[i].classList.toggle('is-done', i < d);
      tickEls[i].classList.toggle('is-current', i === d && d < total);
    }
    root.classList.toggle('is-all-chunks', d >= total);
  }

  function setClock(value: string): void {
    if (clockEl) clockEl.textContent = value;
  }

  function reset(nextSeq?: ProgressSequence): void {
    if (nextSeq) seq = nextSeq;
    currentMediaSeconds = seq?.source_class.media_seconds ?? course.durationSeconds;
    root.classList.remove('is-done', 'is-all-chunks');
    if (phaseEl) {
      phaseEl.textContent = '处理中';
      phaseEl.className = 'pg__phase';
    }
    course.setPreset('progress-start');
    queue.reset();
    setOverall(0);
    setChunkCount(0, seq?.source_class.chunks ?? totalChunks);
    queue.setGroupProgress('chunks', 0, currentTotal, 'running');
    queue.setPhaseCollapsed('prepare', false);
    queue.setPhaseCollapsed('note', true);
    queue.setStep('chunk_note', {
      status: 'running',
      progress: 0,
    });
    queue.setGroupOpen('chunks', true);
    queue.setPool(8, 32);

    if (hasFrames(seq)) {
      // 真实首帧日志（输入就绪等）直接落入执行日志
      const firstFrame = seq.frames[0];
      const startClock = eventClock(seq, 0);
      for (const line of firstFrame.logs) {
        queue.appendLog(
          { time: startClock, level: frameLogLevel(line), text: line },
          { animate: false, scroll: false },
        );
      }
      setClock(startClock);
      return;
    }

    if (seq) {
      const first = firstChunkEventIndex(seq);
      const firstInput = seq.events.find((event) => event.line.includes('输入就绪'));
      const lastInput = [...seq.events.slice(0, first)]
        .reverse()
        .find((event) => event.line.includes('输入就绪'));
      for (const seed of [firstInput, lastInput]) {
        if (!seed) continue;
        queue.appendLog(
          {
            time: eventClock(seq, seed.t),
            level: seed.level,
            text: seed.line,
          },
          { animate: false, scroll: false },
        );
      }
      setClock(eventClock(seq, seq.events[first]?.t ?? 0));
    } else {
      setClock('16:08:55');
    }
  }

  function applyChunkEvent(event: ProgressEvent): void {
    const chunk = parseChunkProgress(event.line);
    if (chunk) {
      setChunkCount(chunk.done, chunk.total);
      const finished = chunk.done >= chunk.total;
      queue.setStep('chunk_note', {
        status: finished ? 'done' : 'running',
        progress: chunk.done / chunk.total,
        duration: `${(chunk.done * 3.4).toFixed(1)}s`,
      });
      queue.setGroupProgress('chunks', chunk.done, chunk.total, finished ? 'done' : 'running');
      queue.setPool(10 + chunk.done, 32);
      return;
    }

    const range = parseChunkRange(event.line);
    if (range) {
      queue.setStep('chunk_note', {
        status: 'running',
        range,
      });
    }
  }

  function applyNoteEvent(line: string): void {
    if (line.includes('第 1 阶段完成')) {
      queue.setStep('chunk_note', { status: 'done', progress: 1 });
      queue.setStep('merge', { status: 'done', progress: 1, duration: '0:18' });
      queue.setGroupProgress('chunks', currentTotal, currentTotal, 'done');
      queue.setPhaseStatus('prepare', 'done');
      return;
    }
    if (line.includes('第 2 阶段启动')) {
      queue.setPhaseStatus('note', 'running');
      queue.setPhaseCollapsed('note', false);
      queue.setPhaseCollapsed('prepare', true);
      for (const key of ['media', 'stt', 'vlm', 'chunks']) queue.setGroupOpen(key, false);
      queue.setStep('outline', { status: 'running', progress: 0.3 });
      queue.setGroupProgress('outline', 0, 1, 'running');
      queue.setGroupOpen('outline', true);
      return;
    }
    if (line.includes('生成四分类大纲')) {
      queue.setStep('outline', { status: 'done', progress: 1, duration: '0:32' });
      queue.setGroupProgress('outline', 1, 1, 'done');
      queue.setStep('write', { status: 'running', progress: 0.2 });
      queue.setGroupProgress('writing', 0, 2, 'running');
      queue.setGroupOpen('writing', true);
      return;
    }
    if (line.includes('全局整合写作')) {
      queue.setStep('write', { status: 'running', progress: 0.55 });
      return;
    }
    if (line.includes('补充说明与自测题生成')) {
      queue.setStep('write', { status: 'done', progress: 1, duration: '6:18' });
      queue.setStep('supplement', { status: 'done', progress: 1, duration: '1:46' });
      queue.setGroupProgress('writing', 2, 2, 'done');
      return;
    }
    if (line.includes('独立只读审阅')) {
      queue.setStep('review', { status: 'running', progress: 0.35 });
      queue.setGroupProgress('review', 0, 2, 'running');
      queue.setGroupOpen('review', true);
      return;
    }
    if (line.includes('审阅报告')) {
      queue.setStep('review', { status: 'done', progress: 1, duration: '2:05' });
      queue.setGroupProgress('review', 1, 2, 'running');
      return;
    }
    if (line.includes('按审阅意见定点修订')) {
      queue.setStep('revise', { status: 'done', progress: 1, duration: '1:12' });
      queue.setGroupProgress('review', 2, 2, 'done');
      queue.setStep('publish', { status: 'running', progress: 0.5 });
      queue.setGroupProgress('publish', 0, 1, 'running');
      queue.setGroupOpen('publish', true);
      return;
    }
    if (line.includes('发布锁')) {
      queue.setStep('publish', { status: 'done', progress: 1, duration: '0:03' });
      queue.setGroupProgress('publish', 1, 1, 'done');
      queue.setPhaseStatus('note', 'done');
    }
  }

  function applyEvent(
    event: ProgressEvent,
    eventSeq?: ProgressSequence,
    overall?: number,
    animate = true,
  ): void {
    if (eventSeq) seq = eventSeq;
    const time = seq ? eventClock(seq, event.t) : '16:10:00';
    setClock(time);
    queue.appendLog(
      {
        time,
        level: event.level,
        text: event.line,
      },
      { animate, scroll: true },
    );
    applyChunkEvent(event);
    applyNoteEvent(event.line);
    const pool = parsePoolLine(event.line);
    if (pool) queue.setPool(pool.used, pool.total);
    if (typeof overall === 'number') setOverall(overall);
  }

  function showStart(nextSeq: ProgressSequence): void {
    seq = nextSeq;
    reset(nextSeq);
    if (hasFrames(nextSeq)) {
      // frames：起始态即全 0，首帧日志已在 reset 中落入执行日志
      setOverall(0);
      setClock(eventClock(nextSeq, 0));
      return;
    }
    const first = firstChunkEventIndex(nextSeq);
    const event = nextSeq.events[first];
    if (event) {
      applyEvent(event, nextSeq, 0, false);
      setClock(eventClock(nextSeq, event.t));
    }
  }

  function applyAll(nextSeq: ProgressSequence): void {
    seq = nextSeq;
    showStart(nextSeq);
    const first = firstChunkEventIndex(nextSeq);
    for (const event of nextSeq.events.slice(first + 1)) {
      const target = hasFrames(nextSeq) ? undefined : overallForLine(event.line);
      applyEvent(event, nextSeq, target ?? undefined, false);
    }
    settleEnd(nextSeq);
  }

  function settleEnd(endSeq?: ProgressSequence): void {
    if (endSeq) seq = endSeq;
    setOverall(1);
    setChunkCount(seq?.source_class.chunks ?? currentTotal, seq?.source_class.chunks ?? currentTotal);
    course.setPreset('progress-end');
    queue.settleEnd();
    queue.setPhaseCollapsed('prepare', true);
    queue.setPhaseCollapsed('note', false);
    for (const key of ['media', 'stt', 'vlm', 'chunks']) queue.setGroupOpen(key, false);
    for (const key of ['outline', 'writing', 'review', 'publish']) queue.setGroupOpen(key, true);
    root.classList.add('is-done');
    if (phaseEl) {
      phaseEl.textContent = '已结束';
      phaseEl.className = 'pg__phase pg__phase--done';
    }
    if (seq) setClock(formatClock(parseClock(seq.wall_clock.end)));
  }

  /** 为单条指标（下载 / STT / VLM）建立 0 → target 的平滑爬升。 */
  function addMetricRamp(
    timeline: SkTimeline,
    key: 'download' | 'stt' | 'vlm',
    from: number,
    to: number,
    startAt: number,
    endAt: number,
    ease = 'power1.inOut',
  ): void {
    const proxy = { p: from };
    const apply = (): void => {
      const p = Math.min(1, Math.max(0, proxy.p));
      course.setRow(key, { percent: p, value: rowValueFor(key, p) });
    };
    if (Math.abs(to - from) < 0.0005) {
      apply();
      return;
    }
    timeline.to(
      proxy,
      {
        p: to,
        duration: Math.max(0.08, endAt - startAt),
        ease,
        onUpdate: apply,
      },
      Math.max(0, startAt),
    );
    timeline.call(apply, undefined, Math.max(0, startAt));
  }

  interface FrameTiming {
    duration: number;
    chunkStart: number;
    chunkEnd: number;
    tailEnd: number;
    tChunkDone: number;
  }

  function frameTiming(frames: ProgressFrame[], duration: number): FrameTiming {
    const chunkStart = duration * 0.24;
    const chunkEnd = duration * 0.84;
    const tailEnd = Math.max(chunkEnd + 0.12, duration - 0.1);
    const total = frames[0].segments.total || 1;
    const doneFrame = frames.find((f) => f.segments.done >= total);
    const tChunkDone = doneFrame ? Math.max(0.05, doneFrame.t) : 0.5;
    return { duration, chunkStart, chunkEnd, tailEnd, tChunkDone };
  }

  function frameToTimelineTime(t: number, timing: FrameTiming): number {
    const { chunkStart, chunkEnd, tailEnd, tChunkDone } = timing;
    if (t <= tChunkDone) {
      return chunkStart + (Math.max(0, t) / tChunkDone) * (chunkEnd - chunkStart);
    }
    return chunkEnd + ((t - tChunkDone) / Math.max(0.0001, 1 - tChunkDone)) * (tailEnd - chunkEnd);
  }

  function buildFrameTimeline(
    nextSeq: ProgressSequence & { frames: ProgressFrame[] },
    duration: number,
    timeline: ProgressTimeline,
  ): void {
    const frames = nextSeq.frames;
    const timing = frameTiming(frames, duration);
    const { chunkStart, chunkEnd, tailEnd, tChunkDone } = timing;

    timeline.call(() => showStart(nextSeq), undefined, 0);

    // 1) 下载 / STT / VLM：恒定 100 的指标按真实流水线交错爬升；帧内变化的严格跟帧
    const downloadConst = constantFrameMetric(frames, 'download');
    const sttConst = constantFrameMetric(frames, 'stt');
    const vlmConst = constantFrameMetric(frames, 'vlm');
    if (downloadConst !== null) {
      addMetricRamp(timeline, 'download', 0, downloadConst, 0, duration * 0.28, 'power2.out');
    }
    if (sttConst !== null) {
      addMetricRamp(timeline, 'stt', 0, sttConst, duration * 0.1, duration * 0.6, 'power1.inOut');
    }
    if (vlmConst !== null) {
      addMetricRamp(timeline, 'vlm', 0, vlmConst, duration * 0.16, duration * 0.68, 'power1.inOut');
    }

    const addFrameMetricFollow = (key: 'download' | 'stt' | 'vlm'): void => {
      const proxy = { p: 0 };
      const apply = (): void => {
        const p = Math.min(1, Math.max(0, proxy.p));
        course.setRow(key, { percent: p, value: rowValueFor(key, p) });
      };
      let prevT = 0;
      let prevVal = 0;
      let firstChange = true;
      for (let i = 1; i < frames.length; i += 1) {
        const frame = frames[i];
        const nextVal = frame[key] / 100;
        if (Math.abs(nextVal - prevVal) < 0.0005) {
          prevT = frame.t;
          continue;
        }
        const arriveAt = frameToTimelineTime(frame.t, timing);
        const departAt = prevT <= 0 ? 0 : frameToTimelineTime(prevT, timing);
        const startAt = firstChange && prevVal === 0 ? Math.min(departAt, arriveAt) : departAt;
        timeline.to(
          proxy,
          {
            p: nextVal,
            duration: Math.max(0.08, arriveAt - Math.max(startAt, 0)),
            ease: 'power1.inOut',
            onUpdate: apply,
          },
          Math.max(0, startAt),
        );
        timeline.call(apply, undefined, Math.max(0, startAt));
        prevVal = nextVal;
        prevT = frame.t;
        firstChange = false;
      }
    };
    if (downloadConst === null) addFrameMetricFollow('download');
    if (sttConst === null) addFrameMetricFollow('stt');
    if (vlmConst === null) addFrameMetricFollow('vlm');

    // 2) 分段笔记进度：随帧在 1.2s → 4.2s 逐段平滑推进
    const chunkTotal = frames[0].segments.total || nextSeq.source_class.chunks || 1;
    const chunkProxy = { p: 0 };
    let chunkPrevAt = chunkStart;
    let chunkPrevDone = 0;
    for (let i = 1; i < frames.length; i += 1) {
      const frame = frames[i];
      const done = Math.min(chunkTotal, frame.segments.done);
      if (done <= chunkPrevDone) continue;
      const arriveAt = frameToTimelineTime(frame.t, timing);
      const target = Math.min(1, done / chunkTotal);
      timeline.to(
        chunkProxy,
        {
          p: target,
          duration: Math.max(0.08, arriveAt - chunkPrevAt),
          ease: 'power1.inOut',
          onUpdate: () => setRowProgress('chunk', chunkProxy.p),
        },
        chunkPrevAt,
      );
      chunkPrevAt = arriveAt;
      chunkPrevDone = done;
    }

    // 3) 总进度：随帧阶段平滑 0 → 82%（到 4.2s），最后 4.2s → 5.0s 收尾至 100%
    const totalProxy = { p: 0 };
    const applyTotal = (): void => setOverall(totalProxy.p);
    const totalTailPoint = 0.82;
    let totalPrevAt = 0;
    let totalPrevVal = 0;
    for (let i = 1; i < frames.length; i += 1) {
      const frame = frames[i];
      if (frame.t > tChunkDone + 0.0001) break;
      const val = (frame.total / 100) * totalTailPoint;
      if (val <= totalPrevVal + 0.0005) continue;
      const arriveAt = frameToTimelineTime(frame.t, timing);
      timeline.to(
        totalProxy,
        {
          p: val,
          duration: Math.max(0.18, arriveAt - totalPrevAt),
          ease: 'power1.inOut',
          onUpdate: applyTotal,
        },
        totalPrevAt,
      );
      totalPrevAt = arriveAt;
      totalPrevVal = val;
    }
    // 若帧内 total 在分段完成后未达满值，补到 82% 节点
    if (totalPrevVal < totalTailPoint) {
      timeline.to(
        totalProxy,
        {
          p: totalTailPoint,
          duration: Math.max(0.18, chunkEnd - totalPrevAt),
          ease: 'power1.inOut',
          onUpdate: applyTotal,
        },
        totalPrevAt,
      );
      totalPrevAt = chunkEnd;
      totalPrevVal = totalTailPoint;
    }
    timeline.to(
      totalProxy,
      {
        p: 1,
        duration: Math.max(0.3, duration - 0.06 - totalPrevAt),
        ease: 'power2.inOut',
        onUpdate: applyTotal,
      },
      totalPrevAt,
    );
    timeline.call(() => setOverall(1), undefined, duration - 0.06);

    // 4) 真实日志 / 任务队列：分段阶段按帧映射到 1.2s → 4.2s，写作审阅发布映射到 4.2s → 结尾
    const frame0LogCount = frames[0].logs.length;
    let globalLogIndex = 0;
    for (let i = 0; i < frames.length; i += 1) {
      const frame = frames[i];
      for (const line of frame.logs) {
        const idx = globalLogIndex;
        globalLogIndex += 1;
        if (idx < frame0LogCount) continue; // 首帧日志已在 reset 中落入
        if (frame.t <= 0) continue;
        const at = Math.min(duration - 0.12, frameToTimelineTime(frame.t, timing));
        timeline.call(
          () =>
            applyEvent(
              { t: frame.t, progress: frame.total / 100, level: frameLogLevel(line), line },
              nextSeq,
              undefined,
              true,
            ),
          undefined,
          Math.max(0, at),
        );
      }
    }

    timeline.call(() => settleEnd(nextSeq), undefined, duration - 0.04);
    void tailEnd;
  }

  function buildEventTimeline(
    nextSeq: ProgressSequence,
    duration: number,
    timeline: ProgressTimeline,
  ): void {
    const first = firstChunkEventIndex(nextSeq);
    const startT = nextSeq.events[first]?.t ?? 0;
    const span = Math.max(0.0001, 1 - startT);
    // 留给“开始 + 收尾”的固定时长；duration 很小时也不要产生负的时间点
    const eventSpan = Math.max(0.12, duration - 1.05);
    const atOf = (t: number): number =>
      Math.max(0, Math.min(0.34 + ((t - startT) / span) * eventSpan, Math.max(0, duration - 0.55)));

    timeline.call(() => showStart(nextSeq), undefined, 0);

    // 事件序列同样让下载 / STT / VLM 从 0 起步交错爬升
    addMetricRamp(timeline, 'download', 0, 1, 0, duration * 0.26, 'power2.out');
    addMetricRamp(timeline, 'stt', 0, 1, duration * 0.1, duration * 0.5, 'power1.inOut');
    addMetricRamp(timeline, 'vlm', 0, 1, duration * 0.16, duration * 0.58, 'power1.inOut');

    const targetTimeline = gsap.timeline({ paused: true });
    let targetAt = 0;
    let lastTarget = 0;
    const overallProxy = { p: 0 };

    // 先把目标进度点算出来，再按相邻间隔安排 tween，避免同刻事件打架。
    const points: Array<{ at: number; value: number }> = [];
    for (const event of nextSeq.events.slice(first + 1)) {
      const value = overallForLine(event.line);
      if (value === null || value <= lastTarget + 0.0005) continue;
      const at = atOf(event.t);
      if (at <= 0) continue;
      points.push({ at, value });
      lastTarget = value;
    }
    let previousAt = 0.15;
    for (let i = 0; i < points.length; i += 1) {
      const point = points[i];
      const nextAt = points[i + 1]?.at ?? duration - 0.6;
      const tweenDuration = Math.max(0.18, Math.min(0.6, (nextAt - point.at) * 0.85));
      const at = Math.max(previousAt + 0.02, point.at);
      targetTimeline.to(
        overallProxy,
        {
          p: point.value,
          duration: tweenDuration,
          ease: 'power2.out',
          overwrite: 'auto',
          onUpdate: () => setOverall(overallProxy.p),
        },
        at,
      );
      previousAt = at;
      targetAt = Math.max(targetAt, at + tweenDuration);
    }

    timeline.add(targetTimeline, 0);
    targetTimeline.paused(false);

    for (const event of nextSeq.events.slice(first + 1)) {
      timeline.call(() => applyEvent(event, nextSeq), undefined, atOf(event.t));
    }

    const finalStart = Math.max(targetAt, duration - 0.55);
    timeline.to(
      overallProxy,
      {
        p: 1,
        duration: Math.max(0.3, duration - finalStart - 0.06),
        ease: 'power2.inOut',
        overwrite: 'auto',
        onUpdate: () => setOverall(overallProxy.p),
      },
      finalStart,
    );
    timeline.call(() => settleEnd(nextSeq), undefined, duration - 0.04);
  }

  function buildTimeline(
    nextSeq: ProgressSequence,
    timelineOptions: { duration?: number } = {},
  ): ProgressTimeline {
    const duration = timelineOptions.duration ?? 5;
    const t = tl() as ProgressTimeline;
    t.scene = api;
    if (hasFrames(nextSeq)) {
      buildFrameTimeline(nextSeq, duration, t);
    } else {
      buildEventTimeline(nextSeq, duration, t);
    }
    return t;
  }

  const api: ProgressSceneView = {
    el: root,
    course,
    queue,
    reset,
    showStart,
    setOverall,
    setChunkCount,
    setRowProgress,
    applyEvent,
    applyAll,
    settleEnd,
    buildTimeline,
    dispose() {
      gsap.killTweensOf(root.querySelectorAll('*'));
      course.dispose();
      queue.dispose();
      root.remove();
    },
  };

  reset(options.sequence);

  return api;
}

/**
 * 生成进度时间线（未播放）。
 * 不传 scene 时自动创建一个同屏场景，场景可通过 `tl.scene` 取到后挂载。
 */
export function buildProgressTimeline(
  sequence: ProgressSequence,
  options: BuildProgressTimelineOptions = {},
): ProgressTimeline {
  const scene =
    options.scene ??
    createProgressScene({
      sequence,
      totalChunks: options.totalChunks ?? sequence.source_class.chunks,
      flush: true,
    });
  return scene.buildTimeline(sequence, { duration: options.duration ?? 5 });
}

export { formatMediaTime };
