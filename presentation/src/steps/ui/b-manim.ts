/* ==========================================================================
   核心功能（四）：manim（Manim 视频生成与预览）
   --------------------------------------------------------------------------
   顶栏「视图」→ 真实下拉菜单弹出（停顿看清）→ 移到高亮「Manim 视频」
   → 点击关闭菜单并打开 Manim 页签 → 点「生成」→ 生成中（约 3.6s）→ 预览。
   离开该步骤时暂停视频并确保视图菜单关闭。
   ========================================================================== */
import { gsap } from 'gsap';
import type { Step, StepCtx } from '../../core/director';
import { getApp, getManim, mountTab, peekApp } from '../shared/app';
import {
  clearTabOverrides,
  enterBase,
  hideTabForLater,
  settleShell,
  stopFullAmbientScroll,
  tabInTimeline,
  showApp,
} from './scenes';
import { restoreAskState } from './b-ask';
import {
  callAt,
  combined,
  endOf,
  hideCursor,
  mouseClick,
  mouseMove,
  queryEl,
  scheduleChild,
  wait,
} from './flow';

const READER_TABS = ['课次', '笔记', '分段笔记', '完整笔记', 'Manim 视频'];

function closeViewMenu(app: ReturnType<typeof getApp>): void {
  app.shell.openViewMenu?.(false);
  app.shell.hoverViewMenuItem?.(null);
}

export function makeManimStep(): Step {
  return {
    id: 'manim',
    title: 'Manim 视频',
    enter(ctx: StepCtx): Promise<void> {
      // 起始状态 = ask 完成态（完整笔记 + 回答展开）
      restoreAskState(ctx, { streamed: true });
      const app = getApp(ctx);
      showApp(app);
      gsap.set(app.wrap, { opacity: 1, scale: 1 });
      closeViewMenu(app);

      const manim = getManim(ctx);
      // 必须先重置为隐藏初态（而非 settleReveal），否则打开 Manim 页签时会先闪现完整卡片，0.22s 后又瞬移重播一遍进场动画
      manim.reset();
      hideTabForLater(app, 'Manim 视频');

      // 1) 顶栏「视图」：点击后弹出真实下拉菜单
      const viewNav = queryEl(
        app.shell.el,
        '[data-anchor="nav-view"], [data-anchor="menu-view"]',
      );
      const menuItem = queryEl(app.shell.el, '[data-anchor="view-menu-manim"]');
      mouseMove(ctx, viewNav, { duration: 0.75 });
      const triggerClickAt = endOf(ctx);
      mouseClick(ctx);
      callAt(
        ctx,
        () => app.shell.openViewMenu?.(true),
        triggerClickAt + 0.04,
      );
      // 稍作停顿，让观众看清下拉菜单
      wait(ctx, 0.45);

      // 2) 移到下拉菜单里的「Manim 视频」（高亮），再点击
      const menuMoveStart = endOf(ctx);
      mouseMove(ctx, menuItem, { duration: 0.55, settle: 0.1 });
      callAt(
        ctx,
        () => app.shell.hoverViewMenuItem?.('view-menu-manim'),
        menuMoveStart + 0.46,
      );
      const itemClickAt = endOf(ctx);
      mouseClick(ctx);
      // 点击后关闭菜单并打开 Manim 页签
      callAt(
        ctx,
        () => app.shell.openViewMenu?.(false),
        itemClickAt + 0.04,
      );
      scheduleChild(
        ctx,
        () =>
          combined([
            [tabInTimeline(app, 'Manim 视频'), 0],
            [app.shell.activateTab('Manim 视频'), 0.06],
            [manim.reveal(0), 0.22],
          ]),
        1.12,
      );

      // 3) 点「生成」→ 生成中（约 3.6s）→ 预览自动播放
      const genBtn = queryEl(manim.el, '[data-anchor="manim-generate"]');
      mouseMove(ctx, genBtn, { duration: 0.68 });
      mouseClick(ctx);
      const tClick = endOf(ctx);
      scheduleChild(ctx, () => manim.generate(), 0.4);
      // 生成期间把鼠标挪到不显眼处，切到预览后隐藏
      mouseMove(ctx, { x: 422, y: 986 }, { duration: 1.0, settle: 0, at: tClick + 0.6 });
      callAt(ctx, () => ctx.cursor.hide(), tClick + 3.7);
      return ctx.tl.play();
    },
    settle(ctx: StepCtx): void {
      const app = enterBase(ctx);
      settleShell(app, {
        layout: 'center-only',
        rightTab: 'notes',
        activeTab: 'Manim 视频',
        tabs: READER_TABS,
      });
      closeViewMenu(app);
      const full = peekApp()?.full;
      if (full) stopFullAmbientScroll(full);
      clearTabOverrides(app, 'Manim 视频');
      const manim = getManim(ctx);
      mountTab(app, 'Manim 视频', manim.el);
      manim.settleGenerate();
      showApp(app);
      gsap.set(app.wrap, { opacity: 1, scale: 1 });
      hideCursor(ctx);
    },
    exit(ctx: StepCtx): void {
      const app = getApp(ctx);
      app.manim?.pauseClip();
      closeViewMenu(app);
    },
  };
}
