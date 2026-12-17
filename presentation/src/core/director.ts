import { Timeline } from './timeline';
import type { AudioMeter } from './audio';
import type { Cursor } from './cursor';
import type { Stage } from './stage';

/**
 * 步骤上下文：导演在每次 enter()/settle()/exit() 调用前构造（tl 每次都是新的）。
 * 传给步骤的对象是轻量包装，worlds 等引用型字段在所有调用间保持同一实例。
 */
export interface StepCtx {
  readonly stage: Stage;
  /** 仿 Skipper 界面的 DOM 图层 */
  readonly ui: HTMLElement;
  /** 字幕/标题图层（在 UI 之上、光标之下） */
  readonly overlay: HTMLElement;
  readonly cursor: Cursor;
  readonly audio: AudioMeter;
  /** 本步骤的动画时间线（可被导演快进/立即完成） */
  readonly tl: Timeline;
  /** 共享 world 注册表：{ classroom, figures, ... }，由各 world 模块自行注册 */
  readonly worlds: Record<string, any>;
}

/**
 * 演示步骤。
 *
 * - `enter(ctx)`：同步设置初始状态 → 把所有动画组合到 ctx.tl（或直接 await cursor 动画）
 *   → `await ctx.tl.play()`。resolve 表示动画完成（或已被快进）。
 * - `settle(ctx)`：同步设置"完成态"，**必须幂等**、可脱离 enter 单独调用。
 *   导演在以下时机调用：后退/跳转（instant）、快进到完成、以及 enter 结束后的一致性收尾。
 * - `exit?(ctx, next)`：同步清理（不要做动画，动画都应放在 enter 里）。
 */
export interface Step {
  id: string;
  title: string;
  enter(ctx: StepCtx): Promise<void> | void;
  settle(ctx: StepCtx): void;
  exit?(ctx: StepCtx, next: Step): void;
}

export interface DirectorOptions {
  stage: Stage;
  ui: HTMLElement;
  overlay: HTMLElement;
  cursor: Cursor;
  audio: AudioMeter;
  steps: Step[];
  worlds?: Record<string, any>;
  onStepChange?: (step: Step, index: number) => void;
  /** D 键 */
  onDebugToggle?: () => void;
  /** H 键：隐藏/显示真实鼠标指针 */
  onCursorToggle?: () => void;
}

type DirectorState = 'idle' | 'entering';

/**
 * 步骤机（导演）。
 *
 * 交互约定：
 * - 点击 / 空格 / → / PageDown：下一步；动画进行中再次触发 = 快进当前动画（不跳步）；
 * - ← / PageUp：上一步（直接到完成态，不播动画）；动画进行中 = 快进；
 * - G：步骤跳转菜单；M：麦克风/节拍切换；F：全屏；D：调试面板；H：真实光标显隐；Esc：关菜单；
 * - URL #step=<id> 直达；步骤变化时同步 replaceState。
 */
export class Director {
  private readonly stage: Stage;
  private readonly ui: HTMLElement;
  private readonly overlay: HTMLElement;
  private readonly cursor: Cursor;
  private readonly audio: AudioMeter;
  private readonly worlds: Record<string, any>;
  private readonly onStepChange: ((step: Step, index: number) => void) | undefined;
  private readonly onDebugToggle: (() => void) | undefined;
  private readonly onCursorToggle: (() => void) | undefined;

  private steps: Step[];
  private index = -1;
  private state: DirectorState = 'idle';
  private currentTl: Timeline | null = null;
  private runToken = 0;

  private menuEl: HTMLDivElement | null = null;
  private menuOpen = false;
  private attached = false;

  constructor(options: DirectorOptions) {
    this.stage = options.stage;
    this.ui = options.ui;
    this.overlay = options.overlay;
    this.cursor = options.cursor;
    this.audio = options.audio;
    this.steps = options.steps;
    this.worlds = options.worlds ?? {};
    this.onStepChange = options.onStepChange;
    this.onDebugToggle = options.onDebugToggle;
    this.onCursorToggle = options.onCursorToggle;
  }

  get currentIndex(): number {
    return this.index;
  }

  get currentStep(): Step | null {
    return this.steps[this.index] ?? null;
  }

  get isEntering(): boolean {
    return this.state === 'entering';
  }

  get menuVisible(): boolean {
    return this.menuOpen;
  }

  get stepsList(): readonly Step[] {
    return this.steps;
  }

  get worldsRegistry(): Record<string, any> {
    return this.worlds;
  }

  setSteps(steps: Step[]): void {
    this.steps = steps;
    this.refreshMenu();
  }

