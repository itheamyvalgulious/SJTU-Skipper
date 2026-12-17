/* ==========================================================================
   UI 步骤的编排工具：虚拟鼠标走位 + 时间线装配
   --------------------------------------------------------------------------
   核心思路（与 Step 契约配合）：
   - 步骤的所有动画都先组合进 ctx.tl，最后只 `await ctx.tl.play()` 一次；
   - 鼠标动作通过“回调 + 等长 wait”排进 ctx.tl：正常播放时鼠标在真实时间
     里移动，快进（tl.finish + cursor.finish）时回调集中触发、光标随即 snap；
   - 依赖“点击之后才发生”的状态切换（开页签、切右栏…）用 scheduleChild：
     回调真的在播放到那个时间点时执行；快进时直接 progress(1) 完成。
   ========================================================================== */
import type { CursorAnchor } from '../../core/cursor';
import type { StepCtx } from '../../core/director';
import { LOGICAL_HEIGHT, LOGICAL_WIDTH } from '../../core/stage';
import { pageTimeline } from '../../ui/pages';
import { attachTimeline } from '../../ui/timeline-utils';

export interface Pt {
  x: number;
  y: number;
}

export interface MoveOptions {
  duration?: number;
  /** 到达后的停顿（秒），给点击留出手感 */
  settle?: number;
  arc?: number;
  anchor?: CursorAnchor;
  /** 绝对时间点（秒）；缺省 = 当前时间线末尾 */
  at?: number;
}

/** 元素在 1920×1080 逻辑坐标下的 anchor 点（与 Cursor 内部换算一致）。 */
export function anchorOf(ctx: StepCtx, el: Element, anchor: CursorAnchor = 'center'): Pt {
  const sr = ctx.stage.canvas.getBoundingClientRect();
  const r = el.getBoundingClientRect();
  const sx = LOGICAL_WIDTH / (sr.width || 1);
  const sy = LOGICAL_HEIGHT / (sr.height || 1);
  const x = (r.left - sr.left) * sx;
  const y = (r.top - sr.top) * sy;
  const w = r.width * sx;
  const h = r.height * sy;
  const fx = anchor.includes('left') ? 0 : anchor.includes('right') ? 1 : 0.5;
  const fy = anchor.includes('top') ? 0 : anchor.includes('bottom') ? 1 : 0.5;
  return { x: x + w * fx, y: y + h * fy };
}

export function queryEl(root: Element, selector: string): HTMLElement {
  const el = root.querySelector<HTMLElement>(selector);
  if (!el) throw new Error(`[steps-ui] 缺少元素 ${selector}`);
  return el;
}

/** 当前 ctx.tl 的末尾时间（在 compose 阶段用来取绝对位置）。 */
export function endOf(ctx: StepCtx): number {
  return ctx.tl.raw.duration();
}

/** 在时间线里写一个回调（at 缺省 = 当前末尾）。 */
export function callAt(ctx: StepCtx, fn: () => void, at?: gsap.Position): void {
  const raw = ctx.tl.raw;
  if (at === undefined) raw.call(fn);
  else raw.call(fn, undefined, at);
}

/** 纯等待（追加到末尾）。 */
export function wait(ctx: StepCtx, seconds: number): void {
  ctx.tl.wait(seconds);
}

/**
 * 排一段鼠标移动（到达 + 可选停顿时长）。
 * 返回逻辑坐标落点：settle 时用同一个点把光标定住，保证三种进入路径一致。
 */
export function mouseMove(
  ctx: StepCtx,
  target: Element | Pt,
  opts: MoveOptions = {},
): Pt {
  const duration = opts.duration ?? 0.7;
  const settlePause = opts.settle ?? 0.15;
  const isEl = target instanceof Element;
  const el = isEl ? target : null;
  const anchor = opts.anchor ?? 'center';
  const fallback = isEl ? anchorOf(ctx, el as Element, anchor) : (target as Pt);
  const raw = ctx.tl.raw;
  const run = (): void => {
    if (el && el.isConnected) {
      void ctx.cursor.moveToEl(el, anchor, { duration, arc: opts.arc });
    } else {
      void ctx.cursor.moveTo(fallback.x, fallback.y, { duration, arc: opts.arc });
    }
  };
  if (opts.at === undefined) {
    raw.call(run);
    raw.to({}, { duration: duration + settlePause });
  } else {
    raw.call(run, undefined, opts.at);
    raw.to({}, { duration: duration + settlePause }, opts.at);
  }
  return fallback;
}

/** 排一次虚拟点击（按压缩放 + 涟漪）。 */
export function mouseClick(
  ctx: StepCtx,
  opts: { ripple?: boolean; hold?: number; at?: number } = {},
): void {
  const raw = ctx.tl.raw;
  const run = (): void => {
    void ctx.cursor.click({ ripple: opts.ripple ?? true });
  };
  const hold = opts.hold ?? 0.2;
  if (opts.at === undefined) {
    raw.call(run);
    raw.to({}, { duration: hold });
  } else {
    raw.call(run, undefined, opts.at);
    raw.to({}, { duration: hold }, opts.at);
  }
}

/**
 * 排一个“迟到的子时间线”：
 * 播放到该点时执行 `make()`（做状态切换）并把它挂到主时间线继续播；
 * 快进 / instant 时创建后直接 snap 到完成态。
 * `hold` 是给这条子时间线预留的主时间线时长。
 */
export function scheduleChild(
  ctx: StepCtx,
  make: () => gsap.core.Timeline,
  hold: number,
): void {
  const raw = ctx.tl.raw;
  raw.call(() => {
    const child = make();
    if (ctx.tl.isInstant || ctx.tl.finished) {
      child.progress(1);
      return;
    }
    attachTimeline(raw, child, raw.time());
  });
  raw.to({}, { duration: Math.max(0, hold) });
}

/** 把子时间线挂到主时间线的绝对时间点（缺省 = 末尾）。 */
export function attachAt(
  ctx: StepCtx,
  child: gsap.core.Timeline,
  at?: gsap.Position,
): void {
  attachTimeline(ctx.tl.raw, child, at);
}

/** 组合多个（子时间线, 位置）为一个停靠时间线（可直接被 attachAt 使用）。 */
export function combined(
  parts: Array<[gsap.core.Timeline, gsap.Position | undefined]>,
): gsap.core.Timeline {
  const host = pageTimeline();
  for (const [child, at] of parts) attachTimeline(host, child, at);
  return host;
}

/** 修改 timeScale（链式返回自身）。 */
export function scaled(child: gsap.core.Timeline, timeScale: number): gsap.core.Timeline {
  child.timeScale(timeScale);
  return child;
}

/** settle 用：把光标定在给定元素 anchor 处（并显示）。 */
export function parkCursorAt(
  ctx: StepCtx,
  target: Element | Pt,
  anchor: CursorAnchor = 'center',
): void {
  const p = target instanceof Element ? anchorOf(ctx, target, anchor) : target;
  ctx.cursor.show();
  ctx.cursor.setPos(p.x, p.y);
}

export function hideCursor(ctx: StepCtx): void {
  ctx.cursor.hide();
  ctx.cursor.setPos(-80, -80);
}
