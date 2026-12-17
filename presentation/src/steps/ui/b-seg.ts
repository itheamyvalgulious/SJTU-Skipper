/* ==========================================================================
   核心功能（一）：seg-notes（分段笔记）+ seg-progress（进度与任务日志）
   ========================================================================== */
import { gsap } from 'gsap';
import type { Step, StepCtx } from '../../core/director';
import {
  ensureProgress,
  getSegNotes,
  mountCourse,
  mountTab,
  resetAsk,
  type AppRefs,
} from '../shared/app';
import {
  animateShellLayout,
  clearTabOverrides,
  composeVeilIn,
  enterBase,
  hideTabForLater,
  settleShell,
  tabInTimeline,
  showApp,
} from './scenes';
import {
  attachAt,
  callAt,
  combined,
  hideCursor,
  mouseClick,
  mouseMove,
  parkCursorAt,
  queryEl,
  scheduleChild,
} from './flow';

export function normalizeApp(app: AppRefs): void {
  showApp(app);
  gsap.set(app.wrap, { opacity: 1, scale: 1 });
}

/* ---------------------------------------------------------------- seg-notes */

export function makeSegNotesStep(): Step {
  return {
    id: 'seg-notes',
    title: '分段笔记',
    enter(ctx: StepCtx): Promise<void> {
      const app = enterBase(ctx, { veil: true });
      // 起始状态：center-only 课次页（右侧面板先收起，再平滑滑入）
      settleShell(app, {
        layout: 'center-only',
        rightTab: 'class',
        activeTab: '课次',
        tabs: ['课次', '笔记'],
      });
      resetAsk(ctx);
      mountCourse(ctx);
      const seg = getSegNotes(ctx);
      // 切到「分段笔记」页签前先把列表项置为隐藏初态，避免首进或倒退重进时先闪现完成态再重播滑入
      seg.prepareListEnter();
      seg.settleCloseSegment();
      hideTabForLater(app, '分段笔记');
      hideCursor(ctx);
      // 课程树聚焦「数学分析 · 12-09 直播」
      app.shell.setCourseFocus?.('live-class');

      composeVeilIn(ctx, app, { fade: 0.7 });
      // 右栏平滑滑入（绝不瞬间弹现）
      attachAt(ctx, animateShellLayout(app.shell, 'center+right', 0.36), 0.25);
      callAt(ctx, () => ctx.cursor.show(), 0.55);

      const notesTab = queryEl(app.shell.el, '[data-anchor="right-tab-notes"]');
      const openSegBtn = queryEl(app.shell.el, '[data-anchor="open-seg-notes"]');
      const rightScroll = app.shell.right.querySelector<HTMLElement>('.sk-panel__body');
      if (rightScroll) rightScroll.scrollTop = 0;
      const seg2 = queryEl(seg.el, '[data-anchor="seg-2"]');

      // 1) 切到右侧“笔记”面板
      mouseMove(ctx, notesTab, { duration: 0.72 });
      mouseClick(ctx);
      scheduleChild(ctx, () => app.shell.activateRightTab('notes'), 0.42);
      // 2) 先将右栏平滑滚动到下方，让「打开分段笔记」按钮完整进入屏幕视口，再移动鼠标去点
      if (rightScroll) {
        scheduleChild(
          ctx,
          () => {
            const tl = gsap.timeline({ paused: true });
            const max = Math.max(0, rightScroll.scrollHeight - rightScroll.clientHeight);
            if (max > 1) {
              tl.to(rightScroll, { scrollTop: max, duration: 0.48, ease: 'power2.inOut' }, 0);
            }
            return tl;
          },
          0.52,
        );
      }
      mouseMove(ctx, openSegBtn, { duration: 0.52 });
      mouseClick(ctx);
      scheduleChild(
        ctx,
        () =>
          combined([
            [tabInTimeline(app, '分段笔记'), 0],
            [app.shell.activateTab('分段笔记'), 0.06],
            [seg.listEnter(), 0.22],
          ]),
        0.82,
      );
      // 3) 展开第 2 段（直播实时产出的每 10 分钟分段笔记）
      mouseMove(ctx, seg2, { duration: 0.58 });
      mouseClick(ctx);
      scheduleChild(ctx, () => seg.openSegment(2), 0.78);
      return ctx.tl.play();
    },
    settle(ctx: StepCtx): void {
      const app = enterBase(ctx);
      settleShell(app, {
        layout: 'center+right',
        rightTab: 'notes',
        activeTab: '分段笔记',
        tabs: ['课次', '笔记', '分段笔记'],
      });
      app.shell.setCourseFocus?.('live-class');
      resetAsk(ctx);
      clearTabOverrides(app, '分段笔记');
      mountCourse(ctx);
      const seg = getSegNotes(ctx);
      seg.settleListEnter();
      seg.settleOpenSegment(2);
      normalizeApp(app);
      parkCursorAt(ctx, queryEl(seg.el, '[data-anchor="seg-2"]'));
    },
  };
}

