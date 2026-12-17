/* ==========================================================================
   需求部分文档步骤：ui-intro / ui-need / ui-cycle
   --------------------------------------------------------------------------
   故事线：
     封面淡出 → 应用壳以 left+center 入场（左栏选中「SJTU-Skipper 答辩」，
     右侧生成栏关闭）→ 打开「笔记」页签，正中央优雅呈现 Skipper 词义卡；
     → 旧页淡出卸载 → 左栏平滑收起为 center-only → need 页滑入淡入，
       构图条 + 三张学生心声卡 + 结论一次性完整展开；
     → 再平滑换页到 cycle 页（无假鼠标点击；光点持续匀速转动，光标隐藏）。
   ========================================================================== */
import { gsap } from 'gsap';
import type { Step, StepCtx } from '../../core/director';
import {
  getCover,
  getDoc,
  mountCourse,
  type AppRefs,
  type DocId,
} from '../shared/app';
import {
  enterBase,
  mountDocTab,
  settleShell,
  showApp,
  showDocNow,
  transitionDoc,
} from './scenes';
import {
  attachAt,
  combined,
  hideCursor,
  scaled,
  scheduleChild,
} from './flow';

function showCover(ctx: StepCtx, app: AppRefs): void {
  const cover = getCover(ctx);
  gsap.set(cover.el, { opacity: 1, visibility: 'visible' });
  cover.settleIntro();
  gsap.set(app.coverWrap, { opacity: 1, visibility: 'visible' });
}

function hideCover(ctx: StepCtx, app: AppRefs): void {
  gsap.set(app.coverWrap, { opacity: 0, visibility: 'hidden' });
  const cover = getCover(ctx);
  cover.settleExit();
}

function normalizeApp(app: AppRefs): void {
  showApp(app);
  gsap.set(app.wrap, { opacity: 1, scale: 1 });
}

/** 把文档步骤恢复到某个确定完成态（enter 起始态与 settle 共用）。 */
function showDocState(
  ctx: StepCtx,
  app: AppRefs,
  opts: {
    layout: 'left+center' | 'center-only';
    rightTab?: 'notes' | 'class';
    activeTab: string;
    tabs: string[];
    docId: DocId;
  },
): ReturnType<typeof getDoc> {
  settleShell(app, {
    layout: opts.layout,
    rightTab: opts.rightTab ?? 'notes',
    activeTab: opts.activeTab,
    tabs: opts.tabs,
  });
  app.shell.setCourseFocus?.('defense');
  mountCourse(ctx);
  const doc = showDocNow(ctx, app, opts.docId);
  doc.settleReveal(1);
  normalizeApp(app);
  hideCursor(ctx);
  return doc;
}

/* ---------------------------------------------------------------- ui-intro */

export function makeUiIntroStep(): Step {
  return {
    id: 'ui-intro',
    title: 'Skipper 是什么',
    enter(ctx: StepCtx): Promise<void> {
      const app = enterBase(ctx);
      // 起始状态 = 封面完成态
      showCover(ctx, app);
      hideCursor(ctx);

      // 应用壳以 left+center 布局出现：左栏展开、右侧「生成」栏关闭；
      // 课程树聚焦「SJTU-Skipper 答辩」，数学分析等其余课程折叠。
      const shell = app.shell;
      settleShell(app, {
        layout: 'left+center',
        rightTab: 'notes',
        activeTab: '课次',
        tabs: ['课次'],
      });
      shell.setCourseFocus?.('defense');
      mountCourse(ctx);

      const introDoc = getDoc(ctx, 'intro');
      const cover = getCover(ctx);
      // 应用从封面之下浮现（不点击已关闭的右栏）
      attachAt(ctx, cover.exit(), 0);
      gsap.set(app.wrap, {
        visibility: 'visible',
        opacity: 0,
        scale: 1.045,
        transformOrigin: '50% 46%',
      });
      ctx.tl.to(app.wrap, { opacity: 1, scale: 1, duration: 0.9, ease: 'power3.out' }, 0.12);

      // 壳浮现收尾时立刻打开「笔记」页签，正中央只呈现 Skipper 词义卡；
      // hold 严格贴合实际视觉落定时间（0.18 + 1.0/1.3 ≈ 0.95s），不留空拖尾巴，
      // 确保卡片一到位就能单次按键直接进入 ui-need（不被快进吞掉第一次按键）。
      scheduleChild(
        ctx,
        () => {
          const openT = shell.openTab('笔记', { closable: false, wide: true });
          mountDocTab(app);
          introDoc.reset?.();
          showDocNow(ctx, app, 'intro');
          return combined([
            [openT, 0],
            [scaled(introDoc.reveal(0), 1.3), 0.18],
          ]);
        },
        0.98,
      );
      return ctx.tl.play();
    },
    settle(ctx: StepCtx): void {
      const app = enterBase(ctx);
      hideCover(ctx, app);
      mountDocTab(app);
      showDocState(ctx, app, {
        layout: 'left+center',
        activeTab: '笔记',
        tabs: ['课次', '笔记'],
        docId: 'intro',
      });
    },
  };
}

