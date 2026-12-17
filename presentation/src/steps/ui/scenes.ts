/* ==========================================================================
   UI 步骤共用的“场景”工具：应用出场/黑幕转场、笔记文档换页、壳状态归一
   ========================================================================== */
import { gsap } from 'gsap';
import type { StepCtx } from '../../core/director';
import { pageTimeline } from '../../ui/pages';
import type { FullNotesView } from '../../ui/notes';
import type { ShellLayout, RightTab } from '../../ui/shell';
import { attachTimeline } from '../../ui/timeline-utils';
import {
  activateNow,
  ensureTab,
  getApp,
  getDoc,
  mountTab,
  tabEl,
  type AppRefs,
  type DocId,
} from '../shared/app';
import { clearForeignOverlays, resetStageTop, setLayerMode } from '../shared/layers';
import { callAt } from './flow';

/** 平滑展开/收起左右栏（p2-shell 实际签名：animateLayout(target, { duration })）。 */
export function animateShellLayout(
  shell: AppRefs['shell'],
  layout: ShellLayout,
  duration = 0.36,
): gsap.core.Timeline {
  return shell.animateLayout(layout, { duration });
}

/* --------------------------------------------------- 完整笔记环境缓滚桥接 */

type AmbientFullNotes = FullNotesView & {
  startAmbientScroll?(pxPerSec?: number): void;
  stopAmbientScroll?(): void;
};

/** 启动完整笔记正文的持续极缓向下滚动（视图尚未提供该方法时为无害空操作）。 */
export function startFullAmbientScroll(full: FullNotesView, pxPerSec = 32): void {
  (full as AmbientFullNotes).startAmbientScroll?.(pxPerSec);
}

/** 停止完整笔记正文的持续缓滚。 */
export function stopFullAmbientScroll(full: FullNotesView): void {
  (full as AmbientFullNotes).stopAmbientScroll?.();
}

/** 基础进入：清掉外部残留（变换 / 层模式 / 壳的整体状态）；返回共享应用。 */
export function enterBase(ctx: StepCtx, opts: { veil?: boolean } = {}): AppRefs {
  const app = getApp(ctx);
  clearForeignOverlays(ctx);
  resetStageTop(ctx);
  setLayerMode(ctx, 'ui');
  normalizeShell(app);
  gsap.set(app.wrap, { visibility: 'visible', opacity: 1, scale: 1 });
  gsap.set(app.coverWrap, { opacity: 0, visibility: 'hidden' });
  gsap.set(app.veil, { opacity: opts.veil ? 1 : 0, visibility: opts.veil ? 'visible' : 'hidden' });
  return app;
}

/**
 * 把壳的“整体状态”复位（幂等）：
 * 3d 步骤可能把壳淡出 / 进全屏 / 留下飞行中的元素，直接跳回来时要能恢复。
 */
export function normalizeShell(app: AppRefs): void {
  app.shell.setFullscreen(false);
  app.shell.settleExitFullscreen();
  const windowEl = app.shell.el.querySelector<HTMLElement>('.sk-shell__window');
  if (windowEl) windowEl.style.opacity = '';
  const exitBtn = app.shell.el.querySelector<HTMLElement>('[data-anchor="exit-fullscreen"]');
  if (exitBtn) exitBtn.style.opacity = '';
}

export function showApp(app: AppRefs): void {
  gsap.set(app.wrap, { visibility: 'visible' });
}

export function hideApp(app: AppRefs): void {
  gsap.set(app.wrap, { visibility: 'hidden' });
}

/** 冷启动进入 ui-intro：应用从略小、微透明处浮现（封面在其上方淡出）。 */
export function composeAppIntro(ctx: StepCtx, app: AppRefs, scaleFrom = 1.045): void {
  gsap.set(app.wrap, {
    visibility: 'visible',
    opacity: 0,
    scale: scaleFrom,
    transformOrigin: '50% 46%',
  });
  ctx.tl.to(
    app.wrap,
    { opacity: 1, scale: 1, duration: 1.05, ease: 'power3.out' },
    0.15,
  );
}

/** 从暗处淡入（3d → 核心功能的入口）：黑幕淡出 + 应用轻微放大回位。 */
export function composeVeilIn(ctx: StepCtx, app: AppRefs, opts: { fade?: number } = {}): void {
  const fade = opts.fade ?? 0.8;
  gsap.set(app.wrap, { visibility: 'visible', scale: 1.03, transformOrigin: '50% 50%' });
  gsap.set(app.veil, { opacity: 1, visibility: 'visible' });
  ctx.tl.to(app.wrap, { scale: 1, duration: fade + 0.35, ease: 'power3.out' }, 0);
  ctx.tl.to(app.veil, { opacity: 0, duration: fade, ease: 'power2.inOut' }, 0);
  callAt(ctx, () => gsap.set(app.veil, { visibility: 'hidden' }), fade + 0.05);
}

