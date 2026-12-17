/* ==========================================================================
   ui-pages 预览注册：[预览台](/dev/ui.html?worker=ui-pages&view=<name>&state=<...>&play=1)
   --------------------------------------------------------------------------
   界面内页面（intro / need / cycle / manim / review / thanks）**挂在真实
   ui-shell 中间内容区**里预览（browserChrome + center-only），与最终演示一致；
   cover / teacher 是完整 1920×1080 页面，stt 是压在 3D 场景上的玻璃卡。
   ========================================================================== */
import { gsap } from 'gsap';
import { createShell, type ShellLayout, type ShellView } from '../../src/ui/shell';
import { registerPreview, type PreviewContext, type PreviewInstance } from '../ui-registry';
import {
  createCover,
  createCyclePage,
  createIntroPage,
  createManimPage,
  createNeedPage,
  createReviewDoc,
  createSttPage,
  createTeacherSlide,
  createThanks,
  drawTeacherSlideToCanvas,
} from '../../src/ui/pages';
import './ui-pages-preview.css';

/** 把批量时间线串成一条（预览台会直接 play 它）。
 *
 * 注意：GSAP 的时间线是 thenable（`await tl` 会等它播完），而预览台是
 * `const tl = await factory.play(); tl.play(0)`——直接返回时间线会死锁，
 * 所以这里把 master 的 then 改成立即 resolve，让预览台拿到它并立刻播放。
 */
function chain(...timelines: gsap.core.Timeline[]): gsap.core.Timeline {
  const master = gsap.timeline({ paused: true });
  let at = 0;
  for (const tl of timelines) {
    master.add(tl, at);
    at = master.duration();
  }
  (master as unknown as { then: (resolve: (value?: unknown) => void) => void }).then = (resolve) => {
    resolve(undefined);
  };
  return master;
}

/** 在真实应用壳（浏览器外框）中间内容区里挂一页。
 *  布局可用 URL 覆盖：`&layout=center-only`（默认）或 `&layout=center%2Bright`。 */
function shellHost(
  pageTitle = '完整笔记',
  ctx?: PreviewContext,
): { shell: ShellView; host: HTMLElement } {
  const layout = (ctx?.params.get('layout') ?? 'center-only') as ShellLayout;
  const shell = createShell({
    browserChrome: true,
    layout,
    tabs: ['课次', pageTitle],
    activeTab: pageTitle,
  });
  shell.setActiveTab(pageTitle);
  const host = shell.pageHost(pageTitle);
  host.replaceChildren();
  return { shell, host };
}

function mountInShell(el: HTMLElement, ctx?: PreviewContext, pageTitle?: string): HTMLElement {
  const { shell, host } = shellHost(pageTitle, ctx);
  host.appendChild(el);
  return shell.el;
}

function plain(inner: HTMLElement, className = ''): HTMLElement {
  const outer = document.createElement('div');
  outer.className = `pv-plain ${className}`.trim();
  outer.appendChild(inner);
  return outer;
}

/* --- 封面（完整 1920×1080） ------------------------------------------------ */
registerPreview('cover', (): PreviewInstance => {
  const view = createCover();
  return {
    el: plain(view.el, 'pv-plain--cover'),
    states: {
      start: () => view.settleIntro(),
      end: () => {
        view.settleIntro();
        view.settleExit();
      },
    },
    play: () => chain(view.intro(), view.exit()),
  };
});

/* --- 导言页 ---------------------------------------------------------------- */
registerPreview('intro', (ctx): PreviewInstance => {
  const view = createIntroPage();
  return {
    el: mountInShell(view.el, ctx),
    states: {
      start: () => view.settleReveal(0),
      end: () => view.settleReveal(1),
    },
    play: () => chain(view.reveal(0), view.reveal(1)),
  };
});

