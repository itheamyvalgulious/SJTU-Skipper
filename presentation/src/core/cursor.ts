import { gsap } from 'gsap';
import { LOGICAL_HEIGHT, LOGICAL_WIDTH } from './stage';
import type { GsapAnimation } from './timeline';
import type { Point, Scaling } from './scaling';

export type CursorAnchor =
  | 'center'
  | 'top'
  | 'bottom'
  | 'left'
  | 'right'
  | 'top-left'
  | 'top-right'
  | 'bottom-left'
  | 'bottom-right';

export interface MoveOptions {
  /** 秒；缺省按距离自适应（0.35~1.0s） */
  duration?: number;
  ease?: string;
  /** 弧线弯曲比例（0 = 直线），默认 0.16 */
  arc?: number;
}

export interface ClickOptions {
  /** 是否播放涟漪，默认 true */
  ripple?: boolean;
}

export interface DragSelectOptions {
  duration?: number;
  /** 松开后选区停留时间（秒），默认 0.45 */
  hold?: number;
}

export interface CursorOptions {
  scaling?: Scaling;
}

const CURSOR_SVG = `<svg width="26" height="26" viewBox="0 0 26 26" xmlns="http://www.w3.org/2000/svg"><path d="M5 2.6 L5 20.3 L9.7 15.8 L13 22.6 L16.2 21.1 L12.9 14.3 L19.4 14.0 Z" fill="#0b0b0c" stroke="#ffffff" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round"/></svg>`;

interface PendingAnim {
  tween: GsapAnimation | null;
  snap: () => void;
  resolve: () => void;
  settled: boolean;
}

/**
 * 虚拟鼠标（macOS 风格黑色箭头带白描边）。
 *
 * - 坐标为 1920×1080 逻辑坐标（挂在 #cursor 层内，随 #stage 一起缩放）；
 * - `moveTo` 走二次贝塞尔弧线（不是直线匀速）；
 * - `finish()` 会立刻 snap 当前动画并进入 instant 模式（导演"快进"调用），
 *   instant 模式下后续动画直接落到完成态、Promise 立即 resolve。
 */
export class Cursor {
  private readonly layer: HTMLElement;
  private readonly scaling: Scaling | null;
  private readonly root: HTMLDivElement;
  private readonly inner: HTMLDivElement;
  private readonly effects: HTMLDivElement;
  private readonly pending = new Set<PendingAnim>();

  private x = 960;
  private y = 540;
  private innerScale = 1;
  private instant = false;
  private _visible = true;

  constructor(layer: HTMLElement, options: CursorOptions = {}) {
    this.layer = layer;
    this.scaling = options.scaling ?? null;

    this.effects = document.createElement('div');
    this.effects.className = 'vcur-effects';

    this.root = document.createElement('div');
    this.root.className = 'vcur';
    this.inner = document.createElement('div');
    this.inner.className = 'vcur-inner';
    this.inner.innerHTML = CURSOR_SVG;
    this.root.appendChild(this.inner);

    layer.append(this.effects, this.root);
    this.applyPosition();
    this.applyScale();
  }

  get point(): Point {
    return { x: this.x, y: this.y };
  }

  get visible(): boolean {
    return this._visible;
  }

  show(): void {
    this._visible = true;
    this.root.style.visibility = 'visible';
    this.root.style.opacity = '1';
  }

  hide(): void {
    this._visible = false;
    this.root.style.visibility = 'hidden';
    this.root.style.opacity = '0';
  }

  /** 无动画直接定位。 */
  setPos(x: number, y: number): void {
    this.x = x;
    this.y = y;
    this.applyPosition();
  }