/* ------------------------------------------------------------ 笔记文档页 */

interface DocMounts {
  page: HTMLElement;
  body: HTMLElement;
}

const docMounts = new WeakMap<AppRefs, DocMounts>();

/** “笔记”页签里的文档宿主（懒创建）。 */
export function docMountsOf(app: AppRefs): DocMounts {
  let mounts = docMounts.get(app);
  if (!mounts) {
    const page = document.createElement('div');
    page.className = 'su-page su-doc-host';
    const body = document.createElement('div');
    body.className = 'su-doc-body';
    page.appendChild(body);
    mounts = { page, body };
    docMounts.set(app, mounts);
  }
  return mounts;
}

function docBody(app: AppRefs): HTMLElement {
  return docMountsOf(app).body;
}

/** 确保“笔记”页签存在并把文档宿主挂上去（不激活）。 */
export function mountDocTab(app: AppRefs): void {
  const mounts = docMountsOf(app);
  const t = app.shell.hasTab('笔记')
    ? null
    : app.shell.openTab('笔记', { activate: false, closable: false, wide: true });
  if (t) t.progress(1);
  app.shell.mountPage('笔记', mounts.page);
  ensureTab(app, '笔记', { wide: true });
}

/** 同步显示并挂载当前文档（幂等；enter 起始态与 settle 用）。 */
export function showDocNow(ctx: StepCtx, app: AppRefs, id: DocId): ReturnType<typeof getDoc> {
  mountDocTab(app);
  const body = docBody(app);
  const doc = getDoc(ctx, id);
  gsap.killTweensOf(doc.el);
  body.replaceChildren(doc.el);
  // 绝不能把 display 覆盖成 block：.pg-note 依赖 CSS 的 display:grid / .pg-intro 的
  // display:flex 维持宽屏双栏与居中布局（inline display 会破坏 @container 布局）。
  doc.el.style.removeProperty('display');
  gsap.set(doc.el, {
    opacity: 1,
    x: 0,
    y: 0,
    visibility: 'visible',
  });
  return doc;
}

/** 同步切换当前文档（幂等；settle 用）。 */
export function setDocNow(ctx: StepCtx, app: AppRefs, id: DocId): void {
  showDocNow(ctx, app, id);
}

export interface DocTransitionOptions {
  /** 旧页淡出 + 微左移的时长（秒） */
  outDuration?: number;
  /** 新页淡入 + 微右移回位的时长（秒） */
  inDuration?: number;
  /** 旧页完全卸载后再平滑切换布局（例如 left+center → center-only） */
  layout?: ShellLayout;
  layoutDuration?: number;
}

export interface DocTransition {
  timeline: gsap.core.Timeline;
  /** 旧页卸载完成的时间点（layout 动画开始处） */
  outEnd: number;
  /** layout 动画完成、新页开始滑入的时间点 */
  inAt: number;
}

/**
 * 平滑换页（无假点击、无残影）：
 *   1) 旧页先淡出 + 微左移，然后从 DOM 卸载；
 *   2) 旧页完全消失后再平滑收起/切换布局（绝不在旧卡片可见时缩窄主区，
 *      避免其跳到右侧瞬间放大）；
 *   3) 新页从右侧微移 + 淡入。
 * 返回时间点供调用方在 inAt 之后排新页的 reveal 动画。
 */
export function transitionDoc(
  ctx: StepCtx,
  app: AppRefs,
  id: DocId,
  opts: DocTransitionOptions = {},
): DocTransition {
  mountDocTab(app);
  const body = docBody(app);
  const nextDoc = getDoc(ctx, id);
  const old = body.firstElementChild as HTMLElement | null;
  const t = pageTimeline();
  const outDur = opts.outDuration ?? 0.32;
  const inDur = opts.inDuration ?? 0.5;
  const layoutDur = opts.layoutDuration ?? 0.36;

  // 只保留旧页；清理其它残留节点
  for (const child of Array.from(body.children)) {
    if (child !== old) child.remove();
  }
  // 同一元素（极少见）：清空后按“无旧页”处理
  let prev: HTMLElement | null = old;
  if (prev === nextDoc.el) {
    prev.remove();
    prev = null;
  }

  let at = 0;
  if (prev) {
    t.to(prev, { opacity: 0, x: -28, duration: outDur, ease: 'power2.in' }, 0);
    t.call(
      () => {
        if (prev?.parentElement === body) prev.remove();
        if (prev) gsap.set(prev, { clearProps: 'opacity,transform,visibility' });
      },
      undefined,
      outDur,
    );
    at = outDur;
  }
  const outEnd = at;

  if (opts.layout && app.shell.getLayout() !== opts.layout) {
    const layoutTl = animateShellLayout(app.shell, opts.layout, layoutDur);
    attachTimeline(t, layoutTl, at);
    at += layoutDur;
  }
  const inAt = at;

  // 新页先在 DOM 里待命（display:none 不参与布局），到 inAt 才显形并滑入
  if (nextDoc.el.parentElement === body) nextDoc.el.remove();
  body.appendChild(nextDoc.el);
  gsap.set(nextDoc.el, { display: 'none', opacity: 1, x: 0, y: 0 });

  t.call(
    () => {
      // 恢复页面自身的 CSS display（.pg-note = grid 双栏、.pg-intro = flex 居中），
      // 不能写成 display:block，否则会覆盖 style 表导致单列塌陷。
      nextDoc.el.style.removeProperty('display');
      gsap.set(nextDoc.el, {
        opacity: 0,
        x: 30,
        y: 0,
        visibility: 'visible',
      });
    },
    undefined,
    inAt,
  );
  const inTl = pageTimeline();
  inTl.fromTo(
    nextDoc.el,
    { opacity: 0, x: 30 },
    { opacity: 1, x: 0, duration: inDur, ease: 'power3.out', immediateRender: false },
    0,
  );
  attachTimeline(t, inTl, inAt + 0.001);

  return { timeline: t, outEnd, inAt };
}

