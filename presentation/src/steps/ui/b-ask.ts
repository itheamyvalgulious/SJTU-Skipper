/* ==========================================================================
   核心功能（三）：ask（划词提问 + 流式回答）
   --------------------------------------------------------------------------
   先停掉残余缓滚 → 把目标句滚到屏幕正中央 → 虚拟鼠标清晰缓慢拖选
   （蓝色选区逐字扫过）→ 松开浮现提问菜单 → 悬停快速/深度 → 点击快速
   → 输入问题 → 发送 → 回答卡展开并流式输出完整回答。
   ========================================================================== */
import { gsap } from 'gsap';
import type { Step, StepCtx } from '../../core/director';
import {
  getAsk,
  getFullNotes,
  mountTab,
  resetAsk,
  type AppRefs,
} from '../shared/app';
import {
  clearTabOverrides,
  enterBase,
  settleShell,
  showApp,
  stopFullAmbientScroll,
} from './scenes';
import {
  anchorOf,
  attachAt,
  callAt,
  combined,
  endOf,
  mouseClick,
  mouseMove,
  parkCursorAt,
  queryEl,
  scheduleChild,
  wait,
} from './flow';

const QUESTION = '什么是提问功能？';
const READER_TABS = ['课次', '笔记', '分段笔记', '完整笔记'];
const DRAG_DURATION = 0.95;

function normalizeApp(app: AppRefs): void {
  showApp(app);
  gsap.set(app.wrap, { opacity: 1, scale: 1 });
}

function readerSettled(ctx: StepCtx, app: AppRefs): void {
  settleShell(app, {
    layout: 'center-only',
    rightTab: 'notes',
    activeTab: '完整笔记',
    tabs: READER_TABS,
  });
  clearTabOverrides(app, '完整笔记');
  const full = getFullNotes(ctx);
  mountTab(app, '完整笔记', full.el, { wide: true });
  normalizeApp(app);
}

/** ask 的完成态组装：滚到主线正中、划词高亮、打开提问卡并发送（流式回答）。 */
function askSettled(ctx: StepCtx, opts: { streamed: boolean }): void {
  const full = getFullNotes(ctx);
  stopFullAmbientScroll(full);
  full.settle('knowledge', 'detail');
  full.setLeadVisible?.(false);
  full.settleScrollToAnchor('ask-sel-start');
  const ask = getAsk(ctx);
  ask.settleSelectRange();
  ask.settleOpenAskCard('instant');
  ask.settleTypeQuestion(QUESTION);
  ask.settleSend();
  if (opts.streamed) ask.settleStreamAnswer();
}

/** 恢复“完整笔记 + 划词提问”的完成态（manim 步骤的起始状态需要）。 */
export function restoreAskState(ctx: StepCtx, opts: { streamed: boolean }): void {
  const app = enterBase(ctx);
  readerSettled(ctx, app);
  resetAsk(ctx);
  const full = getFullNotes(ctx);
  stopFullAmbientScroll(full);
  mountTab(app, '完整笔记', full.el, { wide: true });
  askSettled(ctx, { streamed: opts.streamed });
}

/* -------------------------------------------------------------------- ask */

