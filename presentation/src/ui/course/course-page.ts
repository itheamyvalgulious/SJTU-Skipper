/* 课次页：处理进度卡 + 右面板（课次处理 / 笔记 / 处理队列） */
import { gsap } from 'gsap';
import '../styles/tokens.css';
import '../styles/components.css';
import './course-page.css';
import { DEMO_CLASS } from '../shell/data';
import { icon, type IconName } from '../shell/icons';

export type SkTimeline = ReturnType<typeof gsap.timeline>;

export type CoursePreset = 'processing' | 'done' | 'progress-start' | 'progress-end';
export type ProgressRowKey = 'total' | 'download' | 'stt' | 'vlm' | 'chunk';
/** 真实 Skipper 右侧“笔记”面板的笔记生成模式 */
export type GenerationMode = 'detail' | 'summary';
/** 课外补充范围 */
export type SupplementLevel = 'moderate' | 'concise' | 'deep';

export interface ProgressRowState {
  /** 右侧数值文本（如 18:00 / 1:49:53、1.5GB / 1.5GB、0/12） */
  value?: string;
  /** 0..1 */
  percent: number;
}

export interface CoursePageOptions {
  title?: string;
  durationLabel?: string;
  chunks?: number;
  mediaSize?: string;
  preset?: CoursePreset;
  /** 紧凑模式（用于进度演示的左栏） */
  compact?: boolean;
  /** 右面板宿主；提供时自动挂载右侧卡片 */
  rightHosts?: {
    class: HTMLElement;
    notes: HTMLElement;
  };
  /** 是否构建右面板卡片（默认 true） */
  buildRight?: boolean;
}

export interface CoursePageView {
  el: HTMLElement;
  rightClass: HTMLElement;
  rightNotes: HTMLElement;
  titleEl: HTMLElement;
  /** 媒体体积文本（如 1.5GB） */
  mediaSize: string;
  /** 媒体总时长（秒） */
  durationSeconds: number;
  statusEl: HTMLElement;
  sideStatusEl: HTMLElement;
  rows: Record<ProgressRowKey, {
    card: HTMLElement;
    valueEl: HTMLElement;
    percentEl: HTMLElement;
    fillEl: HTMLElement;
  }>;
  setPreset(preset: CoursePreset): void;
  setRow(key: ProgressRowKey, state: ProgressRowState): void;
  setStatus(state: 'running' | 'done' | 'warn' | 'idle', label: string): void;
  setChunkCount(done: number, total: number): void;
  /** 切换右栏“笔记”面板的生成模式下拉（detail=详细 / summary=概要） */
  setGenerationMode(mode: GenerationMode): void;
  getGenerationMode(): GenerationMode;
  /** 切换右栏“课外补充范围”下拉 */
  setSupplementLevel(level: SupplementLevel): void;
  getSupplementLevel(): SupplementLevel;
  animateRowsTo(
    targets: Partial<Record<ProgressRowKey, { percent: number; value?: string }>>,
    opts?: { duration?: number },
  ): SkTimeline;
  settleRows(targets: Partial<Record<ProgressRowKey, ProgressRowState>>): void;
  pressButton(anchor: string): SkTimeline;
  scrollIntoView(el: HTMLElement): void;
  dispose(): void;
}

const DURATION_LABEL = DEMO_CLASS.durationLabel;
const DURATION_SECONDS = DEMO_CLASS.durationSeconds;

const ROW_DEFS: Array<{ key: ProgressRowKey; label: string; icon: IconName }> = [
  { key: 'total', label: '总进度', icon: 'activity' },
  { key: 'download', label: '下载进度', icon: 'download' },
  { key: 'stt', label: 'STT 进度', icon: 'mic' },
  { key: 'vlm', label: 'VLM 进度', icon: 'eye' },
  { key: 'chunk', label: '分段笔记进度', icon: 'list-checks' },
];

