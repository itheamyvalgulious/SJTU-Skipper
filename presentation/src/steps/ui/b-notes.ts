/* ==========================================================================
   核心功能（二）：
     full-notes（完整笔记 · 知识）
     → full-notes-notice（点击停顿：切看「通知」）
     → full-notes-gossip（点击停顿：切看「闲话」）
     → supplement（回到知识、收起右栏并定位课外补充）
   ========================================================================== */
import { gsap } from 'gsap';
import type { Step, StepCtx } from '../../core/director';
import {
  getCourse,
  getFullNotes,
  mountCourse,
  mountTab,
  peekApp,
  resetAsk,
  type AppRefs,
} from '../shared/app';
import type { FullNotesView, NoteCategory } from '../../ui/notes';
import {
  animateShellLayout,
  clearTabOverrides,
  enterBase,
  hideTabForLater,
  settleShell,
  startFullAmbientScroll,
  stopFullAmbientScroll,
  tabInTimeline,
  showApp,
} from './scenes';
import {
  attachAt,
  callAt,
  combined,
  mouseClick,
  mouseMove,
  parkCursorAt,
  queryEl,
  scheduleChild,
  wait,
} from './flow';

const READER_TABS = ['课次', '笔记', '分段笔记', '完整笔记'];
const AMBIENT_SPEED = 32;

function normalizeApp(app: AppRefs): void {
  showApp(app);
  gsap.set(app.wrap, { opacity: 1, scale: 1 });
}

function nextTwoFrames(): Promise<void> {
  return new Promise((resolve) => {
    requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
  });
}

function fullNotesSettled(
  ctx: StepCtx,
  app: AppRefs,
  opts: { layout: 'center+right' | 'center-only'; category?: NoteCategory; lead: boolean },
): FullNotesView {
  settleShell(app, {
    layout: opts.layout,
    rightTab: 'notes',
    activeTab: '完整笔记',
    tabs: READER_TABS,
  });
  resetAsk(ctx); // 完整笔记阅读阶段必须是“未提问过”的干净浮层
  clearTabOverrides(app, '完整笔记');
  const full = getFullNotes(ctx);
  stopFullAmbientScroll(full);
  mountTab(app, '完整笔记', full.el, { wide: true });
  full.settle(opts.category ?? 'knowledge', 'detail');
  full.setLeadVisible?.(opts.lead);
  const course = getCourse(ctx);
  course.setGenerationMode?.('detail');
  normalizeApp(app);
  return full;
}

/** 课外补充滚动目标：与 FullNotesView.scrollToSupplement 对齐的第一张补充卡片。 */
function supplementTarget(full: FullNotesView): HTMLElement {
  return (
    full.el.querySelector<HTMLElement>('.nt-supp-card') ??
    full.el.querySelector<HTMLElement>('.nt-supp-item') ??
    full.el.querySelector<HTMLElement>('[data-anchor="supplement"]') ??
    full.el
  );
}

/* --------------------------------------------------------------- full-notes */