export function makeAskStep(): Step {
  return {
    id: 'ask',
    title: '划词提问 · 流式回答',
    enter(ctx: StepCtx): Promise<void> {
      const app = enterBase(ctx);
      readerSettled(ctx, app);
      resetAsk(ctx);
      const full = getFullNotes(ctx);
      stopFullAmbientScroll(full);
      mountTab(app, '完整笔记', full.el, { wide: true });
      const ask = getAsk(ctx);
      // 起始状态 = supplement 完成态（center-only、横幅收起、停在课外补充）
      full.settle('knowledge', 'detail');
      full.setLeadVisible?.(false);
      full.settleScrollToSupplement();
      ctx.cursor.show();

      // 1) 先把目标句从屏幕外平滑滚到阅读区偏中下位置（为右上方紧贴的提问框留足空间）
      const selStart = queryEl(full.el, '[data-anchor="ask-sel-start"]');
      const selEnd = queryEl(full.el, '[data-anchor="ask-sel-end"]');
      attachAt(ctx, full.scrollToAnchor('ask-sel-start', 0.85), 0);

      // 2) 滚到位后再由虚拟鼠标移到句首按下，清晰缓慢拖选（蓝色选区逐字扫过）
      wait(ctx, 0.08);
      const dragStartAt = endOf(ctx);
      callAt(
        ctx,
        () => {
          // 保险起见在起手帧锁定目标滚动位置
          full.settleScrollToAnchor('ask-sel-start');
          // 快进 / 深链直达时跳过拖拽动画，避免残留真实时间淡出的选区框
          if (ctx.tl.isInstant || ctx.tl.finished) return;
          const p0 = anchorOf(ctx, selStart, 'left');
          const p1 = anchorOf(ctx, selEnd, 'right');
          void ctx.cursor.dragSelect(p0, p1, { duration: DRAG_DURATION });
        },
        dragStartAt,
      );
      // dragSelect 内部：moveTo(最多 0.45s) → press(0.07s) → grow(0.95s) → release(0.1s)
      const moveLead = Math.min(0.45, DRAG_DURATION);
      wait(ctx, moveLead + 0.07);
      // 拖动期间 AskView 会监听虚拟鼠标的 .vcur-select 自行把蓝色高亮逐字扫开；
      // 这里只预留完整的 grow + release 时长，并在松开后补一次 selectRange 兜底
      wait(ctx, DRAG_DURATION + 0.1 + 0.12);
      scheduleChild(ctx, () => ask.selectRange(), 0.02);
      // 3) 松开后浮现提问按钮菜单
      scheduleChild(ctx, () => ask.showSelectionMenu(), 0.45);

      const fastBtn = queryEl(full.el, '[data-anchor="sel-menu-ask-instant"]');
      const deepBtn = queryEl(full.el, '[data-anchor="sel-menu-ask-research"]');
      const instantBtn = queryEl(full.el, '[data-anchor="sel-menu-ask"]');
      // 4) 悬停「快速 / 深度」两个选项，再回到「快速」并点击 → 提问框紧贴标出文字右上方弹出
      mouseMove(ctx, fastBtn, { duration: 0.48 });
      scheduleChild(ctx, () => ask.hoverMenuAction('instant'), 0.2);
      mouseMove(ctx, deepBtn, { duration: 0.44 });
      scheduleChild(ctx, () => ask.hoverMenuAction('research'), 0.2);
      mouseMove(ctx, instantBtn, { duration: 0.4 });
      scheduleChild(ctx, () => ask.hoverMenuAction('instant'), 0.2);
      mouseClick(ctx);
      scheduleChild(ctx, () => ask.openAskCard('instant'), 0.45);
      scheduleChild(ctx, () => ask.typeQuestion(QUESTION), 0.8);

      // 5) 发送 → 回答卡片直接展开并同步流式输出完整回答（不先闪出完整答案）
      const sendBtn = queryEl(full.el, '[data-anchor="ask-send"]');
      mouseMove(ctx, sendBtn, { duration: 0.5 });
      mouseClick(ctx);
      scheduleChild(
        ctx,
        () =>
          combined([
            [ask.send(), 0],
            [ask.streamAnswer(), 0],
          ]),
        1.5,
      );
      mouseMove(ctx, queryEl(ask.el, '.nt-answer-card'), { duration: 0.55 });
      return ctx.tl.play();
    },
    settle(ctx: StepCtx): void {
      const app = enterBase(ctx);
      readerSettled(ctx, app);
      const full = getFullNotes(ctx);
      stopFullAmbientScroll(full);
      mountTab(app, '完整笔记', full.el, { wide: true });
      // 如果刚刚由 enter 正常播完并已处于完成态，直接幂等确认而不销毁重建 DOM，
      // 彻底消除 enter 结尾触发 settle 时的内容闪烁与布局抖动。
      const existingAsk = app.ask;
      const alreadyDone =
        Boolean(existingAsk) &&
        existingAsk!.el.isConnected &&
        existingAsk!.getQuestion() === QUESTION &&
        Boolean(existingAsk!.el.querySelector('.nt-ask-thread.is-answer'));
      if (alreadyDone) {
        existingAsk!.settleStreamAnswer();
        parkCursorAt(ctx, queryEl(existingAsk!.el, '.nt-answer-card'));
        return;
      }
      resetAsk(ctx);
      askSettled(ctx, { streamed: true });
      parkCursorAt(ctx, queryEl(getAsk(ctx).el, '.nt-answer-card'));
    },
  };
}
