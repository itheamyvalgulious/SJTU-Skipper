/**
 * src/steps/scene/_app.ts — 场景（3d）步骤使用的共享应用/图层适配层。
 *
 * 实现在 steps-ui 的 `shared/app.ts` + `shared/layers.ts`：
 * - `getApp(ctx)` / `getShell(ctx)`：应用壳与各视图单例（review / thanks 等）；
 * - `mountTab` / `activateNow` / `showShell` / `hideShell`：页签与整体显隐；
 * - `setLayerMode` / `settleLayerMode`：#ui / #gl 两层的可见性与不透明度。
 *
 * 场景代码只依赖本文件，steps-ui 调整 API 时改动集中在这里。
 */
export {
  getApp,
  getReviewDoc,
  getThanks,
  getShell,
  hideShell,
  mountTab,
  activateNow,
  ensureTab,
  showShell,
  shellVisible,
  type AppRefs,
} from '../shared/app';
export { setLayerMode, settleLayerMode, resetStageTop, type LayerMode } from '../shared/layers';

import { gsap } from 'gsap';
import type { StepCtx } from '../../core/director';
import { getApp, type AppRefs } from '../shared/app';

/**
 * 完全隐藏应用壳。
 *
 * 注意：不能只用 visibility: hidden —— steps-ui 的视图内部大量使用 gsap 的
 * show()/hide()（会给元素写 inline `visibility: visible`），子孙的 visible 会
 * 覆盖祖先的 hidden。用祖先的 opacity: 0（乘法合成，后代无法覆盖）实现隐藏；
 * 同时也不能用 display: none —— steps-ui 的 showApp()/normalizeApp() 只会
 * 写 visibility/opacity，display 会永远留在 none 上，导致后续 UI 步骤黑屏。
 */
export function concealApp(ctx: StepCtx): void {
  const app = getApp(ctx);
  gsap.set(app.wrap, { opacity: 0, visibility: 'hidden' });
}

/** 显示应用壳（opacity 建议传 0 先透明，再用 tween 淡入；此时可正常测量布局）。 */
export function revealApp(ctx: StepCtx, opacity = 1): AppRefs {
  const app = getApp(ctx);
  gsap.set(app.wrap, { visibility: 'visible', opacity, scale: 1, x: 0, y: 0 });
  return app;
}