  /** 绑定键盘/点击/hash 事件（main.ts 启动时调用一次）。 */
  attach(): void {
    if (this.attached) return;
    this.attached = true;
    // 捕获阶段监听键盘，确保任何子控件焦点都不会吞掉左右键 / PageUp / PageDown
    window.addEventListener('keydown', this.handleKeyDown, { capture: true });
    window.addEventListener('click', this.handleClick);
    window.addEventListener('contextmenu', this.handleContextMenu);
    window.addEventListener('hashchange', this.handleHashChange);
  }

  /** 启动：有 #step=<id> 则直达该步（完成态），否则从第 0 步播放。 */
  start(): void {
    const id = this.hashStepId();
    if (id) {
      const i = this.steps.findIndex((s) => s.id === id);
      if (i >= 0) {
        void this.enterIndex(i, true);
        return;
      }
      console.warn(`[director] #step=${id} 不存在，将从第 0 步开始`);
    }
    if (this.steps.length > 0) void this.enterIndex(0, false);
  }

  /** 下一步；动画进行中 = 快进当前动画（不跳步）。 */
  next(): void {
    if (this.menuOpen) return;
    if (this.state === 'entering') {
      this.fastForward();
      return;
    }
    if (this.index + 1 < this.steps.length) void this.enterIndex(this.index + 1, false);
  }

  /** 上一步（完成态直跳）；即使动画进行中也直接回退到上一步，不卡在当前步。 */
  prev(): void {
    if (this.menuOpen) return;
    if (this.index - 1 >= 0) void this.enterIndex(this.index - 1, true);
    else if (this.index < 0 && this.steps.length > 0) void this.enterIndex(0, true);
  }

  /** 跳到指定步骤（默认直接到完成态）。 */
  goto(idOrIndex: string | number, instant = true): boolean {
    const i =
      typeof idOrIndex === 'number'
        ? idOrIndex
        : this.steps.findIndex((s) => s.id === idOrIndex);
    if (i < 0 || i >= this.steps.length) {
      console.warn(`[director] goto(${String(idOrIndex)}) 越界`);
      return false;
    }
    void this.enterIndex(i, instant);
    return true;
  }

  /** 快进：当前步骤动画瞬间到完成态（不改变步骤）。 */
  fastForward(): void {
    this.currentTl?.finish();
    this.cursor.finish();
  }

  toggleMenu(): void {
    if (this.menuOpen) this.closeMenu();
    else this.openMenu();
  }

  openMenu(): void {
    const el = this.ensureMenu();
    el.hidden = false;
    this.menuOpen = true;
    this.refreshMenu();
  }

  closeMenu(): void {
    if (this.menuEl) this.menuEl.hidden = true;
    this.menuOpen = false;
  }

  dispose(): void {
    window.removeEventListener('keydown', this.handleKeyDown, { capture: true });
    window.removeEventListener('click', this.handleClick);
    window.removeEventListener('contextmenu', this.handleContextMenu);
    window.removeEventListener('hashchange', this.handleHashChange);
    this.menuEl?.remove();
    this.menuEl = null;
  }

  private makeCtx(tl: Timeline): StepCtx {
    return {
      stage: this.stage,
      ui: this.ui,
      overlay: this.overlay,
      cursor: this.cursor,
      audio: this.audio,
      tl,
      worlds: this.worlds,
    };
  }

  private async enterIndex(index: number, instant: boolean): Promise<void> {
    const next = this.steps[index];
    if (!next) return;
    const token = (this.runToken += 1);

    // 若上一步动画仍在进行（被菜单跳转/深链强行打断），先快进收尾，
    // 避免两套动画同时改同一批对象。
    this.currentTl?.finish();
    this.cursor.finish();

    const prevStep = this.index >= 0 ? this.steps[this.index] : null;
    if (prevStep && prevStep !== next) {
      try {
        prevStep.exit?.(this.makeCtx(new Timeline()), next);
      } catch (err) {
        console.error(`[director] exit(${prevStep.id}) 异常:`, err);
      }
    }

    const tl = new Timeline();
    if (instant) tl.setInstant(true);
    this.cursor.setInstant(instant);
    this.currentTl = tl;
    this.index = index;
    this.state = 'entering';
    this.updateHash(next.id);
    try {
      this.onStepChange?.(next, index);
    } catch (err) {
      console.error('[director] onStepChange 异常:', err);
    }
    this.refreshMenu();

    const ctx = this.makeCtx(tl);
    try {
      await next.enter(ctx);
    } catch (err) {
      console.error(`[director] step "${next.id}" enter() 异常:`, err);
    }

    // 已被新的跳转取代：不要 settle（否则会把旧步骤的完成态盖到新步骤上）。
    if (token !== this.runToken) return;

    // 一致性收尾：确保完成态（settle 要求幂等）。
    try {
      next.settle(ctx);
    } catch (err) {
      console.error(`[director] step "${next.id}" settle() 异常:`, err);
    }

    this.currentTl = null;
    this.state = 'idle';
  }

