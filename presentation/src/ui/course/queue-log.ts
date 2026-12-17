/* 任务队列 + 执行日志：Phase → StepGroup → Step 状态列表与滚动日志 */
import { gsap } from 'gsap';
import '../styles/tokens.css';
import '../styles/components.css';
import './queue-log.css';
import { icon } from '../shell/icons';

export type SkTimeline = ReturnType<typeof gsap.timeline>;
export type StepStatus = 'idle' | 'queued' | 'running' | 'done' | 'warn' | 'error' | 'skipped';
export type LogLevel = 'info' | 'ok' | 'warn' | 'error' | 'debug';

export interface QueueStep {
  key: string;
  name: string;
  status: StepStatus;
  duration?: string;
  /** 0..1 */
  progress?: number;
  /** 右侧说明，如 0:10:00–0:20:00 */
  range?: string;
}

export interface QueueGroup {
  key: string;
  title: string;
  status: StepStatus;
  done: number;
  total: number;
  steps: QueueStep[];
  open?: boolean;
}

export interface QueuePhase {
  key: string;
  title: string;
  subtitle?: string;
  status: StepStatus;
  groups: QueueGroup[];
}

export interface LogLine {
  time?: string;
  level?: LogLevel;
  text: string;
  step?: string;
}

export interface QueueLogOptions {
  compact?: boolean;
  showPool?: boolean;
  classTitle?: string;
  classSubtitle?: string;
  preset?: 'processing' | 'done' | 'progress-start';
  phases?: QueuePhase[];
  openGroups?: string[];
  /** 初始日志 */
  lines?: LogLine[];
  /** 日志区高度（px，可选，默认 flex 分配） */
  logHeight?: number;
}

export interface QueueLogView {
  el: HTMLElement;
  queueEl: HTMLElement;
  logEl: HTMLElement;
  statusEl: HTMLElement;
  setStatus(state: 'running' | 'done' | 'warn' | 'idle', label: string): void;
  setPhaseStatus(key: string, status: StepStatus): void;
  setPhaseCollapsed(key: string, collapsed: boolean): void;
  setGroupProgress(key: string, done: number, total: number, status?: StepStatus): void;
  setStep(key: string, update: Partial<Pick<QueueStep, 'status' | 'duration' | 'progress' | 'range' | 'name'>>): void;
  stepRow(key: string): HTMLElement | undefined;
  groupEl(key: string): HTMLElement | undefined;
  setGroupOpen(key: string, open: boolean): void;
  appendLog(line: string | LogLine, opts?: { animate?: boolean; scroll?: boolean; level?: LogLevel }): SkTimeline;
  clearLog(): void;
  setLog(lines: Array<string | LogLine>): void;
  setPool(used: number, limit: number): void;
  reset(): void;
  settleStart(): void;
  settleEnd(): void;
  pressButton(anchor: string): SkTimeline;
  dispose(): void;
}

const STATUS_LABEL: Record<StepStatus, string> = {
  idle: '未开始',
  queued: '排队中',
  running: '进行中',
  done: '已完成',
  warn: '警告',
  error: '失败',
  skipped: '已跳过',
};

const DETAIL_GROUPS = ['chunks', 'writing', 'review'];