  /** 沿贝塞尔弧线移动到逻辑坐标 (x, y)。 */
  moveTo(x: number, y: number, options: MoveOptions = {}): Promise<void> {
    const from = { x: this.x, y: this.y };
    return this.animate(
      () => {
        this.setPos(x, y);
      },
      (done, track) => {
        const dx = x - from.x;
        const dy = y - from.y;
        const dist = Math.hypot(dx, dy);
        if (dist < 0.5) {
          done();
          return;
        }
        const duration = options.duration ?? gsap.utils.clamp(0.35, 1.0, 0.3 + dist / 2200);
        const ease = options.ease ?? 'power2.inOut';
        const bend = Math.min(dist * (options.arc ?? 0.16), 170);
        const nx = -dy / dist;
        const ny = dx / dist;
        const cx = (from.x + x) / 2 + nx * bend;
        const cy = (from.y + y) / 2 + ny * bend;
        const proxy = { t: 0 };
        const tw = gsap.to(proxy, {
          t: 1,
          duration,
          ease,
          onUpdate: () => {
            const t = proxy.t;
            const it = 1 - t;
            this.setPos(
              it * it * from.x + 2 * it * t * cx + t * t * x,
              it * it * from.y + 2 * it * t * cy + t * t * y,
            );
          },
          onComplete: () => {
            done();
          },
        });
        track(tw);
      },
    );
  }

  /** 移动到元素附近（anchor 决定落点在包围盒的哪个位置）。 */
  moveToEl(el: Element, anchor: CursorAnchor = 'center', options: MoveOptions = {}): Promise<void> {
    const p = this.anchorPoint(el, anchor);
    return this.moveTo(p.x, p.y, options);
  }

  /** 按压缩放 + 涟漪。 */
  click(options: ClickOptions = {}): Promise<void> {
    const ripple = options.ripple ?? true;
    return this.animate(
      () => {
        this.setInnerScale(1);
      },
      (done, track) => {
        if (ripple) this.spawnRipple();
        const proxy = { s: 1 };
        const tl = gsap.timeline({
          onComplete: () => {
            done();
          },
        });
        tl.to(
          proxy,
          {
            s: 0.78,
            duration: 0.06,
            ease: 'power2.in',
            onUpdate: () => this.setInnerScale(proxy.s),
          },
          0,
        );
        tl.to(
          proxy,
          {
            s: 1,
            duration: 0.12,
            ease: 'power2.out',
            onUpdate: () => this.setInnerScale(proxy.s),
          },
          0.06,
        );
        track(tl);
      },
    );
  }

  /** 移动 + 点击（演示"用鼠标点某个按钮"的常用组合）。 */
  async clickEl(el: Element, anchor: CursorAnchor = 'center', options: ClickOptions = {}): Promise<void> {
    await this.moveToEl(el, anchor);
    await this.click(options);
  }

  /** 拖拽框选：移动到起点 → 按下 → 拉到终点 → 松开，显示蓝色半透明选区。 */
  async dragSelect(
    from: Point | Element,
    to: Point | Element,
    options: DragSelectOptions = {},
  ): Promise<void> {
    const p0 = this.resolvePoint(from);
    const p1 = this.resolvePoint(to);
    const duration = options.duration ?? 0.55;
    const hold = options.hold ?? 0.45;

    await this.moveTo(p0.x, p0.y, { duration: Math.min(0.45, duration) });
    await this.press(true);

    const rect = document.createElement('div');
    rect.className = 'vcur-select';
    this.applySelectBox(rect, p0, { x: p0.x + 0.001, y: p0.y + 0.001 });
    this.effects.appendChild(rect);

    const grow = this.animate(
      () => {
        this.applySelectBox(rect, p0, p1);
      },
      (done, track) => {
        const proxy = { t: 0 };
        const tw = gsap.to(proxy, {
          t: 1,
          duration,
          ease: 'power1.inOut',
          onUpdate: () => {
            this.applySelectBox(rect, p0, {
              x: p0.x + (p1.x - p0.x) * proxy.t,
              y: p0.y + (p1.y - p0.y) * proxy.t,
            });
          },
          onComplete: () => {
            done();
          },
        });
        track(tw);
      },
    );

    await Promise.all([grow, this.moveTo(p1.x, p1.y, { duration })]);
    await this.press(false);

    // 选区停留后淡出（清理动作为真实时间，不受快进影响）。
    gsap.to(rect, {
      opacity: 0,
      duration: 0.35,
      delay: this.instant ? 0.15 : hold,
      onComplete: () => {
        rect.remove();
      },
    });
  }