/* --- 需求页 ---------------------------------------------------------------- */
registerPreview('need', (ctx): PreviewInstance => {
  const view = createNeedPage();
  return {
    el: mountInShell(view.el, ctx),
    states: {
      start: () => view.settleReveal(0),
      end: () => view.settleReveal(1),
    },
    play: () => chain(view.reveal(0), view.reveal(1)),
  };
});

/* --- 循环页 ---------------------------------------------------------------- */
registerPreview('cycle', (ctx): PreviewInstance => {
  const view = createCyclePage();
  return {
    el: mountInShell(view.el, ctx),
    states: {
      start: () => view.settleReveal(0),
      end: () => view.settleReveal(1),
    },
    play: () => chain(view.reveal(0), view.reveal(1)),
  };
});

/* --- Manim 视频页 ---------------------------------------------------------- */
registerPreview('manim', (ctx): PreviewInstance => {
  const view = createManimPage();
  return {
    el: mountInShell(view.el, ctx),
    states: {
      start: () => view.settleReveal(0),
      end: () => view.settleGenerate(),
      idle: () => view.settleReveal(0),
      generating: () => {
        view.settleReveal(0);
        const tl = view.generate();
        tl.progress(0.62);
        tl.pause();
      },
      preview: () => view.settleGenerate(),
    },
    play: () => chain(view.reveal(0), view.generate()),
  };
});

/* --- 学期总复习文稿 -------------------------------------------------------- */
registerPreview('review', (ctx): PreviewInstance => {
  const view = createReviewDoc();
  return {
    el: mountInShell(view.el, ctx),
    states: {
      start: () => {
        view.settleReveal();
      },
      mid: () => {
        view.settleReveal();
        view.settleScroll();
        const scroller = view.el.querySelector<HTMLElement>('.pg-rdoc__scroll');
        if (scroller) scroller.scrollTop = (scroller.scrollHeight - scroller.clientHeight) * 0.46;
      },
      end: () => {
        view.settleReveal();
        view.settleScroll();
      },
    },
    play: () => chain(view.reveal(0), view.slowScroll(42)),
  };
});

/* --- Thanks --------------------------------------------------------------- */
registerPreview('thanks', (ctx): PreviewInstance => {
  const view = createThanks();
  return {
    el: mountInShell(view.el, ctx),
    states: {
      start: () => view.settleEnter(),
      end: () => view.settleEnter(),
    },
    play: () => view.enter(),
  };
});

/* --- 老师的 PPT（DOM 版 / Canvas 版，完整 1920×1080） ----------------------- */
registerPreview('teacher', (): PreviewInstance => {
  const view = createTeacherSlide();
  return {
    el: plain(view.el, 'pv-plain--full'),
    states: {
      start: () => view.settle(),
      end: () => view.settle(),
    },
    play: () => view.enter(),
  };
});

registerPreview('teacher-canvas', (): PreviewInstance => {
  const canvas = document.createElement('canvas');
  canvas.width = 1920;
  canvas.height = 1080;
  canvas.className = 'pv-canvas';
  const draw = (p: number): void => drawTeacherSlideToCanvas(canvas, p);
  draw(1);
  return {
    el: plain(canvas, 'pv-plain--full'),
    states: {
      start: () => draw(1),
      end: () => draw(1),
    },
    play: () => {
      const state = { p: 0 };
      const tl = gsap.timeline({ paused: true });
      tl.to(state, { p: 1, duration: 3.2, ease: 'none', onUpdate: () => draw(state.p) });
      return tl;
    },
  };
});

/* --- 本地算力 / STT（压在笔记本内部 3D 场景上的玻璃卡） -------------------- */
registerPreview('stt', (ctx): PreviewInstance => {
  const theme = ctx.params.get('theme') === 'light' ? 'light' : 'dark';
  const view = createSttPage({ theme });
  return {
    el: plain(view.el, theme === 'dark' ? 'pv-plain--laptop' : 'pv-plain--frame'),
    states: {
      start: () => view.settleReveal(0),
      end: () => view.settleReveal(1),
    },
    play: () => chain(view.reveal(0), view.reveal(1)),
  };
});