export function defaultPhases(
  preset: 'processing' | 'done' | 'progress-start' = 'processing',
  chunks = 12,
): QueuePhase[] {
  const done = preset === 'done';
  const progressStart = preset === 'progress-start';
  const chunkDone = done ? chunks : progressStart ? 1 : 7;
  const chunkStatus: StepStatus = done ? 'done' : 'running';
  const preStatus: StepStatus = done || progressStart ? 'done' : 'running';
  const baseStep = (key: string, name: string, status: StepStatus, progress = 1, duration = ''): QueueStep => ({
    key,
    name,
    status,
    progress,
    duration,
  });
  return [
    {
      key: 'prepare',
      title: '预处理',
      subtitle: '下载 · 转写 · 板书识别 · 分段笔记',
      status: done ? 'done' : 'running',
      groups: [
        {
          key: 'media',
          title: '下载媒体',
          status: preStatus,
          done: preStatus === 'done' ? 2 : 1,
          total: 2,
          steps: [
            baseStep('download', '下载媒体', preStatus, 1, '1:12'),
            baseStep('audio', '音频提取', preStatus, 1, '0:41'),
          ],
        },
        {
          key: 'stt',
          title: '语音转写',
          status: preStatus,
          done: preStatus === 'done' ? 1 : 0,
          total: 1,
          steps: [baseStep('stt', 'STT 转写', preStatus, 1, '4:12')],
        },
        {
          key: 'vlm',
          title: '板书识别',
          status: preStatus,
          done: preStatus === 'done' ? 1 : 0,
          total: 1,
          steps: [baseStep('vlm', 'VLM 抽帧与识别', preStatus, 1, '3:08')],
        },
        {
          key: 'chunks',
          title: '分段笔记',
          status: chunkStatus,
          done: chunkDone,
          total: chunks,
          open: true,
          steps: [
            {
              key: 'chunk_note',
              name: `chunk_note · ${chunks} 段`,
              status: chunkStatus,
              progress: chunkDone / chunks,
              duration: done ? '42.0s' : '3.4s',
              range: done ? '' : `0:10:00–0:20:00`,
            },
            {
              key: 'merge',
              name: '合并分段笔记',
              status: done ? 'done' : progressStart ? 'queued' : 'idle',
              progress: done ? 1 : 0,
              duration: done ? '0:18' : '',
            },
          ],
        },
      ],
    },
    {
      key: 'note',
      title: '完整笔记',
      subtitle: '大纲 · 整合写作 · 审阅修订 · 发布',
      status: done ? 'done' : 'idle',
      groups: [
        {
          key: 'outline',
          title: '大纲',
          status: done ? 'done' : 'idle',
          done: done ? 1 : 0,
          total: 1,
          steps: [baseStep('outline', '四分类大纲', done ? 'done' : 'idle', done ? 1 : 0, done ? '0:32' : '')],
        },
        {
          key: 'writing',
          title: '整合写作',
          status: done ? 'done' : 'idle',
          done: done ? 2 : 0,
          total: 2,
          open: true,
          steps: [
            baseStep('write', '全局整合写作', done ? 'done' : 'idle', done ? 1 : 0, done ? '6:18' : ''),
            baseStep('supplement', '补充说明与自测题', done ? 'done' : 'idle', done ? 1 : 0, done ? '1:46' : ''),
          ],
        },
        {
          key: 'review',
          title: '审阅',
          status: done ? 'done' : 'idle',
          done: done ? 2 : 0,
          total: 2,
          open: true,
          steps: [
            baseStep('review', '独立审阅', done ? 'done' : 'idle', done ? 1 : 0, done ? '2:05' : ''),
            baseStep('revise', '按意见定点修订', done ? 'done' : 'idle', done ? 1 : 0, done ? '1:12' : ''),
          ],
        },
        {
          key: 'publish',
          title: '发布',
          status: done ? 'done' : 'idle',
          done: done ? 1 : 0,
          total: 1,
          steps: [baseStep('publish', '发布三类完整笔记', done ? 'done' : 'idle', done ? 1 : 0, done ? '0:03' : '')],
        },
      ],
    },
  ];
}

function tl(): SkTimeline {
  return gsap.timeline({ paused: true });
}

function phaseStatusLabel(phase: QueuePhase): string {
  if (phase.status === 'done') return '已结束';
  if (phase.status === 'running') return '进行中';
  if (phase.status === 'error') return '失败';
  return '等待中';
}

