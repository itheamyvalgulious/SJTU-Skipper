/* ==========================================================================
   共享的 Skipper 应用壳 + 各视图的懒加载单例（ui 步骤与 3d 步骤共用）
   --------------------------------------------------------------------------
   设计：
   - 第一次 `getApp(ctx)` 时创建（只创建壳，不创建任何视图）：
       #ui
       ├─ .su-app        ← 应用壳（浏览器外框 + Skipper 三栏界面），可整体淡入/缩放
       ├─ .su-veil       ← 黑幕（3d → UI 的“从暗处淡入”转场用）
       └─ .su-cover      ← 封面包裹层（z 最高）
   - 各视图（course / seg / full / ask / manim / doc 三页 / review / thanks / progress）
     通过 get* 懒创建并挂到对应页签；视图只创建一次、长期复用，重建成本为零。
   - 页签工具（ensureTab / mountTab / activateNow）供两边的步骤共用。
   ========================================================================== */
import { gsap } from 'gsap';
import type { StepCtx } from '../../core/director';
import {
  createCoursePage,
  createProgressScene,
  loadProgressSequence,
  type CoursePageView,
  type ProgressSceneView,
  type ProgressSequence,
} from '../../ui/course';
import {
  createAsk,
  createFullNotes,
  createSegNotes,
  type AskView,
  type FullNotesView,
  type SegNotesView,
} from '../../ui/notes';
import {
  createCover,
  createCyclePage,
  createIntroPage,
  createManimPage,
  createNeedPage,
  createReviewDoc,
  createThanks,
  type CoverView,
  type ManimView,
  type ReviewDocView,
  type ThanksView,
} from '../../ui/pages';
import { createShell, type OpenTabOptions, type ShellView } from '../../ui/shell';

/** intro / need / cycle 三个“笔记页”共用的结构。 */
export interface RevealPage {
  el: HTMLElement;
  reveal(i: number): gsap.core.Timeline;
  settleReveal(i: number): void;
  reset?(): void;
}

export type DocId = 'intro' | 'need' | 'cycle';

export interface AppRefs {
  /** 应用壳包裹层（挂 #ui 下，z-index 10） */
  wrap: HTMLElement;
  /** 黑幕（z-index 20，转场用） */
  veil: HTMLElement;
  /** 封面包裹层（z-index 30） */
  coverWrap: HTMLElement;
  shell: ShellView;
  cover: CoverView | null;
  docs: Partial<Record<DocId, RevealPage>>;
  course: CoursePageView | null;
  seg: SegNotesView | null;
  full: FullNotesView | null;
  ask: AskView | null;
  manim: ManimView | null;
  reviewDoc: ReviewDocView | null;
  thanks: ThanksView | null;
  progress: ProgressSceneView | null;
  progressSeq: ProgressSequence | null;
}

let appRef: AppRefs | null = null;
let prewarmedFull: FullNotesView | null = null;

/** 空闲期提前构建完整笔记视图（含 Markdown / KaTeX 解析与三分类预渲染），避免进入 full-notes 时卡帧跳变。 */
export function prewarmFullNotes(): void {
  if (appRef?.full || prewarmedFull) return;
  prewarmedFull = createFullNotes();
}

declare global {
  interface Window {
    /** 验证脚本（verify-steps-ui.mjs）用：暂停缓滚 / 归一化滚动位置 */
    __stepsUiApp?: AppRefs;
  }
}

const STYLE_ID = 'step-shared-app-styles';