export function makeFullNotesStep(): Step {
  return {
    id: 'full-notes',
    title: '完整笔记 · 知识',
    async enter(ctx: StepCtx): Promise<void> {
      const app = enterBase(ctx);
      // 起始状态 = seg-progress 完成态：课次页的进度场景（center-only）
      settleShell(app, {
        layout: 'center-only',
        rightTab: 'notes',
        activeTab: '课次',
        tabs: ['课次', '笔记', '分段笔记'],
      });
      resetAsk(ctx);
      const scene = app.progress;
      if (scene) {
        mountTab(app, '课次', scene.el, { wide: true });
        if (app.progressSeq) scene.applyAll(app.progressSeq);
      } else {
        mountCourse(ctx);
      }
      const rightScroll = app.shell.right.querySelector<HTMLElement>('.sk-panel__body');
      if (rightScroll) rightScroll.scrollTop = 0;
      const full = getFullNotes(ctx);
      stopFullAmbientScroll(full);
      full.settle('knowledge', 'detail');
      full.setLeadVisible?.(false);
      hideTabForLater(app, '完整笔记');
      const course = getCourse(ctx);
      course.setGenerationMode?.('detail');
      normalizeApp(app);
      ctx.cursor.show();

      // 确保 center-only（右栏 0px）至少完成两帧真实提交与布局消化，
      // 避免首次构建 FullNotes 或浏览器合成抖动吃掉右栏 0→388px 滑入动画。
      void app.shell.right.offsetWidth;
      if (!ctx.tl.isInstant && !ctx.tl.finished) {
        await nextTwoFrames();
      }
      if (ctx.tl.finished) return;

      attachAt(ctx, animateShellLayout(app.shell, 'center+right', 0.62), 0.04);
      const openFullBtn = queryEl(app.shell.el, '[data-anchor="open-full-notes"]');
      mouseMove(ctx, openFullBtn, { duration: 0.58 });
      mouseClick(ctx);
      scheduleChild(
        ctx,
        () =>
          combined([
            [tabInTimeline(app, '完整笔记'), 0],
            [app.shell.activateTab('完整笔记'), 0.06],
          ]),
        0.52,
      );

      // 虚拟鼠标在右栏示意“笔记生成模式”（概要 / 详细）
      const genModeEl = queryEl(app.shell.el, '[data-anchor="gen-mode"]');
      mouseMove(ctx, genModeEl, { duration: 0.52, settle: 0.12 });
      mouseClick(ctx, { hold: 0.14 });
      callAt(ctx, () => course.setGenerationMode?.('summary'));
      wait(ctx, 0.65);
      callAt(ctx, () => course.setGenerationMode?.('detail'));
      wait(ctx, 0.22);

      await ctx.tl.play();
      // 停在「知识」正文并极缓向下滚动，等演讲者点击/按键再进入「通知」
      startFullAmbientScroll(full, AMBIENT_SPEED);
    },
    settle(ctx: StepCtx): void {
      const app = enterBase(ctx);
      const rightScroll = app.shell.right.querySelector<HTMLElement>('.sk-panel__body');
      if (rightScroll) rightScroll.scrollTop = 0;
      const full = fullNotesSettled(ctx, app, { layout: 'center+right', category: 'knowledge', lead: false });
      startFullAmbientScroll(full, AMBIENT_SPEED);
      parkCursorAt(ctx, queryEl(app.shell.el, '[data-anchor="gen-mode"]'));
    },
    exit(): void {
      const full = peekApp()?.full;
      if (full) stopFullAmbientScroll(full);
    },
  };
}

/* -------------------------------------------------------- full-notes-notice */

export function makeFullNotesNoticeStep(): Step {
  return {
    id: 'full-notes-notice',
    title: '完整笔记 · 通知',
    enter(ctx: StepCtx): Promise<void> {
      const app = enterBase(ctx);
      resetAsk(ctx);
      const full = getFullNotes(ctx);
      stopFullAmbientScroll(full);

      // 保留上一步「知识」的当前滚动位置，不瞬间滚回顶部，切到「通知」零闪烁
      const alreadyKnowledge = full.activeCategory() === 'knowledge';
      settleShell(app, {
        layout: 'center+right',
        rightTab: 'notes',
        activeTab: '完整笔记',
        tabs: READER_TABS,
      });
      clearTabOverrides(app, '完整笔记');
      mountTab(app, '完整笔记', full.el, { wide: true });
      if (!alreadyKnowledge) full.settle('knowledge', 'detail');
      full.setLeadVisible?.(false);
      getCourse(ctx).setGenerationMode?.('detail');
      normalizeApp(app);
      ctx.cursor.show();

      const noticeTab = queryEl(full.el, '[data-anchor="cat-notice"]');
      mouseMove(ctx, noticeTab, { duration: 0.48, settle: 0.1 });
      mouseClick(ctx, { hold: 0.12 });
      scheduleChild(ctx, () => full.switchCategory('notice'), 0.34);
      return ctx.tl.play();
    },
    settle(ctx: StepCtx): void {
      const app = enterBase(ctx);
      const full = fullNotesSettled(ctx, app, { layout: 'center+right', category: 'notice', lead: false });
      parkCursorAt(ctx, queryEl(full.el, '[data-anchor="cat-notice"]'));
    },
  };
}

