/* ==========================================================================
   步骤图层工具（ui 步骤与 3d 步骤共用）
   --------------------------------------------------------------------------
   - `setLayerMode`：#ui / #gl 两个图层的可见性与不透明度（可带淡入时长，
     动画会挂进 ctx.tl，可被快进 / instant 直达完成态）；
   - 切换原则（#16 全站切页黑屏根治）：**新层先渲染就位，旧层再淡出**——
     打开 / 淡入 #gl 前先同步 stage.renderNow()，绝不在同一个 callback 里
     隐藏 #ui 又让 #gl 呈空白缓冲；淡入淡出采用平滑的先后交叉过渡；
   - `resetStageTop`：清掉外部（3d 步骤）在 #ui / #gl 上留下的变换；
   - `setOverlay`：overlay 图层（字幕/标题）的极简写入工具。
   ========================================================================== */
import { gsap } from 'gsap';
import type { StepCtx } from '../../core/director';
import { attachTimeline } from '../../ui/timeline-utils';

export type LayerMode = 'ui' | 'gl' | 'both';

export interface SetLayerModeOptions {
  /** 淡入/淡出时长（秒）；0 或缺省 = 立即切换 */
  fade?: number;
  /** fade > 0 时挂到 ctx.tl 的时间点（默认挂在末尾） */
  at?: gsap.Position;
}

interface LayerEls {
  ui: HTMLElement;
  gl: HTMLCanvasElement;
}

function layerEls(ctx: StepCtx): LayerEls {
  return { ui: ctx.ui, gl: ctx.stage.canvas };
}

/** 在显示 / 淡入 WebGL 层之前，同步把当前场景渲染到画布（缓冲绝不为空）。 */
function renderGlReady(ctx: StepCtx): void {
  try {
    ctx.stage.renderNow();
  } catch (err) {
    console.warn('[layers] renderNow 失败', err);
  }
}

function applyLayerOpacity(ctx: StepCtx, els: LayerEls, mode: LayerMode): void {
  const uiOn = mode !== 'gl';
  const glOn = mode !== 'ui';
  if (glOn) {
    // 先把 WebGL 新帧渲染到位并显示，再隐藏旧 UI 层（同一同步 tick，不会出现空白帧）
    renderGlReady(ctx);
    gsap.set(els.gl, { opacity: 1, visibility: 'visible' });
  }
  if (uiOn) {
    gsap.set(els.ui, { opacity: 1, visibility: 'visible' });
  } else {
    gsap.set(els.ui, { opacity: 0, visibility: 'hidden' });
  }
  if (!glOn) {
    gsap.set(els.gl, { opacity: 0, visibility: 'hidden' });
  }
}

/**
 * 控制 #ui / #gl 的显示：
 * - `'ui'`：DOM 界面可见，WebGL 层隐藏（纯 UI 步骤、拉远前释放 GPU）；
 * - `'gl'`：只显示 WebGL（3D 步骤）；
 * - `'both'`：两层都可见（例如 UI 贴在 3D “屏幕”上的衔接段）。
 *
 * 带 `fade` 时动画挂到 `ctx.tl`（默认末尾），快进 / instant 会 snap 到完成态。
 * 交叉淡入淡出：新层先用 65% 时长淡入，旧层从 25% 处开始用 75% 时长淡出，
 * 总时长恰为 `fade`；任何向 #gl 的切换都会先 renderNow()。
 */