export function formatMediaTime(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

function percentText(percent: number): string {
  return `${Math.round(Math.min(1, Math.max(0, percent)) * 100)}%`;
}

/** 把 0..1 进度映射为媒体体积文本，如 0.00GB / 1.5GB。 */
export function formatMediaSizeProgress(percent: number, mediaSize = '1.5GB'): string {
  const match = mediaSize.trim().match(/^([\d.]+)\s*(.+)$/);
  const p = Math.min(1, Math.max(0, percent));
  if (!match) return `${percentText(p)} / ${mediaSize}`;
  const total = Number(match[1]);
  const unit = match[2];
  const done = Number.isFinite(total) ? total * p : 0;
  return `${done.toFixed(2)}${unit} / ${mediaSize}`;
}

function statusIcon(state: 'running' | 'done' | 'warn' | 'idle'): string {
  const iconName: IconName =
    state === 'done' ? 'check' : state === 'warn' ? 'alert' : state === 'idle' ? 'clock' : 'refresh';
  return icon(iconName);
}

function statusClass(state: 'running' | 'done' | 'warn' | 'idle'): string {
  if (state === 'done') return 'sk-status--done';
  if (state === 'warn') return 'sk-status--warn';
  if (state === 'idle') return 'sk-status--idle';
  return 'sk-status--running';
}

function tl(): SkTimeline {
  return gsap.timeline({ paused: true });
}

function buildPreset(
  preset: CoursePreset,
  chunks: number,
  durationLabel: string,
  mediaSize: string,
): Record<ProgressRowKey, ProgressRowState> {
  switch (preset) {
    case 'done':
    case 'progress-end':
      return {
        total: { value: `${durationLabel} / ${durationLabel}`, percent: 1 },
        download: { value: `${mediaSize} / ${mediaSize}`, percent: 1 },
        stt: { value: `${durationLabel} / ${durationLabel}`, percent: 1 },
        vlm: { value: `${durationLabel} / ${durationLabel}`, percent: 1 },
        chunk: { value: `${chunks}/${chunks}`, percent: 1 },
      };
    case 'progress-start':
      // 五条进度均从 0 起步，由时间线统一驱动（下载 → STT/VLM 并行 → 分段笔记 → 总进度）
      return {
        total: { value: `0:00:00 / ${durationLabel}`, percent: 0 },
        download: { value: formatMediaSizeProgress(0, mediaSize), percent: 0 },
        stt: { value: `0:00:00 / ${durationLabel}`, percent: 0 },
        vlm: { value: `0:00:00 / ${durationLabel}`, percent: 0 },
        chunk: { value: `0/${chunks}`, percent: 0 },
      };
    case 'processing':
    default:
      return {
        total: { value: `18:00 / ${durationLabel}`, percent: 0.16 },
        download: { value: `${mediaSize} / ${mediaSize}`, percent: 1 },
        stt: { value: `18:00 / ${durationLabel}`, percent: 0.16 },
        vlm: { value: `35:20 / ${durationLabel}`, percent: 0.32 },
        chunk: { value: `0/${chunks}`, percent: 0 },
      };
  }
}

export function createCoursePage(options: CoursePageOptions = {}): CoursePageView {
  const opts = {
    title: options.title ?? DEMO_CLASS.title,
    durationLabel: options.durationLabel ?? DURATION_LABEL,
    chunks: options.chunks ?? DEMO_CLASS.chunks,
    mediaSize: options.mediaSize ?? DEMO_CLASS.mediaSize,
    preset: options.preset ?? 'processing',
    compact: options.compact ?? false,
    buildRight: options.buildRight ?? true,
  };

  const root = document.createElement('div');
  root.className = `cp${opts.compact ? ' cp--compact' : ''}`;
  root.dataset.preset = opts.preset;

  root.innerHTML = `
    <header class="cp-head">
      <div class="cp-head__main">
        <div class="cp-kicker">
          <span class="cp-kicker__badge">${icon('book-open')}课次</span>
          <span class="cp-kicker__date">2026-12-09 · 第 14 周</span>
        </div>
        <h1 class="cp-title">${escapeText(opts.title)}</h1>
        <div class="cp-meta">
          <span>2 节</span><i></i>
          <span>东中院2-106</span><i></i>
          <span>时长 ${opts.durationLabel}</span><i></i>
          <span>${opts.chunks} 段分段笔记</span>
        </div>
      </div>
      <div class="cp-head__actions">
        <button class="sk-icon-btn cp-refresh" type="button" data-anchor="refresh-class" aria-label="刷新">${icon('refresh')}</button>
        <span class="sk-status sk-status--running cp-status" data-cp-status>
          <span class="sk-status__dot"></span><span data-cp-status-label>处理中</span>
        </span>
      </div>
    </header>

    <div class="cp-progress" data-cp-progress>
      ${ROW_DEFS.map(
        (row) => `
        <section class="cp-card cp-row" data-row="${row.key}">
          <div class="cp-row__head">
            <span class="cp-row__icon">${icon(row.icon)}</span>
            <span class="cp-row__label">${row.label}</span>
            <span class="cp-row__values">
              <span class="cp-row__value sk-num" data-value></span>
              <b class="cp-row__percent sk-num" data-percent>0%</b>
            </span>
          </div>
          <div class="sk-progress sk-progress--lg cp-row__bar">
            <div class="sk-progress__track">
              <div class="sk-progress__fill" data-fill style="width:0%"></div>
            </div>
          </div>
        </section>`,
      ).join('')}
    </div>

    <footer class="cp-foot">
      <div class="cp-foot__left">
        <button class="sk-btn sk-btn--outline sk-btn--sm" type="button" data-anchor="open-class">
          <span class="sk-btn__icon">${icon('folder')}</span>打开课次
        </button>
        <button class="sk-btn sk-btn--text sk-btn--sm" type="button" data-anchor="view-processing-log">
          查看处理日志
        </button>
      </div>
      <span class="cp-foot__hint">${icon('database')} 媒体 ${opts.mediaSize} · 已下载 2 个分片</span>
    </footer>
  `;

  const $ = <T extends HTMLElement>(selector: string): T => {
    const el = root.querySelector<T>(selector);
    if (!el) throw new Error(`[course-page] 缺少节点 ${selector}`);
    return el;
  };

  const titleEl = $<HTMLElement>('.cp-title');
  const statusEl = $<HTMLElement>('[data-cp-status]');
  const statusLabel = $<HTMLElement>('[data-cp-status-label]');

  const rows = {} as CoursePageView['rows'];
  for (const def of ROW_DEFS) {
    const card = root.querySelector<HTMLElement>(`[data-row="${def.key}"]`);
    if (!card) throw new Error(`[course-page] 缺少进度行 ${def.key}`);
    rows[def.key] = {
      card,
      valueEl: card.querySelector<HTMLElement>('[data-value]') as HTMLElement,
      percentEl: card.querySelector<HTMLElement>('[data-percent]') as HTMLElement,
      fillEl: card.querySelector<HTMLElement>('[data-fill]') as HTMLElement,
    };
  }

  /* ------------------------------------------------------------- 右面板卡片 */
  const rightClass = document.createElement('div');
  rightClass.className = 'cp-side cp-side--class';
  rightClass.innerHTML = `
    <section class="sk-card cp-sidecard" data-side="process">
      <div class="sk-card__head">
        <h3 class="sk-card__title">课次处理</h3>
        <div class="sk-card__actions">
          <span class="sk-status sk-status--running" data-side-status>
            <span class="sk-status__dot"></span><span data-side-status-label>处理中</span>
          </span>
        </div>
      </div>
      <div class="sk-card__body cp-sidecard__body">
        <div class="cp-sidecard__course">${escapeText(opts.title)}</div>
        <div class="cp-sidecard__sub">${opts.durationLabel} · ${opts.chunks} 段 · 1.5GB</div>
        <div class="cp-sidecard__actions">
          <button class="sk-btn sk-btn--outline" type="button" data-anchor="open-class">${icon('folder')}打开课次</button>
          <button class="sk-btn sk-btn--secondary" type="button" data-anchor="cancel-processing" data-process-action>${icon('x')}取消处理</button>
        </div>
        <div class="cp-sidecard__divider"></div>
        <label class="cp-check"><span class="cp-check__box is-on">${icon('check')}</span>生成分段笔记</label>
        <label class="cp-check"><span class="cp-check__box is-on">${icon('check')}</span>预处理后自动生成笔记</label>
      </div>
    </section>

    <section class="sk-card cp-sidecard" data-side="queue">
      <div class="sk-card__head">
        <h3 class="sk-card__title">处理队列</h3>
        <div class="sk-card__actions"><span class="cp-queue__summary">处理中 1 · 排队 0</span></div>
      </div>
      <div class="sk-card__body cp-queue">
        <div class="cp-queue__item">
          <span class="cp-queue__bar"></span>
          <div class="cp-queue__main">
            <strong>数学分析（荣誉）III</strong>
            <span class="cp-queue__sub">12-09 07:55-09:45 直播</span>
            <span class="cp-queue__prog sk-num">18:00 / ${opts.durationLabel}（16%）</span>
            <div class="sk-progress sk-progress--sm">
              <div class="sk-progress__track"><div class="sk-progress__fill" style="width:16%"></div></div>
            </div>
          </div>
          <div class="cp-queue__actions">
            <button class="sk-icon-btn sk-icon-btn--sm" type="button" data-anchor="pause-queue" aria-label="暂停">${icon('pause')}</button>
            <button class="sk-icon-btn sk-icon-btn--sm" type="button" data-anchor="cancel-queue" aria-label="取消">${icon('x')}</button>
          </div>
        </div>
      </div>
    </section>
  `;

  const rightNotes = document.createElement('div');
  rightNotes.className = 'cp-side cp-side--notes';
  rightNotes.innerHTML = `
    <section class="sk-card cp-sidecard" data-side="full-notes">
      <div class="sk-card__head">
        <h3 class="sk-card__title">完整笔记</h3>
        <div class="sk-card__actions">
          <span class="sk-status sk-status--done">${icon('check')}<span>已结束</span></span>
        </div>
      </div>
      <div class="sk-card__body cp-sidecard__body">
        <div class="cp-sidecard__desc" data-gen-desc>知识 · 闲话与分享 · 通知 三类笔记已发布，含 7 处课堂内容补充。</div>
        <div class="cp-gen" data-gen-controls>
          <label class="cp-gen__field">
            <span class="cp-gen__label">笔记生成模式</span>
            <span class="cp-gen__selectwrap">
              <select class="sk-select sk-select--block cp-gen__select" data-anchor="gen-mode" data-gen-mode>
                <option value="detail">详细（默认）</option>
                <option value="summary">概要</option>
              </select>
              <span class="cp-gen__arrow">${icon('chevron-down')}</span>
            </span>
          </label>
          <label class="cp-gen__field">
            <span class="cp-gen__label">课外补充范围</span>
            <span class="cp-gen__selectwrap">
              <select class="sk-select sk-select--block cp-gen__select" data-anchor="gen-supplement" data-gen-supplement>
                <option value="moderate">适中（推荐）</option>
                <option value="concise">精简</option>
                <option value="deep">深入</option>
              </select>
              <span class="cp-gen__arrow">${icon('chevron-down')}</span>
            </span>
          </label>
          <button class="sk-btn sk-btn--primary cp-gen__submit" type="button" data-anchor="gen-notes-btn" data-gen-notes-btn>
            <span class="sk-btn__icon">${icon('refresh')}</span><span data-gen-notes-label>重新生成笔记</span>
          </button>
        </div>
        <div class="cp-sidecard__actions cp-sidecard__actions--notes">
          <button class="sk-btn sk-btn--outline" type="button" data-anchor="open-full-notes">${icon('file-text')}打开完整笔记</button>
          <button class="sk-btn sk-btn--secondary" type="button" data-anchor="view-log">${icon('terminal')}查看日志</button>
        </div>
      </div>
    </section>

    <section class="sk-card cp-sidecard" data-side="chunk-notes">
      <div class="sk-card__head">
        <h3 class="sk-card__title">分段笔记</h3>
        <div class="sk-card__actions">
          <button class="sk-switch is-on" type="button" role="switch" aria-checked="true" data-anchor="toggle-seg-notes">
            <span class="sk-switch__thumb"></span>
          </button>
        </div>
      </div>
      <div class="sk-card__body cp-sidecard__body">
        <div class="cp-sidecard__publish"><span class="sk-dot sk-dot--live"></span>已发布至 <b class="sk-num" data-publish-seconds>6594</b> 秒，缺口 1 项</div>
        <div class="cp-sidecard__actions">
          <button class="sk-btn sk-btn--outline" type="button" data-anchor="open-seg-notes">${icon('list-checks')}打开分段笔记</button>
        </div>
      </div>
    </section>
  `;

  const sideStatusEl = rightClass.querySelector<HTMLElement>('[data-side-status]') as HTMLElement;
  const sideStatusLabel = rightClass.querySelector<HTMLElement>('[data-side-status-label]') as HTMLElement;
  const processAction = rightClass.querySelector<HTMLElement>('[data-process-action]') as HTMLElement;
  const genModeSelect = rightNotes.querySelector<HTMLSelectElement>('[data-gen-mode]') as HTMLSelectElement;
  const genSupplementSelect = rightNotes.querySelector<HTMLSelectElement>('[data-gen-supplement]') as HTMLSelectElement;
  const genDescEl = rightNotes.querySelector<HTMLElement>('[data-gen-desc]') as HTMLElement;
  const genNotesLabel = rightNotes.querySelector<HTMLElement>('[data-gen-notes-label]') as HTMLElement;

  let generationMode: GenerationMode = 'detail';
  let supplementLevel: SupplementLevel = 'moderate';

  function setGenerationMode(mode: GenerationMode): void {
    generationMode = mode === 'summary' ? 'summary' : 'detail';
    genModeSelect.value = generationMode;
    rightNotes.dataset.genMode = generationMode;
    genDescEl.textContent =
      generationMode === 'summary'
        ? '概要模式：知识 · 闲话与分享 · 通知 三类要点笔记已发布，含 7 处课堂内容补充。'
        : '知识 · 闲话与分享 · 通知 三类笔记已发布，含 7 处课堂内容补充。';
    genNotesLabel.textContent = '重新生成笔记';
  }

  function setSupplementLevel(level: SupplementLevel): void {
    supplementLevel = level === 'concise' || level === 'deep' ? level : 'moderate';
    genSupplementSelect.value = supplementLevel;
    rightNotes.dataset.genSupplement = supplementLevel;
  }

  genModeSelect.addEventListener('change', () => {
    setGenerationMode(genModeSelect.value as GenerationMode);
  });
  genSupplementSelect.addEventListener('change', () => {
    setSupplementLevel(genSupplementSelect.value as SupplementLevel);
  });
  setGenerationMode('detail');
  setSupplementLevel('moderate');

  function updateStatusPill(
    el: HTMLElement,
    labelEl: HTMLElement,
    state: 'running' | 'done' | 'warn' | 'idle',
    label: string,
  ): void {
    el.className = `sk-status ${statusClass(state)} ${el.dataset.cpStatus !== undefined ? 'cp-status' : ''}`.trim();
    labelEl.textContent = label;
    el.innerHTML = `<span class="sk-status__dot"></span><span data-cp-status-label>${escapeText(label)}</span>`;
    // innerHTML 重建后把 labelEl 指向新节点（外部持有的引用仅用于文本更新）
    const newLabel = el.querySelector<HTMLElement>('[data-cp-status-label]');
    if (newLabel) newLabel.textContent = label;
    labelEl.textContent = label;
  }

  function setStatus(
    state: 'running' | 'done' | 'warn' | 'idle',
    label: string,
  ): void {
    updateStatusPill(statusEl, statusLabel, state, label);
    updateStatusPill(sideStatusEl, sideStatusLabel, state, label);
    const done = state === 'done';
    if (processAction) {
      processAction.innerHTML = done
        ? `${icon('play')}开始处理`
        : `${icon('x')}取消处理`;
    }
    root.classList.toggle('is-done', done);
  }

  function setRow(key: ProgressRowKey, state: ProgressRowState): void {
    const row = rows[key];
    if (!row) return;
    if (state.value !== undefined) row.valueEl.textContent = state.value;
    const p = Math.min(1, Math.max(0, state.percent));
    row.percentEl.textContent = percentText(p);
    row.fillEl.style.width = `${p * 100}%`;
    row.card.classList.toggle('is-done', p >= 0.999);
    const progress = row.card.querySelector<HTMLElement>('.sk-progress');
    progress?.classList.toggle('sk-progress--done', p >= 0.999);
  }

  function setChunkCount(done: number, total: number): void {
    setRow('chunk', {
      value: `${done}/${total}`,
      percent: total > 0 ? done / total : 0,
    });
  }

  function setPreset(preset: CoursePreset): void {
    const presetRows = buildPreset(preset, opts.chunks, opts.durationLabel, opts.mediaSize);
    for (const key of Object.keys(presetRows) as ProgressRowKey[]) {
      setRow(key, presetRows[key]);
    }
    root.dataset.preset = preset;
    if (preset === 'done' || preset === 'progress-end') {
      setStatus('done', '已结束');
    } else {
      setStatus('running', '处理中');
    }
  }

  function animateRowsTo(
    targets: Partial<Record<ProgressRowKey, { percent: number; value?: string }>>,
    animateOptions: { duration?: number } = {},
  ): SkTimeline {
    const t = tl();
    const duration = animateOptions.duration ?? 1;
    let index = 0;
    for (const key of Object.keys(targets) as ProgressRowKey[]) {
      const target = targets[key];
      if (!target) continue;
      const row = rows[key];
      if (!row) continue;
      const startPercent = parseFloat(row.percentEl.textContent ?? '0') / 100;
      const proxy = { p: Number.isFinite(startPercent) ? startPercent : 0 };
      if (target.value !== undefined) {
        // 数值文本在动画结束时落位；过程中只滚动百分比与进度条
        t.call(() => {
          row.valueEl.textContent = target.value as string;
        }, undefined, duration);
      }
      t.to(
        proxy,
        {
          p: target.percent,
          duration,
          ease: 'power2.out',
          onUpdate: () => {
            const p = Math.min(1, Math.max(0, proxy.p));
            row.percentEl.textContent = percentText(p);
            row.fillEl.style.width = `${p * 100}%`;
          },
          onComplete: () => {
            row.card.classList.toggle('is-done', target.percent >= 0.999);
            row.card
              .querySelector<HTMLElement>('.sk-progress')
              ?.classList.toggle('sk-progress--done', target.percent >= 0.999);
          },
        },
        index * 0.06,
      );
      index += 1;
    }
    return t;
  }

  function settleRows(targets: Partial<Record<ProgressRowKey, ProgressRowState>>): void {
    for (const key of Object.keys(targets) as ProgressRowKey[]) {
      const state = targets[key];
      if (state) setRow(key, state);
    }
  }

  function pressButton(anchor: string): SkTimeline {
    const selector = `[data-anchor="${anchor}"]`;
    const el =
      root.querySelector<HTMLElement>(selector) ??
      rightClass.querySelector<HTMLElement>(selector) ??
      rightNotes.querySelector<HTMLElement>(selector);
    const t = tl();
    if (!el) {
      t.to({}, { duration: 0.1 });
      return t;
    }
    t.call(() => el.classList.add('is-pressed'));
    t.to(el, { scale: 0.955, duration: 0.08, ease: 'power2.out' }, 0);
    t.call(() => el.classList.remove('is-pressed'), undefined, 0.18);
    t.to(el, { scale: 1, duration: 0.24, ease: 'back.out(2)' }, 0.12);
    return t;
  }

  function scrollIntoView(el: HTMLElement): void {
    el.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }

  function dispose(): void {
    gsap.killTweensOf(root.querySelectorAll('*'));
    gsap.killTweensOf(rightClass.querySelectorAll('*'));
    gsap.killTweensOf(rightNotes.querySelectorAll('*'));
    root.remove();
    rightClass.remove();
    rightNotes.remove();
  }

  setPreset(opts.preset);

  if (opts.buildRight && options.rightHosts) {
    options.rightHosts.class.replaceChildren(rightClass);
    options.rightHosts.notes.replaceChildren(rightNotes);
  }

  return {
    el: root,
    rightClass,
    rightNotes,
    titleEl,
    mediaSize: opts.mediaSize,
    durationSeconds: DURATION_SECONDS,
    statusEl,
    sideStatusEl,
    rows,
    setPreset,
    setRow,
    setStatus,
    setChunkCount,
    setGenerationMode,
    getGenerationMode: () => generationMode,
    setSupplementLevel,
    getSupplementLevel: () => supplementLevel,
    animateRowsTo,
    settleRows,
    pressButton,
    scrollIntoView,
    dispose,
  };
}

function escapeText(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

/** 供进度演示：把 0..1 的总进度映射为「已处理媒体秒数 / 总时长」。 */
export function overallToMediaText(progress: number, durationSeconds: number = DURATION_SECONDS): string {
  const done = Math.round(progress * durationSeconds);
  return `${formatMediaTime(done)} / ${formatMediaTime(durationSeconds)}`;
}

export { statusIcon };