function nowTime(): string {
  const d = new Date();
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}:${String(d.getSeconds()).padStart(2, '0')}`;
}

function clonePhases(phases: QueuePhase[]): QueuePhase[] {
  return phases.map((phase) => ({
    ...phase,
    groups: phase.groups.map((group) => ({
      ...group,
      steps: group.steps.map((step) => ({ ...step })),
    })),
  }));
}

export function createQueueLog(options: QueueLogOptions = {}): QueueLogView {
  const opts = {
    compact: options.compact ?? false,
    showPool: options.showPool ?? true,
    classTitle: options.classTitle ?? '数学分析（荣誉）III',
    classSubtitle: options.classSubtitle ?? '12-09 07:55-09:45 录播',
    preset: options.preset ?? 'processing',
    phases: options.phases ? clonePhases(options.phases) : defaultPhases(options.preset ?? 'processing'),
    openGroups: options.openGroups ?? DETAIL_GROUPS,
    lines: options.lines ?? [],
    logHeight: options.logHeight,
  };

  const root = document.createElement('div');
  root.className = `ql${opts.compact ? ' ql--compact' : ''}`;
  root.innerHTML = `
    <header class="ql__head">
      <div class="ql__titlewrap">
        <h2 class="ql__title">任务队列</h2>
        <p class="ql__sub">课次：${escapeText(opts.classTitle)}${opts.classSubtitle ? ` · ${escapeText(opts.classSubtitle)}` : ''}</p>
      </div>
      <div class="ql__headright">
        <button class="sk-icon-btn sk-icon-btn--sm" type="button" data-anchor="refresh-queue" aria-label="刷新">${icon('refresh')}</button>
        <span class="sk-status sk-status--running" data-ql-status><span class="sk-status__dot"></span><span data-ql-status-label>处理中</span></span>
      </div>
    </header>

    ${
      opts.showPool
        ? `<div class="ql__pool">
            <span class="ql__pool__label">${icon('cpu')}资源池</span>
            <span class="ql__pool__value sk-num" data-pool-value>llm 18/32</span>
            <span class="ql__pool__meta">stt 1/2 · vlm 1/2</span>
            <div class="sk-progress sk-progress--sm ql__pool__bar">
              <div class="sk-progress__track"><div class="sk-progress__fill" data-pool-fill style="width:56%"></div></div>
            </div>
          </div>`
        : ''
    }

    <div class="ql__body">
      <section class="ql__queue sk-scroll" data-ql-queue></section>
      <section class="ql__logwrap">
        <header class="ql__loghead">
          <span class="ql__logtitle">${icon('terminal')}执行日志</span>
          <span class="ql__loglive"><i></i>实时</span>
          <span class="ql__logcount" data-log-count>0 行</span>
        </header>
        <div class="ql-log sk-scroll" data-ql-log></div>
      </section>
    </div>
  `;

  const queueEl = root.querySelector<HTMLElement>('[data-ql-queue]') as HTMLElement;
  const logEl = root.querySelector<HTMLElement>('[data-ql-log]') as HTMLElement;
  const statusEl = root.querySelector<HTMLElement>('[data-ql-status]') as HTMLElement;
  const statusLabelEl = root.querySelector<HTMLElement>('[data-ql-status-label]') as HTMLElement;
  const logCountEl = root.querySelector<HTMLElement>('[data-log-count]') as HTMLElement;
  const poolValueEl = root.querySelector<HTMLElement>('[data-pool-value]');
  const poolFillEl = root.querySelector<HTMLElement>('[data-pool-fill]');

  const stepRows = new Map<string, HTMLElement>();
  const groupEls = new Map<string, HTMLElement>();
  const phaseEls = new Map<string, HTMLElement>();

  function groupStatusText(group: QueueGroup): string {
    const base = `${Math.min(group.done, group.total)}/${group.total}`;
    if (group.status === 'running') return `${base} · 进行中`;
    if (group.status === 'done') return `${base} · 已完成`;
    if (group.status === 'error') return `${base} · 失败`;
    if (group.status === 'queued') return `${base} · 排队中`;
    return `${base} · 未开始`;
  }

  function statusClassOf(status: StepStatus): string {
    switch (status) {
      case 'done':
        return 'sk-status--done';
      case 'warn':
        return 'sk-status--warn';
      case 'error':
        return 'sk-status--error';
      case 'running':
        return 'sk-status--running';
      case 'queued':
        return 'sk-status--idle';
      default:
        return 'sk-status--idle';
    }
  }

  function renderPhases(): void {
    queueEl.innerHTML = opts.phases
      .map((phase) => {
        const groups = phase.groups
          .map((group) => {
            const open =
              group.open === true ||
              opts.openGroups.includes(group.key) ||
              group.status === 'running';
            const pct = group.total > 0 ? Math.round((group.done / group.total) * 100) : 0;
            return `
              <section class="ql-group${open ? ' is-open' : ''}" data-group="${escapeText(group.key)}" data-status="${group.status}">
                <button class="ql-group__head" type="button" data-anchor="group-${escapeText(group.key)}" aria-expanded="${open}">
                  <span class="ql-group__caret">${icon('chevron-right')}</span>
                  <span class="ql-group__title">${escapeText(group.title)}</span>
                  <span class="ql-group__meta">${escapeText(groupStatusText(group))}</span>
                  <span class="ql-group__pct sk-num">${pct}%</span>
                </button>
                <div class="ql-group__track">
                  <div class="ql-group__fill" style="width:${pct}%"></div>
                </div>
                <div class="ql-steps">
                  ${group.steps
                    .map(
                      (step) => `
                    <div class="ql-step" data-step="${escapeText(step.key)}" data-status="${step.status}" data-anchor="step-${escapeText(step.key)}">
                      <span class="ql-step__dot"></span>
                      <span class="ql-step__name">${escapeText(step.name)}</span>
                      ${step.range ? `<span class="ql-step__range sk-mono">${escapeText(step.range)}</span>` : ''}
                      <span class="ql-step__bar"><i style="width:${Math.round((step.progress ?? 0) * 100)}%"></i></span>
                      <span class="ql-step__duration sk-mono">${escapeText(step.duration ?? '')}</span>
                      <span class="ql-step__status">${STATUS_LABEL[step.status]}</span>
                    </div>`,
                    )
                    .join('')}
                </div>
              </section>`;
          })
          .join('');

        return `
          <article class="ql-phase" data-phase="${escapeText(phase.key)}" data-status="${phase.status}">
            <header class="ql-phase__head">
              <span class="ql-phase__dot"></span>
              <h3 class="ql-phase__title">${escapeText(phase.title)}</h3>
              <span class="ql-phase__sub">${escapeText(phase.subtitle ?? '')}</span>
              <span class="ql-phase__state">${phaseStatusLabel(phase)}</span>
            </header>
            <div class="ql-phase__groups">${groups}</div>
          </article>`;
      })
      .join('');

    groupEls.clear();
    timeGroupEls();
    stepRows.clear();
    phaseEls.clear();
    for (const stepRow of queueEl.querySelectorAll<HTMLElement>('.ql-step')) {
      if (stepRow.dataset.step) stepRows.set(stepRow.dataset.step, stepRow);
    }
    for (const phaseEl of queueEl.querySelectorAll<HTMLElement>('.ql-phase')) {
      if (phaseEl.dataset.phase) phaseEls.set(phaseEl.dataset.phase, phaseEl);
    }
  }

  function timeGroupEls(): void {
    for (const el of queueEl.querySelectorAll<HTMLElement>('.ql-group')) {
      if (el.dataset.group) groupEls.set(el.dataset.group, el);
    }
  }

  const initialPhases = clonePhases(opts.phases);
  renderPhases();

  function setStatus(
    state: 'running' | 'done' | 'warn' | 'idle',
    label: string,
  ): void {
    statusEl.className = `sk-status ${statusClassOf(state === 'done' ? 'done' : state === 'warn' ? 'warn' : state === 'running' ? 'running' : 'idle')}`;
    statusEl.innerHTML = `<span class="sk-status__dot"></span><span data-ql-status-label>${escapeText(label)}</span>`;
    // statusLabelEl 引用已失效，仅保留原变量以免 lint 报错
    statusLabelEl.textContent = label;
    root.classList.toggle('ql--done', state === 'done');
    const live = root.querySelector<HTMLElement>('.ql__loglive');
    if (live) live.innerHTML = `<i></i>${state === 'done' ? '已结束' : '实时'}`;
  }

  function setPhaseStatus(key: string, status: StepStatus): void {
    const phase = phaseEls.get(key);
    if (!phase) return;
    phase.dataset.status = status;
    const state = phase.querySelector<HTMLElement>('.ql-phase__state');
    if (state) {
      state.textContent =
        status === 'done' ? '已结束' : status === 'running' ? '进行中' : status === 'error' ? '失败' : '等待中';
    }
  }

  function setPhaseCollapsed(key: string, collapsed: boolean): void {
    const phase = phaseEls.get(key);
    if (!phase) return;
    phase.classList.toggle('is-collapsed', collapsed);
    phase.querySelector('.ql-phase__head')?.setAttribute('aria-expanded', String(!collapsed));
  }

  function setGroupProgress(
    key: string,
    done: number,
    total: number,
    status?: StepStatus,
  ): void {
    const groupEl = groupEls.get(key);
    if (!groupEl) return;
    const percent = total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0;
    const meta = groupEl.querySelector<HTMLElement>('.ql-group__meta');
    const pct = groupEl.querySelector<HTMLElement>('.ql-group__pct');
    const fill = groupEl.querySelector<HTMLElement>('.ql-group__fill');
    const statusText =
      status === 'running'
        ? `${done}/${total} · 进行中`
        : status === 'done'
          ? `${done}/${total} · 已完成`
          : status === 'queued'
            ? `${done}/${total} · 排队中`
            : `${done}/${total} · 未开始`;
    if (meta) meta.textContent = statusText;
    if (pct) pct.textContent = `${percent}%`;
    if (fill) fill.style.width = `${percent}%`;
    if (status) groupEl.dataset.status = status;
  }

  function setStep(
    key: string,
    update: Partial<Pick<QueueStep, 'status' | 'duration' | 'progress' | 'range' | 'name'>>,
  ): void {
    const row = stepRows.get(key);
    if (!row) return;
    if (update.status) {
      row.dataset.status = update.status;
      const statusEls = row.querySelector<HTMLElement>('.ql-step__status');
      if (statusEls) statusEls.textContent = STATUS_LABEL[update.status];
    }
    if (update.duration !== undefined) {
      const durationEl = row.querySelector<HTMLElement>('.ql-step__duration');
      if (durationEl) durationEl.textContent = update.duration;
    }
    if (update.range !== undefined) {
      const rangeEl = row.querySelector<HTMLElement>('.ql-step__range');
      if (rangeEl) rangeEl.textContent = update.range;
    }
    if (update.name !== undefined) {
      const nameEl = row.querySelector<HTMLElement>('.ql-step__name');
      if (nameEl) nameEl.textContent = update.name;
    }
    if (update.progress !== undefined) {
      const bar = row.querySelector<HTMLElement>('.ql-step__bar i');
      if (bar) bar.style.width = `${Math.round(Math.min(1, Math.max(0, update.progress)) * 100)}%`;
    }
  }

  function setGroupOpen(key: string, open: boolean): void {
    const el = groupEls.get(key);
    if (!el) return;
    el.classList.toggle('is-open', open);
    el.querySelector('.ql-group__head')?.setAttribute('aria-expanded', String(open));
  }

  function updateLogCount(): void {
    logCountEl.textContent = `${logEl.children.length} 行`;
  }

  function appendLog(
    line: string | LogLine,
    appendOptions: { animate?: boolean; scroll?: boolean; level?: LogLevel } = {},
  ): SkTimeline {
    const data: LogLine =
      typeof line === 'string'
        ? { text: line, level: appendOptions.level ?? 'info', time: nowTime() }
        : { level: 'info', ...line, time: line.time ?? nowTime() };
    const time = data.time ?? nowTime();
    const el = document.createElement('div');
    el.className = 'ql-line';
    el.dataset.level = data.level ?? 'info';
    const levelMark: Record<LogLevel, string> = {
      info: 'INFO',
      ok: 'OK',
      warn: 'WARN',
      error: 'ERR',
      debug: 'DBG',
    };
    el.innerHTML = `
      <span class="ql-line__time sk-mono">${escapeText(time)}</span>
      <span class="ql-line__level">${levelMark[data.level ?? 'info']}</span>
      <span class="ql-line__text">${escapeText(data.text)}</span>`;
    if (appendOptions.animate !== false) {
      el.classList.add('is-new');
    }
    logEl.appendChild(el);
    updateLogCount();
    if (appendOptions.scroll !== false) {
      requestAnimationFrame(() => {
        logEl.scrollTop = logEl.scrollHeight;
      });
    }
    const t = tl();
    t.to({}, { duration: 0.01 });
    return t;
  }

  function clearLog(): void {
    logEl.innerHTML = '';
    updateLogCount();
  }

  function setLog(lines: Array<string | LogLine>): void {
    clearLog();
    for (const line of lines) appendLog(line, { animate: false, scroll: false });
    logEl.scrollTop = logEl.scrollHeight;
  }

  function setPool(used: number, limit: number): void {
    if (poolValueEl) poolValueEl.textContent = `llm ${used}/${limit}`;
    if (poolFillEl) poolFillEl.style.width = `${Math.min(100, Math.round((used / limit) * 100))}%`;
  }

  function setAllSteps(status: StepStatus, progress: number): void {
    for (const [key, row] of stepRows) {
      setStep(key, { status, progress });
    }
  }

  function reset(): void {
    for (const phase of initialPhases) {
      setPhaseStatus(phase.key, phase.status);
      for (const group of phase.groups) {
        setGroupProgress(group.key, group.done, group.total, group.status);
        for (const step of group.steps) {
          setStep(step.key, {
            status: step.status,
            progress: step.progress ?? 0,
            duration: step.duration ?? '',
            range: step.range ?? '',
            name: step.name,
          });
        }
      }
    }
    setStatus('running', '处理中');
    setPool(13, 32);
    clearLog();
    for (const phase of initialPhases) {
      setPhaseCollapsed(phase.key, false);
      for (const group of phase.groups) {
        setGroupOpen(
          group.key,
          group.open === true || opts.openGroups.includes(group.key) || group.status === 'running',
        );
      }
    }
  }

  function settleStart(): void {
    setStatus('running', '处理中');
    for (const phase of opts.phases) {
      for (const group of phase.groups) {
        setGroupProgress(group.key, group.done, group.total, group.status);
      }
    }
  }

  function settleEnd(): void {
    setAllSteps('done', 1);
    for (const phaseEl of phaseEls.values()) {
      phaseEl.dataset.status = 'done';
      const state = phaseEl.querySelector<HTMLElement>('.ql-phase__state');
      if (state) state.textContent = '已结束';
    }
    for (const groupEl of groupEls.values()) {
      groupEl.dataset.status = 'done';
      const meta = groupEl.querySelector<HTMLElement>('.ql-group__meta');
      const pct = groupEl.querySelector<HTMLElement>('.ql-group__pct');
      const fill = groupEl.querySelector<HTMLElement>('.ql-group__fill');
      if (meta) meta.textContent = '全部完成';
      if (pct) pct.textContent = '100%';
      if (fill) fill.style.width = '100%';
    }
    setStatus('done', '已结束');
    setPool(0, 32);
    requestAnimationFrame(() => {
      queueEl.scrollTop = queueEl.scrollHeight;
    });
  }

  function pressButton(anchor: string): SkTimeline {
    const el = root.querySelector<HTMLElement>(`[data-anchor="${anchor}"]`);
    const t = tl();
    if (!el) {
      t.to({}, { duration: 0.1 });
      return t;
    }
    t.call(() => el.classList.add('is-pressed'));
    t.to(el, { scale: 0.96, duration: 0.08, ease: 'power2.out' }, 0);
    t.call(() => el.classList.remove('is-pressed'), undefined, 0.18);
    t.to(el, { scale: 1, duration: 0.22, ease: 'back.out(2)' }, 0.12);
    return t;
  }

  function dispose(): void {
    gsap.killTweensOf(root.querySelectorAll('*'));
    root.remove();
  }

  if (opts.logHeight) {
    const logWrap = root.querySelector<HTMLElement>('.ql__logwrap');
    if (logWrap) logWrap.style.flex = `0 0 ${opts.logHeight}px`;
  }

  setStatus('running', '处理中');
  setLog(opts.lines);

  return {
    el: root,
    queueEl,
    logEl,
    statusEl,
    setStatus,
    setPhaseStatus,
    setPhaseCollapsed,
    setGroupProgress,
    setStep,
    stepRow: (key) => stepRows.get(key),
    groupEl: (key) => groupEls.get(key),
    setGroupOpen,
    appendLog,
    clearLog,
    setLog,
    setPool,
    reset,
    settleStart,
    settleEnd,
    pressButton,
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