export function setLayerMode(
  ctx: StepCtx,
  mode: LayerMode,
  options: SetLayerModeOptions = {},
): void {
  const els = layerEls(ctx);
  const fade = options.fade ?? 0;
  if (fade <= 0) {
    applyLayerOpacity(ctx, els, mode);
    return;
  }

  const uiOp = mode === 'gl' ? 0 : 1;
  const glOp = mode === 'ui' ? 0 : 1;

  // 淡入前先可见（同时清掉旧淡出留下的 visibility:hidden）
  if (uiOp > 0) gsap.set(els.ui, { visibility: 'visible' });
  if (glOp > 0) {
    renderGlReady(ctx); // 新 WebGL 帧先渲染到位，绝不让空缓冲淡入
    gsap.set(els.gl, { visibility: 'visible' });
  }

  const t = gsap.timeline({ paused: true });
  const inDur = fade * 0.65;
  const outDur = fade * 0.75;
  const outAt = fade * 0.25;

  if (uiOp > 0 && glOp > 0) {
    // both：两层一起淡入
    t.to(els.ui, { opacity: 1, duration: fade * 0.8, ease: 'power2.out' }, 0);
    t.to(els.gl, { opacity: 1, duration: fade * 0.8, ease: 'power2.out' }, 0);
  } else if (glOp > 0) {
    // ui → gl：先让已渲染好的 gl 淡入，再让 ui 淡出
    t.to(els.gl, { opacity: 1, duration: inDur, ease: 'power2.out' }, 0);
    t.to(els.ui, { opacity: 0, duration: outDur, ease: 'power2.inOut' }, outAt);
  } else if (uiOp > 0) {
    // gl → ui：先让 DOM 界面淡入，再让 gl 淡出
    t.to(els.ui, { opacity: 1, duration: inDur, ease: 'power2.out' }, 0);
    t.to(els.gl, { opacity: 0, duration: outDur, ease: 'power2.inOut' }, outAt);
  } else {
    t.to([els.ui, els.gl], { opacity: 0, duration: fade, ease: 'power2.inOut' }, 0);
  }

  t.call(() => {
    if (uiOp === 0) gsap.set(els.ui, { visibility: 'hidden' });
    if (glOp === 0) gsap.set(els.gl, { visibility: 'hidden' });
  });
  attachTimeline(ctx.tl.raw, t, options.at);
}

/** 立即把两层设为某模式的完成态（settle 用）。 */
export function settleLayerMode(ctx: StepCtx, mode: LayerMode): void {
  applyLayerOpacity(ctx, layerEls(ctx), mode);
}

/** 清掉外部步骤留在 #ui / #gl 上的 transform / filter（进入自己的步骤时调用）。 */
export function resetStageTop(ctx: StepCtx): void {
  const els = layerEls(ctx);
  gsap.set([els.ui, els.gl], { clearProps: 'transform,transformOrigin,filter' });
}

/** 写 overlay 图层（字幕/标题）：字符串按 HTML 写入，null 清空。 */
export function setOverlay(ctx: StepCtx, content: string | HTMLElement | null): void {
  if (content === null) {
    ctx.overlay.replaceChildren();
    return;
  }
  if (typeof content === 'string') {
    ctx.overlay.innerHTML = content;
  } else {
    ctx.overlay.replaceChildren(content);
  }
}

/**
 * 清理“外来的” DOM 覆盖层（约定：3d 步骤挂到 #ui / #overlay 的元素带 `data-owner="3d"`）。
 *
 * - #ui 只属于应用壳：非 `.su-app/.su-veil/.su-cover` 的子节点一律移除；
 * - #overlay：移除 `data-owner="3d"` 或 `step3d-` 前缀类名的子节点（如 3d 的退出全屏按钮）。
 *
 * 用于“从 3D 步骤 G 菜单直跳 / ← 回退”到 UI 步骤时兜底，防止 3d 的 DOM 残留在界面上。
 */
export function clearForeignOverlays(ctx: StepCtx): void {
  const shellClasses = ['su-app', 'su-veil', 'su-cover'];
  for (const el of Array.from(ctx.ui.children)) {
    if (shellClasses.some((name) => el.classList.contains(name))) continue;
    el.remove();
  }
  for (const el of Array.from(ctx.overlay.children)) {
    if (!(el instanceof HTMLElement)) continue;
    const owned = el.dataset.owner === '3d';
    const byClass = Array.from(el.classList).some((name) => name.startsWith('step3d-'));
    if (owned || byClass) el.remove();
  }
}