function ensureAppStyles(): void {
  if (document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = `
    #ui .su-app { position: absolute; inset: 0; z-index: 10; }
    #ui .su-veil { position: absolute; inset: 0; z-index: 20; background: #05070a; }
    #ui .su-cover { position: absolute; inset: 0; z-index: 30; }

    .su-page { height: 100%; min-height: 0; display: flex; flex-direction: column; }
    .su-page > * { flex: 1 1 auto; min-height: 0; }
    .sk-shell.su-app-shell .sk-page__inner:has(> .su-page) { height: 100%; min-height: 0; }
    /* 交给页面自带的 padding（.pg-note / .nt-view / .pg 等都自带内边距），
       把 sk-page 的 40/48/72 padding 让出来，保证设计稿的 624px 内容高度 */
    .sk-shell.su-app-shell .sk-page:has(> .sk-page__inner > .su-page) { padding: 0; }

    .su-doc-host { position: relative; }
    .su-doc-body { position: relative; flex: 1 1 auto; min-height: 0; }
    .su-doc-ghost { position: absolute; inset: 0; z-index: 1; overflow: hidden; pointer-events: none; }
  `;
  document.head.appendChild(style);
}

/** 取共享应用（首次调用时创建壳与图层包裹）。 */
export function getApp(ctx: StepCtx): AppRefs {
  if (appRef) return appRef;

  ensureAppStyles();

  const wrap = document.createElement('div');
  wrap.className = 'su-app';
  const veil = document.createElement('div');
  veil.className = 'su-veil';
  const coverWrap = document.createElement('div');
  coverWrap.className = 'su-cover';

  const shell = createShell({
    browserChrome: false,
    layout: 'all',
    tabs: ['课次'],
    activeTab: '课次',
    rightTab: 'class',
    userName: '孔同学',
    className: 'su-app-shell',
  });
  wrap.appendChild(shell.el);
  ctx.ui.append(wrap, veil, coverWrap);

  gsap.set(wrap, { opacity: 0, visibility: 'hidden' });
  gsap.set(veil, { opacity: 0, visibility: 'hidden' });
  gsap.set(coverWrap, { opacity: 1, visibility: 'visible' });

  appRef = {
    wrap,
    veil,
    coverWrap,
    shell,
    cover: null,
    docs: {},
    course: null,
    seg: null,
    full: null,
    ask: null,
    manim: null,
    reviewDoc: null,
    thanks: null,
    progress: null,
    progressSeq: null,
  };
  if (typeof window !== 'undefined') window.__stepsUiApp = appRef;
  return appRef;
}

/* ------------------------------------------------------------------ 视图 */

export function getShell(ctx: StepCtx): ShellView {
  return getApp(ctx).shell;
}

/** 显示整个应用壳（3d 步骤需要把界面切回来时用）。 */
export function showShell(ctx: StepCtx): ShellView {
  const app = getApp(ctx);
  gsap.set(app.wrap, { visibility: 'visible', opacity: 1 });
  return app.shell;
}

/** 隐藏整个应用壳。 */
export function hideShell(ctx: StepCtx): void {
  const app = getApp(ctx);
  gsap.set(app.wrap, { visibility: 'hidden' });
}

export function shellVisible(ctx: StepCtx): boolean {
  const app = getApp(ctx);
  return app.wrap.style.visibility !== 'hidden';
}

export function getCover(ctx: StepCtx): CoverView {
  const app = getApp(ctx);
  if (!app.cover) {
    app.cover = createCover();
    app.coverWrap.appendChild(app.cover.el);
  }
  return app.cover;
}

/** 丢弃旧封面、重建一个新的（初始状态干净的进场动画）。 */
export function resetCover(ctx: StepCtx): CoverView {
  const app = getApp(ctx);
  if (app.cover) {
    app.cover.el.remove();
    app.cover = null;
  }
  return getCover(ctx);
}

export function getDoc(ctx: StepCtx, id: DocId): RevealPage {
  const app = getApp(ctx);
  const existing = app.docs[id];
  if (existing) return existing;
  const created: RevealPage =
    id === 'intro' ? createIntroPage() : id === 'need' ? createNeedPage() : createCyclePage();
  app.docs[id] = created;
  return created;
}

export function getCourse(ctx: StepCtx): CoursePageView {
  const app = getApp(ctx);
  if (!app.course) {
    app.course = createCoursePage({
      rightHosts: { class: app.shell.classPanelHost, notes: app.shell.notesPanelHost },
    });
  }
  return app.course;
}

/** 确保课程页存在并挂进“课次”页签（页签被重建过也会重新挂上）。 */
export function mountCourse(ctx: StepCtx): CoursePageView {
  const app = getApp(ctx);
  const course = getCourse(ctx);
  mountTab(app, '课次', course.el, { wrap: false });
  return course;
}

export function getSegNotes(ctx: StepCtx): SegNotesView {
  const app = getApp(ctx);
  if (!app.seg) app.seg = createSegNotes();
  // 页签可能被 closeTab 重建过：每次调用都确保视图还挂在页签里（宽屏铺满无白边）
  mountTab(app, '分段笔记', app.seg.el, { wide: true });
  return app.seg;
}

export function getFullNotes(ctx: StepCtx): FullNotesView {
  const app = getApp(ctx);
  if (!app.full) {
    app.full = prewarmedFull ?? createFullNotes();
    prewarmedFull = null;
  }
  mountTab(app, '完整笔记', app.full.el, { wide: true });
  return app.full;
}

export function getAsk(ctx: StepCtx): AskView {
  const app = getApp(ctx);
  if (!app.ask) {
    const full = getFullNotes(ctx);
    app.ask = createAsk({ root: full.el });
  }
  return app.ask;
}

/** 清掉划词提问的残留（浮层 + 正文里的划词高亮），不创建任何视图。 */
export function resetAsk(ctx: StepCtx): void {
  const app = getApp(ctx);
  const full = app.full;
  if (full) {
    // 划词高亮（mark.nt-sel-mark）是插在笔记正文里的，不属于浮层：一并撤回
    for (const mark of Array.from(full.el.querySelectorAll<HTMLElement>('mark.nt-sel-mark'))) {
      const parent = mark.parentElement;
      mark.replaceWith(...Array.from(mark.childNodes));
      parent?.normalize();
    }
  }
  if (app.ask) {
    app.ask.el.remove();
    app.ask = null;
  }
}

export function getManim(ctx: StepCtx): ManimView {
  const app = getApp(ctx);
  if (!app.manim) app.manim = createManimPage();
  mountTab(app, 'Manim 视频', app.manim.el);
  return app.manim;
}

export function getReviewDoc(ctx: StepCtx): ReviewDocView {
  const app = getApp(ctx);
  if (!app.reviewDoc) app.reviewDoc = createReviewDoc();
  return app.reviewDoc;
}

export function getThanks(ctx: StepCtx): ThanksView {
  const app = getApp(ctx);
  if (!app.thanks) app.thanks = createThanks();
  return app.thanks;
}

/** 进度演示场景（懒创建，首次需要加载真实序列数据）。 */
export async function ensureProgress(
  ctx: StepCtx,
): Promise<{ scene: ProgressSceneView; seq: ProgressSequence }> {
  const app = getApp(ctx);
  if (app.progress && app.progressSeq) return { scene: app.progress, seq: app.progressSeq };
  const seq = await loadProgressSequence();
  if (!app.progress) app.progress = createProgressScene({ sequence: seq });
  app.progressSeq = seq;
  return { scene: app.progress, seq };
}

/* ------------------------------------------------------------- 页签工具 */

const pageWraps = new WeakMap<HTMLElement, HTMLElement>();

/** 把视图包进 `.su-page`（height:100% 链），同一个 el 复用同一包裹。 */
function wrapForPage(el: HTMLElement): HTMLElement {
  let wrap = pageWraps.get(el);
  if (!wrap) {
    wrap = document.createElement('div');
    wrap.className = 'su-page';
    wrap.appendChild(el);
    pageWraps.set(el, wrap);
  }
  return wrap;
}

export function tabEl(app: AppRefs, title: string): HTMLElement | null {
  return app.shell.el.querySelector<HTMLElement>(`.sk-tab[data-page="${CSS.escape(title)}"]`);
}

export function pageEl(app: AppRefs, title: string): HTMLElement | null {
  return app.shell.el.querySelector<HTMLElement>(`.sk-page[data-page="${CSS.escape(title)}"]`);
}

/** 确保页签存在（不激活、不播放进场动画）；返回页签按钮元素。 */
export function ensureTab(app: AppRefs, title: string, opts: OpenTabOptions = {}): HTMLElement {
  if (!app.shell.hasTab(title)) {
    const t = app.shell.openTab(title, { activate: false, closable: false, ...opts });
    t.progress(1);
  }
  const page = pageEl(app, title);
  if (page && opts.wide) page.classList.add('is-wide');
  if (page && page !== app.shell.activePage()) page.style.display = 'none';
  const tab = tabEl(app, title);
  if (tab) gsap.set(tab, { clearProps: 'transform,opacity,width,marginRight' });
  if (page) gsap.set(page, { clearProps: 'transform,opacity' });
  return tab ?? app.shell.el;
}

/** 把视图挂进某页签（wrap: 是否套 height:100% 包裹，默认套）。 */
export function mountTab(
  app: AppRefs,
  title: string,
  el: HTMLElement | null,
  opts: { wrap?: boolean; wide?: boolean } = {},
): void {
  ensureTab(app, title, { wide: opts.wide });
  const wrap = opts.wrap ?? true;
  app.shell.mountPage(title, el ? (wrap ? wrapForPage(el) : el) : null);
}

/** 立即激活某页签并把内联样式清成完成态（settle 用，幂等）。 */
export function activateNow(app: AppRefs, title: string): void {
  ensureTab(app, title);
  const t = app.shell.activateTab(title);
  t.progress(1);
  const page = pageEl(app, title);
  if (page) gsap.set(page, { clearProps: 'transform,opacity' });
  const tab = tabEl(app, title);
  if (tab) gsap.set(tab, { clearProps: 'transform,opacity,width,marginRight' });
}

/** 测试/调试用：从模块外拿共享应用（可能为 null）。 */
export function peekApp(): AppRefs | null {
  return appRef;
}
