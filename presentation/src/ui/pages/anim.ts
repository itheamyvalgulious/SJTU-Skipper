/* ==========================================================================
   页面模块共用动画工具（ui-pages 组）
   --------------------------------------------------------------------------
   关于时间线：本目录所有动画工厂都返回这里创建的 **停靠时间线**，而不是
   `gsap.timeline({ paused: true })`。原因（gsap 3.15 实测）：
   - GSAP 不会推进挂在其它时间线下的 paused 子时间线；
   - 更糟的是父时间线首次渲染时会把 paused 子时间线当成 0 长度，
     因此 `parent.add(child); parent.play()` 这一常见编排写法会让动画完全不播。

   停靠时间线：创建时非 paused（可被任何父时间线正常驱动），但先挂到一个
   “永远暂停的停车位”上，所以绝不会自己播放。用法与 paused 时间线完全一致：
     const tl = pageTimeline();        // 组合动画，不会自动播放
     parent.add(tl);                   // ← 直接 add 即可，父时间线播放时它就会播
   `tl.play()` / `tl.restart()` / `tl.resume()` 直接播放时会自动从停车位脱钩。
   注意 tween 也要立刻 add 进时间线（本文件里的工厂都这样用），否则会自己跑。
   ========================================================================== */
import { gsap } from 'gsap';

export const EASE = {
  /** 进场 */
  enter: 'power3.out',
  /** 位移 / 形变 */
  move: 'power2.inOut',
  /** 退场 */
  exit: 'power2.in',
} as const;

let parkSlot: gsap.core.Timeline | null = null;

function parking(): gsap.core.Timeline {
  if (!parkSlot) parkSlot = gsap.timeline({ paused: true });
  return parkSlot;
}

/** 创建一个停靠时间线（见文件头注释）。 */
export function pageTimeline(): gsap.core.Timeline {
  const slot = parking();
  const tl = gsap.timeline();
  slot.add(tl);

  const nativePlay = tl.play.bind(tl) as (
    from?: gsap.Position | null,
    suppressEvents?: boolean,
  ) => gsap.core.Timeline;
  const nativePaused = tl.paused.bind(tl) as (value?: boolean) => unknown;
  const release = (): void => {
    if (tl.parent === slot) gsap.globalTimeline.add(tl);
  };

  tl.play = function (from?: gsap.Position | null, suppressEvents?: boolean) {
    release();
    return nativePlay(from ?? null, suppressEvents);
  } as gsap.core.Timeline['play'];

  tl.paused = function (this: gsap.core.Timeline, value?: boolean): unknown {
    if (arguments.length === 0) return nativePaused();
    if (value === false) release();
    return nativePaused(value);
  } as unknown as gsap.core.Timeline['paused'];

  return tl;
}

/** 隐藏初始态（settle 前的默认状态）。 */
export function hide(targets: gsap.TweenTarget, y = 28): void {
  gsap.set(targets, { opacity: 0, y, visibility: 'hidden' });
}

/** 显示终态（幂等，settle 用）。 */
export function show(targets: gsap.TweenTarget): void {
  gsap.set(targets, { opacity: 1, y: 0, visibility: 'visible' });
}

/** 列表错落进场（返回 tween，调用方 add 进时间线）。 */
export function staggerUp(
  targets: gsap.TweenTarget,
  opts: { y?: number; duration?: number; stagger?: number } = {},
): gsap.core.Tween {
  return gsap.fromTo(
    targets,
    { opacity: 0, y: opts.y ?? 34, visibility: 'visible' },
    {
      opacity: 1,
      y: 0,
      duration: opts.duration ?? 0.72,
      ease: EASE.enter,
      stagger: opts.stagger ?? 0.1,
      immediateRender: false,
    },
  );
}

/** 单元素淡入上浮（返回 tween，调用方 add 进时间线）。 */
export function riseIn(
  target: gsap.TweenTarget,
  opts: { y?: number; duration?: number; delay?: number } = {},
): gsap.core.Tween {
  return gsap.fromTo(
    target,
    { opacity: 0, y: opts.y ?? 28, visibility: 'visible' },
    {
      opacity: 1,
      y: 0,
      duration: opts.duration ?? 0.72,
      delay: opts.delay ?? 0,
      ease: EASE.enter,
      immediateRender: false,
    },
  );
}

export interface CountUpSpec {
  el: HTMLElement;
  value: number;
  decimals?: number;
  prefix?: string;
  suffix?: string;
  duration?: number;
  /** 千分位分隔 */
  group?: boolean;
}

function formatNumber(value: number, decimals: number, group: boolean): string {
  const fixed = value.toFixed(decimals);
  if (!group) return fixed;
  const [int, frac] = fixed.split('.');
  const withSeparators = int.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return frac ? `${withSeparators}.${frac}` : withSeparators;
}

/** 直接写入某个数值文本（settle 也用它，保证终值一致）。 */
export function writeCount(spec: CountUpSpec, value: number): void {
  const decimals = spec.decimals ?? 0;
  spec.el.textContent = `${spec.prefix ?? ''}${formatNumber(
    value,
    decimals,
    spec.group ?? false,
  )}${spec.suffix ?? ''}`;
}

/** 数值滚动 tween（调用方 add 进时间线，可被快进/回退）。 */
export function countUp(spec: CountUpSpec): gsap.core.Tween {
  const state = { v: 0 };
  writeCount(spec, 0);
  return gsap.to(state, {
    v: spec.value,
    duration: spec.duration ?? 1.15,
    ease: 'power2.out',
    onUpdate: () => writeCount(spec, state.v),
    onComplete: () => writeCount(spec, spec.value),
  });
}

/** 把文本拆成逐字符 span（只用于短句点睛）。 */
export function charSpans(text: string, className = 'pg-ch'): HTMLElement {
  const host = document.createElement('span');
  host.className = 'pg-chars';
  for (const ch of text) {
    const span = document.createElement('span');
    span.className = className;
    span.textContent = ch === ' ' ? '\u00a0' : ch;
    host.appendChild(span);
  }
  return host;
}