  private readonly handleKeyDown = (e: KeyboardEvent): void => {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const target = e.target as HTMLElement | null;
    if (
      target &&
      (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable)
    ) {
      return;
    }
    const key = e.key;
    const code = e.code;
    const isNext =
      key === ' ' ||
      key === 'ArrowRight' ||
      key === 'Right' ||
      key === 'PageDown' ||
      code === 'Space' ||
      code === 'ArrowRight' ||
      code === 'PageDown';
    const isPrev =
      key === 'ArrowLeft' ||
      key === 'Left' ||
      key === 'PageUp' ||
      code === 'ArrowLeft' ||
      code === 'PageUp';
    if (isNext) {
      e.preventDefault();
      e.stopPropagation();
      if (document.activeElement instanceof HTMLElement && document.activeElement !== document.body) {
        document.activeElement.blur();
      }
      this.next();
      return;
    }
    if (isPrev) {
      e.preventDefault();
      e.stopPropagation();
      if (document.activeElement instanceof HTMLElement && document.activeElement !== document.body) {
        document.activeElement.blur();
      }
      this.prev();
      return;
    }
    switch (key) {
      case 'g':
      case 'G':
        e.preventDefault();
        this.toggleMenu();
        break;
      case 'm':
      case 'M':
        void this.audio.toggle();
        break;
      case 'f':
      case 'F':
        void this.toggleFullscreen();
        break;
      case 'd':
      case 'D':
        this.onDebugToggle?.();
        break;
      case 'h':
      case 'H':
        this.onCursorToggle?.();
        break;
      case 'Escape':
        if (this.menuOpen) this.closeMenu();
        break;
      default:
        break;
    }
  };

  private readonly handleClick = (e: MouseEvent): void => {
    const el = e.target instanceof Element ? e.target : null;
    // 菜单（或任何 data-no-advance 区域）内的点击不触发下一步
    if (el?.closest('[data-no-advance]')) return;
    if (this.menuOpen) {
      this.closeMenu();
      return;
    }
    this.next();
  };

  private readonly handleContextMenu = (e: MouseEvent): void => {
    e.preventDefault();
  };

  private readonly handleHashChange = (): void => {
    const id = this.hashStepId();
    if (!id) return;
    const cur = this.currentStep;
    if (!cur || cur.id !== id) this.goto(id);
  };

  private async toggleFullscreen(): Promise<void> {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await document.documentElement.requestFullscreen();
    } catch (err) {
      console.warn('[director] 全屏切换失败:', err);
    }
  }

  private hashStepId(): string | null {
    const m = /(?:^|[#&])step=([\w-]+)/.exec(window.location.hash);
    return m ? (m[1] ?? null) : null;
  }

  private updateHash(id: string): void {
    const target = `#step=${id}`;
    if (window.location.hash !== target) {
      window.history.replaceState(null, '', target);
    }
  }

  private ensureMenu(): HTMLDivElement {
    if (this.menuEl) return this.menuEl;
    const el = document.createElement('div');
    el.id = 'jump-menu';
    el.hidden = true;
    el.setAttribute('data-no-advance', '');
    el.addEventListener('click', (e) => {
      const item = (e.target instanceof Element
        ? e.target.closest('[data-step-id]')
        : null) as HTMLElement | null;
      const stepId = item?.dataset.stepId;
      if (stepId) {
        this.goto(stepId);
        this.closeMenu();
      }
    });
    document.body.appendChild(el);
    this.menuEl = el;
    this.buildMenuItems();
    return el;
  }

  private buildMenuItems(): void {
    if (!this.menuEl) return;
    const items = this.steps
      .map((step, i) => {
        const num = String(i + 1).padStart(2, '0');
        return `<div class="jm-item" data-step-id="${step.id}"><span class="jm-num">${num}</span><span class="jm-title">${step.title}</span><span class="jm-id">${step.id}</span></div>`;
      })
      .join('');
    this.menuEl.innerHTML = `<div class="jm-head">步骤跳转 · G 关闭</div><div class="jm-list">${items}</div>`;
  }

  private refreshMenu(): void {
    if (!this.menuEl) return;
    if (this.menuEl.childElementCount === 0) this.buildMenuItems();
    const cur = this.currentStep;
    for (const item of this.menuEl.querySelectorAll<HTMLElement>('.jm-item')) {
      item.classList.toggle('current', item.dataset.stepId === cur?.id);
    }
  }
}