/* -------------------------------------------------------- full-notes-gossip */

export function makeFullNotesGossipStep(): Step {
  return {
    id: 'full-notes-gossip',
    title: '完整笔记 · 闲话',
    enter(ctx: StepCtx): Promise<void> {
      const app = enterBase(ctx);
      resetAsk(ctx);
      const full = getFullNotes(ctx);
      stopFullAmbientScroll(full);

      const alreadyNotice = full.activeCategory() === 'notice';
      settleShell(app, {
        layout: 'center+right',
        rightTab: 'notes',
        activeTab: '完整笔记',
        tabs: READER_TABS,
      });
      clearTabOverrides(app, '完整笔记');
      mountTab(app, '完整笔记', full.el, { wide: true });
      if (!alreadyNotice) full.settle('notice', 'detail');
      full.setLeadVisible?.(false);
      getCourse(ctx).setGenerationMode?.('detail');
      normalizeApp(app);
      ctx.cursor.show();

      const gossipTab = queryEl(full.el, '[data-anchor="cat-gossip"]');
      mouseMove(ctx, gossipTab, { duration: 0.48, settle: 0.1 });
      mouseClick(ctx, { hold: 0.12 });
      scheduleChild(ctx, () => full.switchCategory('gossip'), 0.34);
      return ctx.tl.play();
    },
    settle(ctx: StepCtx): void {
      const app = enterBase(ctx);
      const full = fullNotesSettled(ctx, app, { layout: 'center+right', category: 'gossip', lead: false });
      parkCursorAt(ctx, queryEl(full.el, '[data-anchor="cat-gossip"]'));
    },
  };
}

/* -------------------------------------------------------------- supplement */

export function makeSupplementStep(): Step {
  return {
    id: 'supplement',
    title: '课外补充笔记',
    enter(ctx: StepCtx): Promise<void> {
      const app = enterBase(ctx);
      resetAsk(ctx);
      const full = getFullNotes(ctx);
      stopFullAmbientScroll(full);

      // 起始状态 = full-notes-gossip 完成态（center+right，停在「闲话」或「知识」）
      settleShell(app, {
        layout: 'center+right',
        rightTab: 'notes',
        activeTab: '完整笔记',
        tabs: READER_TABS,
      });
      clearTabOverrides(app, '完整笔记');
      mountTab(app, '完整笔记', full.el, { wide: true });
      const needSwitchBack = full.activeCategory() !== 'knowledge';
      full.setLeadVisible?.(false);
      const course = getCourse(ctx);
      course.setGenerationMode?.('detail');
      normalizeApp(app);
      ctx.cursor.show();

      if (needSwitchBack) {
        const knowledgeTab = queryEl(full.el, '[data-anchor="cat-knowledge"]');
        mouseMove(ctx, knowledgeTab, { duration: 0.42, settle: 0.08 });
        mouseClick(ctx, { hold: 0.1 });
        scheduleChild(ctx, () => full.switchCategory('knowledge'), 0.34);
      }

      // 右栏平滑收起；布局宽度到位后再 0.24s 精准滚到第一张蓝边「补充 · 更易理解的方法」卡片
      scheduleChild(ctx, () => animateShellLayout(app.shell, 'center-only', 0.36), 0.38);
      scheduleChild(ctx, () => full.scrollToSupplement(0.24), 0.3);

      callAt(ctx, () => {
        const target = supplementTarget(full);
        if (ctx.tl.isInstant || ctx.tl.finished) return;
        void ctx.cursor.moveToEl(target, 'top', { duration: 0.48 });
      });
      wait(ctx, 0.52);
      return ctx.tl.play();
    },
    settle(ctx: StepCtx): void {
      const app = enterBase(ctx);
      const full = fullNotesSettled(ctx, app, { layout: 'center-only', category: 'knowledge', lead: false });
      stopFullAmbientScroll(full);
      full.settleScrollToSupplement();
      parkCursorAt(ctx, supplementTarget(full), 'top');
    },
  };
}
