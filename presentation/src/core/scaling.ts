import { LOGICAL_HEIGHT, LOGICAL_WIDTH } from './stage';

export interface Point {
  x: number;
  y: number;
}

export interface LogicalRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

/**
 * #stage 的 1920×1080 逻辑坐标系统：
 * 视口等比缩放 + 黑边居中，并提供屏幕坐标 → 逻辑坐标的换算。
 */
export interface Scaling {
  readonly element: HTMLElement;
  /** 当前缩放系数（逻辑像素 → CSS 像素） */
  readonly scale: number;
  update(): void;
  /** 视口/屏幕坐标 → 1920×1080 逻辑坐标 */
  logicalFromClient(clientX: number, clientY: number): Point;
  /** 任意 DOM 元素 → 逻辑坐标下的包围盒 */
  logicalRect(el: Element): LogicalRect;
  /** 任意 DOM 元素 → 逻辑坐标下的中心点 */
  elementCenter(el: Element): Point;
  dispose(): void;
}

export function setupScaling(stageEl: HTMLElement): Scaling {
  let scale = 1;

  const update = (): void => {
    scale = Math.min(
      window.innerWidth / LOGICAL_WIDTH,
      window.innerHeight / LOGICAL_HEIGHT,
    );
    stageEl.style.transform = `translate(-50%, -50%) scale(${scale})`;
    stageEl.style.setProperty('--stage-scale', String(scale));
  };

  update();
  window.addEventListener('resize', update);
  window.addEventListener('orientationchange', update);

  const logicalFromClient = (clientX: number, clientY: number): Point => {
    const rect = stageEl.getBoundingClientRect();
    return {
      x: ((clientX - rect.left) / rect.width) * LOGICAL_WIDTH,
      y: ((clientY - rect.top) / rect.height) * LOGICAL_HEIGHT,
    };
  };

  const logicalRect = (el: Element): LogicalRect => {
    const sr = stageEl.getBoundingClientRect();
    const r = el.getBoundingClientRect();
    const sx = LOGICAL_WIDTH / sr.width;
    const sy = LOGICAL_HEIGHT / sr.height;
    return {
      x: (r.left - sr.left) * sx,
      y: (r.top - sr.top) * sy,
      width: r.width * sx,
      height: r.height * sy,
    };
  };

  const elementCenter = (el: Element): Point => {
    const r = logicalRect(el);
    return { x: r.x + r.width / 2, y: r.y + r.height / 2 };
  };

  return {
    element: stageEl,
    get scale() {
      return scale;
    },
    update,
    logicalFromClient,
    logicalRect,
    elementCenter,
    dispose() {
      window.removeEventListener('resize', update);
      window.removeEventListener('orientationchange', update);
    },
  };
}