  /** 快进：立刻 snap 当前动画，并进入 instant 模式（后续动画直接落完成态）。 */
  finish(): void {
    this.instant = true;
    for (const p of [...this.pending]) {
      p.tween?.kill();
      p.snap();
      this.settlePending(p);
    }
  }

  /** 交给导演在每个步骤开始时重置。 */
  setInstant(value: boolean): void {
    this.instant = value;
  }

  dispose(): void {
    this.finish();
    this.effects.remove();
    this.root.remove();
  }

  private animate(
    snap: () => void,
    build: (done: () => void, track: (anim: GsapAnimation) => void) => void,
  ): Promise<void> {
    if (this.instant) {
      snap();
      return Promise.resolve();
    }
    return new Promise<void>((resolve) => {
      const p: PendingAnim = {
        tween: null,
        snap,
        resolve,
        settled: false,
      };
      this.pending.add(p);
      build(
        () => {
          this.settlePending(p);
        },
        (anim) => {
          p.tween = anim;
        },
      );
    });
  }

  private settlePending(p: PendingAnim): void {
    if (p.settled) return;
    p.settled = true;
    this.pending.delete(p);
    p.resolve();
  }

  private press(down: boolean): Promise<void> {
    const target = down ? 0.85 : 1;
    return this.animate(
      () => {
        this.setInnerScale(target);
      },
      (done, track) => {
        const proxy = { s: this.innerScale };
        const tw = gsap.to(proxy, {
          s: target,
          duration: down ? 0.07 : 0.1,
          ease: 'power2.out',
          onUpdate: () => this.setInnerScale(proxy.s),
          onComplete: () => {
            done();
          },
        });
        track(tw);
      },
    );
  }

  private spawnRipple(): void {
    for (let i = 0; i < 2; i += 1) {
      const el = document.createElement('div');
      el.className = 'vcur-ripple';
      el.style.left = `${this.x}px`;
      el.style.top = `${this.y}px`;
      this.effects.appendChild(el);
      gsap.fromTo(
        el,
        { scale: 0.45, opacity: 0.55 },
        {
          scale: 2.2,
          opacity: 0,
          duration: 0.5,
          delay: i * 0.07,
          ease: 'power2.out',
          onComplete: () => {
            el.remove();
          },
        },
      );
    }
  }

  private resolvePoint(p: Point | Element): Point {
    if (p instanceof Element) return this.anchorPoint(p, 'center');
    return p;
  }

  private anchorPoint(el: Element, anchor: CursorAnchor): Point {
    const r = this.logicalRectOf(el);
    const fx = anchor.includes('left') ? 0 : anchor.includes('right') ? 1 : 0.5;
    const fy = anchor.includes('top') ? 0 : anchor.includes('bottom') ? 1 : 0.5;
    return { x: r.x + r.width * fx, y: r.y + r.height * fy };
  }

  private logicalRectOf(el: Element): { x: number; y: number; width: number; height: number } {
    if (this.scaling) return this.scaling.logicalRect(el);
    const sr = this.layer.getBoundingClientRect();
    const r = el.getBoundingClientRect();
    const sx = LOGICAL_WIDTH / sr.width;
    const sy = LOGICAL_HEIGHT / sr.height;
    return {
      x: (r.left - sr.left) * sx,
      y: (r.top - sr.top) * sy,
      width: r.width * sx,
      height: r.height * sy,
    };
  }

  private applySelectBox(
    rect: HTMLElement,
    a: Point,
    b: Point,
  ): void {
    const x = Math.min(a.x, b.x);
    const y = Math.min(a.y, b.y);
    const w = Math.max(2, Math.abs(b.x - a.x));
    const h = Math.max(2, Math.abs(b.y - a.y));
    rect.style.left = `${x}px`;
    rect.style.top = `${y}px`;
    rect.style.width = `${w}px`;
    rect.style.height = `${h}px`;
  }

  private applyPosition(): void {
    this.root.style.transform = `translate3d(${this.x}px, ${this.y}px, 0)`;
  }

  private setInnerScale(s: number): void {
    this.innerScale = s;
    this.applyScale();
  }

  private applyScale(): void {
    this.inner.style.transform = `scale(${this.innerScale})`;
  }
}
