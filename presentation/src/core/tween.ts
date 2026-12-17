import { gsap } from 'gsap';
import type { TweenTarget, TweenVars } from './timeline';

export { gsap };
export type {
  GsapAnimation,
  GsapTimeline,
  GsapTween,
  TweenPosition,
  TweenTarget,
  TweenVars,
} from './timeline';

/** 常用缓动的语义化别名（各步骤保持一致手感）。 */
export const Ease = {
  enter: 'power3.out',
  exit: 'power2.in',
  move: 'power2.inOut',
  pop: 'back.out(1.6)',
  linear: 'none',
} as const;

/**
 * 独立 tween（不挂在步骤时间线上，无法被快进）。返回 Promise。
 * 注意：会覆盖 vars.onComplete。
 */
export function tween(target: TweenTarget, vars: TweenVars): Promise<void> {
  return new Promise<void>((resolve) => {
    gsap.to(target, {
      ...vars,
      onComplete: () => {
        resolve();
      },
    });
  });
}

/** 独立延时（真实时间，不受快进影响）。 */
export function delay(seconds: number): Promise<void> {
  return new Promise<void>((resolve) => {
    gsap.delayedCall(Math.max(0, seconds), resolve);
  });
}
