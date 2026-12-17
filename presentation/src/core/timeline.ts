import { gsap } from 'gsap';

export type GsapTimeline = ReturnType<typeof gsap.timeline>;
export type GsapTween = ReturnType<typeof gsap.to>;
export type GsapAnimation = GsapTimeline | GsapTween;
export type TweenTarget = Parameters<typeof gsap.to>[0];
export type TweenVars = Parameters<typeof gsap.to>[1];
export type TweenPosition = string | number;

/**
 * 步骤动画时间线（对 gsap.core.Timeline 的薄封装）。
 *
 * 约定：
 * - 默认 paused：把本步骤所有动画**一次性**组合到 tl 上，然后只 `await tl.play()`；
 * - `finish()` 供导演的"快进"使用：progress(1) 瞬间到达完成态；
 * - instant 模式（后退/跳转）下 `play()` 直接 snap 到完成态，不播放动画；
 * - `play()` 之后不要再追加动画（会有 console.warn）。
 */
export class Timeline {
  /** 底层 gsap 时间线（需要 gsap 原生能力时直接使用）。 */
  readonly raw: GsapTimeline;

  private instant = false;
  private done = false;
  private playStarted = false;
  private warned = false;
  private resolvePlay: (() => void) | null = null;
  private playPromise: Promise<void> | null = null;

  constructor() {
    this.raw = gsap.timeline({ paused: true, onComplete: () => this.handleComplete() });
  }

  get finished(): boolean {
    return this.done;
  }

  get isInstant(): boolean {
    return this.instant;
  }

  get duration(): number {
    return this.raw.duration();
  }

  get progress(): number {
    return this.raw.progress();
  }

  /** 立即完成模式：play() 时直接 snap 到完成态。 */
  setInstant(value: boolean): void {
    this.instant = value;
  }

  to(target: TweenTarget, vars: TweenVars, position?: TweenPosition): this {
    this.beforeAdd();
    if (position === undefined) this.raw.to(target, vars);
    else this.raw.to(target, vars, position);
    return this;
  }

  from(target: TweenTarget, vars: TweenVars, position?: TweenPosition): this {
    this.beforeAdd();
    if (position === undefined) this.raw.from(target, vars);
    else this.raw.from(target, vars, position);
    return this;
  }

  fromTo(
    target: TweenTarget,
    fromVars: TweenVars,
    toVars: TweenVars,
    position?: TweenPosition,
  ): this {
    this.beforeAdd();
    if (position === undefined) this.raw.fromTo(target, fromVars, toVars);
    else this.raw.fromTo(target, fromVars, toVars, position);
    return this;
  }

  set(target: TweenTarget, vars: TweenVars, position?: TweenPosition): this {
    this.beforeAdd();
    if (position === undefined) this.raw.set(target, vars);
    else this.raw.set(target, vars, position);
    return this;
  }

  /** 在时间线当前位置挂一个副作用回调（会随快进一起触发）。 */
  add(fn: () => void): this {
    this.beforeAdd();
    this.raw.call(fn);
    return this;
  }

  /** 纯等待（不改变任何对象）。 */
  wait(seconds: number): this {
    this.beforeAdd();
    this.raw.to({}, { duration: Math.max(0, seconds) });
    return this;
  }

  label(name: string): this {
    this.raw.addLabel(name);
    return this;
  }

  /**
   * 播放。resolve 条件：自然播放完成、被 finish()/instant 快进到完成态。
   */
  play(): Promise<void> {
    this.playStarted = true;
    if (this.instant || this.done) {
      // 快进/立即完成：把已登记的动画全部 snap 到终点。
      this.raw.progress(1);
      if (!this.done) this.handleComplete();
      return Promise.resolve();
    }
    if (!this.playPromise) {
      this.playPromise = new Promise<void>((resolve) => {
        this.resolvePlay = resolve;
      });
    }
    this.raw.play();
    return this.playPromise;
  }

  /** 快进到完成态（导演的"点击快进"入口）。 */
  finish(): void {
    this.instant = true;
    if (!this.done) {
      this.raw.progress(1);
      if (!this.done) this.handleComplete();
    }
  }

  kill(): void {
    this.raw.kill();
    this.handleComplete();
  }

  private beforeAdd(): void {
    if (this.playStarted && !this.instant && !this.warned) {
      this.warned = true;
      console.warn(
        '[timeline] 在 play() 之后又追加了动画：请把所有动画一次性组合完，再统一 await tl.play()。',
      );
    }
  }

  private handleComplete(): void {
    if (this.done) return;
    this.done = true;
    const resolve = this.resolvePlay;
    this.resolvePlay = null;
    resolve?.();
  }
}