/** 旧接口兼容：返回平滑换页时间线（不再使用残影叠层）。 */
export function docSwapTimeline(
  ctx: StepCtx,
  app: AppRefs,
  id: DocId,
  opts: DocTransitionOptions = {},
): gsap.core.Timeline {
  return transitionDoc(ctx, app, id, opts).timeline;
}

export interface ShellState {
  layout: ShellLayout;
  rightTab?: RightTab;
  /** 需要保持激活的页签 */
  activeTab: string;
  /** 期望存在的页签全集（按出现顺序）；其余的会被关闭（深链/后退时保持一致） */
  tabs?: string[];
}

/**
 * 把壳恢复到一个确定的完成态（之后各视图再叠自己的 settle）。
 * - `tabs` 给定时：关闭多余的页签、创建缺少的页签（保证三条进入路径的标签栏一致）。
 */
export function settleShell(app: AppRefs, state: ShellState): void {
  app.shell.settle();
  if (state.tabs) syncTabs(app, state.tabs);
  app.shell.setLayout(state.layout);
  if (state.rightTab) app.shell.setRightTab(state.rightTab);
  activateNow(app, state.activeTab);
}

/** 把页签集合收敛到 `titles`（顺序按 titles；多余关闭，缺少新建）。 */
export function syncTabs(app: AppRefs, titles: string[]): void {
  const existing = app.shell.el.querySelectorAll<HTMLElement>('[data-tabs] .sk-tab');
  for (const tab of Array.from(existing)) {
    const title = tab.dataset.page;
    if (title && !titles.includes(title)) {
      app.shell.closeTab(title).progress(1);
    }
  }
  for (const title of titles) ensureTab(app, title);
  // 保证标签栏顺序与期望一致（ensureTab 是“追加”语义）
  const list = app.shell.centerTabs;
  for (const title of titles) {
    const tab = tabEl(app, title);
    if (tab && tab.parentElement === list) list.appendChild(tab);
  }
}

/** 把某页签先藏起来，点击后再滑入（模拟“新页签被打开”）。 */
export function hideTabForLater(app: AppRefs, title: string): void {
  const tab = tabEl(app, title);
  if (tab) gsap.set(tab, { opacity: 0, x: -14, visibility: 'hidden' });
}

/** 页签滑入动画（与 shell.openTab 的新页签进场一致）。 */
export function tabInTimeline(app: AppRefs, title: string): gsap.core.Timeline {
  const t = pageTimeline();
  const tab = tabEl(app, title);
  if (tab) {
    t.fromTo(
      tab,
      { opacity: 0, x: -14, visibility: 'hidden' },
      { opacity: 1, x: 0, visibility: 'visible', duration: 0.4, ease: 'power3.out', immediateRender: false },
      0,
    );
  }
  return t;
}

/** 清掉页签上的临时内联样式（settle 用）。 */
export function clearTabOverrides(app: AppRefs, title: string): void {
  const tab = tabEl(app, title);
  if (tab) gsap.set(tab, { clearProps: 'opacity,transform,visibility,width,marginRight' });
}

/** 给主时间线追加“切布局 + 切页签”的组合（点击后的反应）。 */
export function layoutTabTimeline(
  app: AppRefs,
  opts: { layout?: ShellLayout; duration?: number; activateTab?: string; at?: number },
): gsap.core.Timeline {
  const t = pageTimeline();
  const at = opts.at ?? 0;
  if (opts.layout) {
    attachTimeline(t, animateShellLayout(app.shell, opts.layout, opts.duration ?? 0.36), at);
  }
  if (opts.activateTab) {
    attachTimeline(t, app.shell.activateTab(opts.activateTab), at + 0.05);
  }
  return t;
}

export { mountTab };