/* ------------------------------------------------------------- seg-progress */

export function makeSegProgressStep(): Step {
  return {
    id: 'seg-progress',
    title: '进度条与任务日志',
    enter(ctx: StepCtx): Promise<void> {
      const app = enterBase(ctx);
      // 起始状态 = seg-notes 完成态（分段笔记页签打开着第 2 段）
      settleShell(app, {
        layout: 'center+right',
        rightTab: 'notes',
        activeTab: '分段笔记',
        tabs: ['课次', '笔记', '分段笔记'],
      });
      app.shell.setCourseFocus?.('live-class');
      resetAsk(ctx);
      clearTabOverrides(app, '分段笔记');
      mountCourse(ctx);
      const seg = getSegNotes(ctx);
      seg.settleListEnter();
      seg.settleOpenSegment(2);
      normalizeApp(app);

      return ensureProgress(ctx).then(({ scene, seq }) => {
        const classTab = queryEl(app.shell.el, '[data-anchor="page-tab-class"]');
        mouseMove(ctx, classTab, { duration: 0.65 });
        mouseClick(ctx);
        scheduleChild(
          ctx,
          () => {
            mountTab(app, '课次', scene.el, { wide: true });
            scene.reset(seq);
            const progress = scene.buildTimeline(seq, { duration: 5 });
            return combined([
              [app.shell.activateTab('课次'), 0],
              [animateShellLayout(app.shell, 'center-only', 0.36), 0.05],
              // 布局让位后立即开跑 5 条进度条流水线
              [progress, 0.18],
            ]);
          },
          0.35,
        );
        // 进度跑起来后鼠标移到总进度条右侧安静等待
        const totalRow = scene.el.querySelector<HTMLElement>('[data-row="total"]') ?? scene.el;
        mouseMove(ctx, totalRow, { duration: 0.8, anchor: 'right' });
        return ctx.tl.play();
      });
    },
    settle(ctx: StepCtx): void {
      const app = enterBase(ctx);
      settleShell(app, {
        layout: 'center-only',
        rightTab: 'notes',
        activeTab: '课次',
        tabs: ['课次', '笔记', '分段笔记'],
      });
      app.shell.setCourseFocus?.('live-class');
      resetAsk(ctx);
      const scene = app.progress;
      const seq = app.progressSeq;
      if (scene && seq) {
        mountTab(app, '课次', scene.el, { wide: true });
        scene.applyAll(seq);
      } else {
        // 数据没就绪（异常路径）：至少画出课次页
        mountCourse(ctx);
      }
      normalizeApp(app);
      const totalRow = scene?.el.querySelector<HTMLElement>('[data-row="total"]');
      if (totalRow) parkCursorAt(ctx, totalRow, 'right');
    },
  };
}