/* ---------------------------------------------------------------- ui-need */

export function makeUiNeedStep(): Step {
  return {
    id: 'ui-need',
    title: '世界需要 Skipper · 课堂构成与学生心声',
    enter(ctx: StepCtx): Promise<void> {
      const app = enterBase(ctx);
      hideCover(ctx, app);
      // 起始状态 = ui-intro 完成态（left+center，居中 Skipper 词义卡）
      showDocState(ctx, app, {
        layout: 'left+center',
        activeTab: '笔记',
        tabs: ['课次', '笔记'],
        docId: 'intro',
      });

      const needDoc = getDoc(ctx, 'need');
      // 倒退重进时先将单例页重置为隐藏初态，避免先闪现完成态再重播动画
      needDoc.reset?.();
      // 平滑换页：旧页先淡出 + 微左移并卸载 → 再平滑收起左栏到 center-only
      // → 新页从右侧微移淡入（绝不在旧卡片可见时缩窄主区，避免其跳到右侧放大）
      const swap = transitionDoc(ctx, app, 'need', {
        outDuration: 0.32,
        inDuration: 0.5,
        layout: 'center-only',
        layoutDuration: 0.36,
      });
      attachAt(ctx, swap.timeline, 0);
      // 进入后一次性完整展开：计时构成条 + 三张学生心声卡 + 底部结论
      const needExt = needDoc as typeof needDoc & { revealAll?(): gsap.core.Timeline };
      if (typeof needExt.revealAll === 'function') {
        attachAt(ctx, scaled(needExt.revealAll(), 1.35), swap.inAt + 0.1);
      } else {
        attachAt(ctx, scaled(needDoc.reveal(0), 1.35), swap.inAt + 0.1);
        attachAt(ctx, scaled(needDoc.reveal(1), 1.35), swap.inAt + 0.42);
      }
      return ctx.tl.play();
    },
    settle(ctx: StepCtx): void {
      const app = enterBase(ctx);
      hideCover(ctx, app);
      mountDocTab(app);
      showDocState(ctx, app, {
        layout: 'center-only',
        activeTab: '笔记',
        tabs: ['课次', '笔记'],
        docId: 'need',
      });
    },
  };
}

/* --------------------------------------------------------------- ui-cycle */

export function makeUiCycleStep(): Step {
  return {
    id: 'ui-cycle',
    title: '良性循环',
    enter(ctx: StepCtx): Promise<void> {
      const app = enterBase(ctx);
      hideCover(ctx, app);
      // 起始状态 = ui-need 完成态（center-only，需要页全部展开）
      showDocState(ctx, app, {
        layout: 'center-only',
        activeTab: '笔记',
        tabs: ['课次', '笔记'],
        docId: 'need',
      });

      const cycleDoc = getDoc(ctx, 'cycle');
      // 倒退重进时先将单例页重置为隐藏初态，避免先闪现完成态再重播动画
      cycleDoc.reset?.();
      // 平滑换页（无假鼠标点击翻页）；布局保持 center-only
      const swap = transitionDoc(ctx, app, 'cycle', {
        outDuration: 0.32,
        inDuration: 0.5,
      });
      attachAt(ctx, swap.timeline, 0);
      // 不截断光点旋转、也不在 settle 冻结：CyclePageView 用独立的常驻
      // repeat:-1 tween 维护持续匀速转动，主时间线只负责页面揭示本身。
      attachAt(ctx, scaled(cycleDoc.reveal(0), 1.8), swap.inAt + 0.1);
      attachAt(ctx, scaled(cycleDoc.reveal(1), 3.6), swap.inAt + 0.32);
      // 循环图展开后保持光标隐藏（3d 截图时不应有光标）
      hideCursor(ctx);
      return ctx.tl.play();
    },
    settle(ctx: StepCtx): void {
      const app = enterBase(ctx);
      hideCover(ctx, app);
      mountDocTab(app);
      showDocState(ctx, app, {
        layout: 'center-only',
        activeTab: '笔记',
        tabs: ['课次', '笔记'],
        docId: 'cycle',
      });
      // 不冻结光点：settleReveal 由视图负责保持持续转动
    },
  };
}
