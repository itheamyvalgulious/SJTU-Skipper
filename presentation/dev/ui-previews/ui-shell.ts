/* ui-shell 预览：应用壳 / 课次页 / 队列日志 / 进度动画 / 退出全屏 / 组件总览 */
import { gsap } from 'gsap';
import { registerPreview, type PreviewContext } from '../ui';
import {
  COURSES,
  DEMO_CLASS,
  brandLogo,
  createShell,
  icon,
  type ShellLayout,
  type ShellView,
} from '../../src/ui/shell';
import {
  createCoursePage,
  createQueueLog,
  createProgressScene,
  loadProgressSequence,
  progressEventTime,
  type CoursePageView,
  type CoursePreset,
  type ProgressSequence,
} from '../../src/ui/course';

/* --------------------------------------------------------------------------
   预览专用样式
   -------------------------------------------------------------------------- */
const STYLE_ID = 'uix-shell-preview-style';
function ensureStyle(): void {
  if (document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = `
    /* 通用舞台 */
    .uix-stage {
      width: 100%;
      height: 100%;
      padding: 40px 56px;
      display: flex;
      justify-content: center;
      background:
        radial-gradient(ellipse 60% 40% at 22% -10%, rgb(11 87 208 / 8%), transparent 70%),
        var(--layer);
      overflow: hidden;
      font-family: var(--font-sans);
      color: var(--fg);
    }
    .uix-queue { width: min(1320px, 100%); height: 100%; min-height: 0; }
    .uix-queue--split .ql__body { flex-direction: row; gap: 20px; }
    .uix-queue--split .ql__queue { flex: 1.16 1 0; min-height: 0; }
    .uix-queue--split .ql__logwrap { flex: 0.84 1 0; min-height: 0; }

    /* 组件总览 */
    .uix-comp {
      width: 100%;
      height: 100%;
      padding: 42px 56px;
      display: flex;
      flex-direction: column;
      gap: 26px;
      background:
        radial-gradient(ellipse 58% 36% at 16% -12%, rgb(11 87 208 / 8%), transparent 70%),
        var(--layer);
      overflow: hidden;
      font-family: var(--font-sans);
      color: var(--fg);
    }
    .uix-comp__head { display: flex; align-items: flex-end; justify-content: space-between; gap: 24px; }
    .uix-comp__title { margin: 0; font-size: 56px; font-weight: 600; letter-spacing: -0.025em; line-height: 1.1; }
    .uix-comp__sub { margin-top: 8px; color: var(--muted); font-size: 23px; }
    .uix-comp__brand { display: flex; align-items: center; gap: 14px; }
    .uix-comp__brand .sk-brand-logo { width: 52px; height: 52px; }
    .uix-comp__wordmark {
      font-size: 34px; font-weight: 600; letter-spacing: -0.02em;
      background: var(--brand-text-gradient); -webkit-background-clip: text; background-clip: text; color: transparent;
    }
    .uix-comp__grid {
      flex: 1 1 auto; min-height: 0;
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      grid-template-rows: repeat(2, minmax(0, 1fr));
      gap: 22px;
    }
    .uix-sec {
      min-height: 0; min-width: 0;
      display: flex; flex-direction: column; gap: 17px;
      padding: 22px 24px;
      border: 1px solid var(--border-subtle);
      border-radius: 24px;
      background: var(--surface);
      box-shadow: var(--shadow-sm);
      overflow: hidden;
    }
    .uix-sec h2 {
      margin: 0; color: var(--fg); font-size: 29px; font-weight: 600; letter-spacing: -0.015em;
    }
    .uix-sec__hint { margin-top: -8px; color: var(--muted); font-size: 20px; }
    .uix-row { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; }
    .uix-row--tight { gap: 8px; }
    .uix-row--end { margin-top: auto; }
    .uix-col { display: flex; flex-direction: column; gap: 12px; }
    .uix-note { color: var(--muted); font-size: 20px; }
    .uix-mini {
      padding: 16px 18px; border-radius: 18px; background: var(--surface-subtle);
      display: flex; flex-direction: column; gap: 10px;
    }
    .uix-mini .sk-kv { min-height: 34px; font-size: 21px; }
    .uix-avatarline { display: flex; align-items: center; gap: 12px; }
    .uix-spinrow { display: flex; align-items: center; gap: 14px; color: var(--muted); font-size: 20px; }

    /* 退出全屏演示用的“太空”画面 */
    .uix-space {
      position: absolute;
      inset: 0;
      z-index: 55;
      container-type: inline-size;
      overflow: hidden;
      background:
        radial-gradient(ellipse 60% 50% at 68% 42%, rgb(37 99 235 / 12%), transparent 62%),
        radial-gradient(ellipse 44% 60% at 18% 88%, rgb(14 165 233 / 8%), transparent 70%),
        #02040a;
      font-family: var(--font-sans);
    }
    .uix-space__star { position: absolute; border-radius: 50%; background: #dbeafe; }
    .uix-space__star--big {
      background: #bfdbfe;
      box-shadow: 0 0 10px 2px rgba(147, 197, 253, 0.7);
    }
    .uix-space__earth {
      position: absolute;
      right: 10.9%;
      top: 15.5%;
      width: 36.5%;
      aspect-ratio: 1 / 1;
      border-radius: 50%;
      background:
        radial-gradient(ellipse 9% 4% at 36% 44%, rgba(16, 185, 129, 0.5), transparent 70%),
        radial-gradient(ellipse 6% 3% at 60% 62%, rgba(20, 83, 45, 0.48), transparent 70%),
        radial-gradient(ellipse 8% 5% at 48% 24%, rgba(30, 64, 175, 0.24), transparent 72%),
        radial-gradient(ellipse 5% 2.4% at 70% 30%, rgba(15, 118, 110, 0.4), transparent 70%),
        radial-gradient(circle at 32% 28%, #b9e2ff 0%, #7cc0ff 10%, #2f86e8 27%, #0d57c4 46%, #073783 65%, #03152f 82%, #01060f 100%);
      box-shadow:
        0 0 180px 44px rgba(37, 99, 235, 0.28),
        0 0 70px 8px rgba(125, 211, 252, 0.2);
    }
    .uix-space__moon {
      position: absolute; left: 16.1%; top: 56.5%;
      width: 2.2%; aspect-ratio: 1 / 1; border-radius: 50%;
      background: radial-gradient(circle at 34% 30%, #f8fafc, #cbd5e1 52%, #64748b 100%);
      box-shadow: 0 0 26px 6px rgba(203, 213, 225, 0.25);
    }
    .uix-space__tag {
      position: absolute; left: 3.33%; bottom: 5.37%;
      display: flex; align-items: center; gap: 0.73cqw;
      color: rgba(219, 234, 254, 0.55);
      font-size: 1.15cqw; letter-spacing: 0.16em;
    }
    .uix-space__tag i {
      width: 0.47cqw; aspect-ratio: 1 / 1; border-radius: 50%;
      background: #38bdf8; box-shadow: 0 0 14px 3px rgba(56, 189, 248, 0.6);
    }
  `;
  document.head.appendChild(style);
}

ensureStyle();

/* --------------------------------------------------------------------------
   公共构建函数
   -------------------------------------------------------------------------- */
interface ShellBundle {
  shell: ShellView;
  course: CoursePageView;
}

function buildShellWithCourse(opts: {
  browserChrome: boolean;
  layout?: ShellLayout;
  preset?: CoursePreset;
  compact?: boolean;
  tabs?: string[];
}): ShellBundle {
  const shell = createShell({
    browserChrome: opts.browserChrome,
    layout: opts.layout ?? 'all',
    tabs: opts.tabs ?? ['课次'],
    rightTab: 'class',
    courses: COURSES,
    selectedClassId: DEMO_CLASS.id,
  });
  const course = createCoursePage({
    preset: opts.preset ?? 'processing',
    compact: opts.compact ?? false,
    rightHosts: {
      class: shell.classPanelHost,
      notes: shell.notesPanelHost,
    },
  });
  shell.mountPage('课次', course.el);
  // 第二个页签只作为视觉层次（内容由 ui-notes worker 负责）
  shell.openTab('完整笔记', { activate: false });
  return { shell, course };
}

function makeSpaceScene(): HTMLElement {
  const el = document.createElement('div');
  el.className = 'uix-space';
  let stars = '';
  for (let i = 0; i < 150; i += 1) {
    const x = ((i * 73.13 + 17) % 100).toFixed(2);
    const y = ((i * 41.77 + 7) % 100).toFixed(2);
    const big = i % 17 === 0;
    const size = big ? 3.2 : i % 5 === 0 ? 2.1 : 1.3;
    const opacity = (0.22 + ((i * 37) % 66) / 100).toFixed(2);
    stars += `<span class="uix-space__star${big ? ' uix-space__star--big' : ''}" style="left:${x}%;top:${y}%;width:${size}px;height:${size}px;opacity:${opacity}"></span>`;
  }
  el.innerHTML = `
    ${stars}
    <div class="uix-space__earth"></div>
    <div class="uix-space__moon"></div>
    <div class="uix-space__tag"><i></i><span>SHANGHAI · 31.2304° N, 121.4737° E</span></div>
  `;
  return el;
}

/* --------------------------------------------------------------------------
   应用壳预览
   -------------------------------------------------------------------------- */
registerPreview('shell', (ctx: PreviewContext) => {
  const wantBrowser = ctx.state !== 'plain';
  const { shell } = buildShellWithCourse({
    browserChrome: wantBrowser,
    compact: wantBrowser,
    preset: 'processing',
  });

  const states: Record<string, () => void> = {
    browser: () => {},
    plain: () => {},
    all: () => shell.setLayout('all'),
    'center-only': () => shell.setLayout('center-only'),
    'center+right': () => shell.setLayout('center+right'),
    full: () => shell.setLayout('full'),
  };

  return {
    el: shell.el,
    states,
    play() {
      const t = gsap.timeline({ paused: true });
      t.fromTo(shell.el, { opacity: 0 }, { opacity: 1, duration: 0.45, ease: 'power2.out' });
      if (shell.getLayout() !== 'all') {
        const layoutTl = shell.animateLayout('all', { duration: 0.9 });
        t.add(layoutTl, 0.05);
        layoutTl.paused(false);
      }
      return t;
    },
  };
});

/* --------------------------------------------------------------------------
   退出全屏预览
   -------------------------------------------------------------------------- */
registerPreview('exit-fullscreen', () => {
  const { shell } = buildShellWithCourse({
    browserChrome: true,
    compact: true,
    preset: 'processing',
  });
  const space = makeSpaceScene();
  shell.el.appendChild(space);

  function showFullscreen(): void {
    if (space.parentElement !== shell.el) shell.el.appendChild(space);
    space.style.display = '';
    space.style.opacity = '';
    shell.setFullscreen(true);
  }

  return {
    el: shell.el,
    states: {
      start: () => {
        showFullscreen();
      },
      mid: () => {
        showFullscreen();
        const t = shell.animateExitFullscreen(space);
        t.progress(0.52);
      },
      end: () => {
        showFullscreen();
        const t = shell.animateExitFullscreen(space);
        t.progress(1);
      },
    },
    play() {
      showFullscreen();
      return shell.animateExitFullscreen(space);
    },
  };
});

/* --------------------------------------------------------------------------
   课次页预览
   -------------------------------------------------------------------------- */
registerPreview('course-page', (ctx: PreviewContext) => {
  const { shell, course } = buildShellWithCourse({
    browserChrome: false,
    compact: false,
    preset: ctx.state === 'done' ? 'done' : 'processing',
  });
  return {
    el: shell.el,
    states: {
      processing: () => course.setPreset('processing'),
      done: () => course.setPreset('done'),
      'progress-start': () => course.setPreset('progress-start'),
      end: () => course.setPreset('done'),
    },
  };
});

/* --------------------------------------------------------------------------
   任务队列 + 日志预览
   -------------------------------------------------------------------------- */
registerPreview('queue-log', async (ctx: PreviewContext) => {
  let seq: ProgressSequence | null = null;
  try {
    seq = await loadProgressSequence();
  } catch (err) {
    console.warn('[ui-shell] 无法加载进度序列', err);
  }

  const stage = document.createElement('div');
  stage.className = 'uix-stage';
  const wrap = document.createElement('div');
  wrap.className = 'uix-queue uix-queue--split';
  const queue = createQueueLog({
    preset: 'processing',
    showPool: true,
    openGroups: ['chunks', 'writing', 'review'],
    classTitle: '数学分析（荣誉）III',
    classSubtitle: '12-09 07:55-09:45 录播',
  });
  wrap.appendChild(queue.el);
  stage.appendChild(wrap);

  const allLines = () =>
    seq
      ? seq.events.map((event) => ({
          time: progressEventTime(seq as ProgressSequence, event.t),
          level: event.level,
          text: event.line,
        }))
      : [];
  const startLines = () =>
    seq
      ? seq.events.slice(0, 21).map((event) => ({
          time: progressEventTime(seq as ProgressSequence, event.t),
          level: event.level,
          text: event.line,
        }))
      : [];

  const seedStart = () => {
    queue.reset();
    queue.setLog(startLines());
    queue.queueEl.scrollTop = 0;
  };
  const seedEnd = () => {
    queue.settleEnd();
    for (const key of ['media', 'stt', 'vlm', 'chunks', 'outline']) queue.setGroupOpen(key, false);
    for (const key of ['writing', 'review', 'publish']) queue.setGroupOpen(key, true);
    queue.setLog(allLines());
    requestAnimationFrame(() => {
      queue.queueEl.scrollTop = 0;
    });
  };

  return {
    el: stage,
    states: {
      start: seedStart,
      processing: seedStart,
      end: seedEnd,
      done: seedEnd,
    },
  };
});

/* --------------------------------------------------------------------------
   进度动画预览
   -------------------------------------------------------------------------- */
registerPreview('progress', async (ctx: PreviewContext) => {
  const seq = await loadProgressSequence();
  const scene = createProgressScene({
    sequence: seq,
    totalChunks: seq.source_class.chunks,
  });

  return {
    el: scene.el,
    states: {
      start: () => scene.showStart(seq),
      mid: () => {
        const t = scene.buildTimeline(seq, { duration: 5 });
        t.progress(0.52);
      },
      end: () => scene.applyAll(seq),
    },
    play: () => {
      scene.showStart(seq);
      return scene.buildTimeline(seq, { duration: 5 });
    },
  };
});

/* --------------------------------------------------------------------------
   组件总览
   -------------------------------------------------------------------------- */
registerPreview('components', () => {
  const st = (kind: string, label: string, dot = true) =>
    `<span class="sk-status sk-status--${kind}">${dot ? '<span class="sk-status__dot"></span>' : ''}${label}</span>`;
  const el = document.createElement('div');
  el.className = 'uix-comp';
  el.innerHTML = `
    <header class="uix-comp__head">
      <div>
        <h1 class="uix-comp__title">共享组件</h1>
        <p class="uix-comp__sub">SJTU-Skipper 演示版 · 30px 正文 / 68px 控件 / 全胶囊 / 品牌渐变</p>
      </div>
      <div class="uix-comp__brand">
        ${brandLogo()}
        <span class="uix-comp__wordmark">SJTU-Skipper</span>
      </div>
    </header>
    <div class="uix-comp__grid">
      <section class="uix-sec">
        <h2>按钮 · Button</h2>
        <div class="uix-row">
          <button class="sk-btn sk-btn--primary" type="button">${icon('play')}开始处理</button>
          <button class="sk-btn sk-btn--outline" type="button">${icon('folder')}打开课次</button>
        </div>
        <div class="uix-row">
          <button class="sk-btn sk-btn--secondary" type="button">${icon('pause')}暂停处理</button>
          <button class="sk-btn sk-btn--danger" type="button">${icon('trash')}删除输出</button>
        </div>
        <div class="uix-row">
          <button class="sk-btn sk-btn--danger-solid sk-btn--sm" type="button">${icon('trash')}删除笔记</button>
          <button class="sk-btn sk-btn--text sk-btn--sm" type="button">查看日志</button>
          <button class="sk-btn sk-btn--outline sk-btn--icon sk-btn--sm" type="button">${icon('more')}</button>
        </div>
      </section>

      <section class="uix-sec">
        <h2>状态胶囊 · Status</h2>
        <div class="uix-row uix-row--tight">
          ${st('running', '处理中')}
          ${st('done', '已结束', false)}
          ${st('warn', '预警', false)}
        </div>
        <div class="uix-row uix-row--tight">
          ${st('error', '失败', false)}
          ${st('idle', '未开始', false)}
          ${st('live', '直播')}
        </div>
        <div class="uix-row uix-row--end">
          <span class="sk-badge">知识</span>
          <span class="sk-badge sk-badge--success">已发布</span>
          <span class="sk-badge sk-badge--warning">缺口 1 项</span>
          <span class="sk-badge sk-badge--outline">仅画面</span>
        </div>
      </section>

      <section class="uix-sec">
        <h2>页签 · Tabs</h2>
        <div class="sk-tabs">
          <button class="sk-tab is-active" type="button">课次</button>
          <button class="sk-tab" type="button">完整笔记</button>
          <button class="sk-tab" type="button">分段笔记</button>
        </div>
        <div class="sk-tabs sk-tabs--pill">
          <button class="sk-tab is-active" type="button">课次</button>
          <button class="sk-tab" type="button">笔记</button>
        </div>
        <div class="uix-row uix-row--end">
          <button class="sk-switch is-on" type="button"><span class="sk-switch__thumb"></span></button>
          <button class="sk-switch" type="button"><span class="sk-switch__thumb"></span></button>
          <span class="uix-note">开关 on / off</span>
        </div>
      </section>

      <section class="uix-sec">
        <h2>进度条 · Progress</h2>
        <div class="sk-progress-row">
          <span class="sk-progress-row__label">总进度</span>
          <span class="sk-progress-row__value">1:49:53 / 1:49:53 <b>100%</b></span>
          <div class="sk-progress-row__bar sk-progress sk-progress--lg"><div class="sk-progress__track"><div class="sk-progress__fill" style="width:100%"></div></div></div>
        </div>
        <div class="sk-progress-row">
          <span class="sk-progress-row__label">分段笔记</span>
          <span class="sk-progress-row__value">7 / 12 <b>58%</b></span>
          <div class="sk-progress-row__bar sk-progress"><div class="sk-progress__track"><div class="sk-progress__fill" style="width:58%"></div></div></div>
        </div>
        <div class="sk-progress-row">
          <span class="sk-progress-row__label">STT 进度</span>
          <span class="sk-progress-row__value">18:00 / 1:49:53 <b>16%</b></span>
          <div class="sk-progress-row__bar sk-progress"><div class="sk-progress__track"><div class="sk-progress__fill" style="width:16%"></div></div></div>
        </div>
      </section>

      <section class="uix-sec">
        <h2>输入 · Form</h2>
        <button class="sk-select sk-select--block" type="button">直接生成笔记</button>
        <input class="sk-input" value="数学分析（荣誉）III" aria-label="课程" />
        <div class="uix-row">
          <span class="uix-note">生成分段笔记</span>
          <button class="sk-switch is-on" type="button" style="margin-left:auto"><span class="sk-switch__thumb"></span></button>
        </div>
      </section>

      <section class="uix-sec">
        <h2>容器 · Card</h2>
        <div class="uix-mini">
          <div class="uix-avatarline">
            <span class="sk-avatar">陈</span>
            <div>
              <div style="font-size:22px;font-weight:600">陈同学</div>
              <div class="uix-note">Canvas ID: 5231****</div>
            </div>
            <span class="sk-status sk-status--done" style="margin-left:auto">已连接</span>
          </div>
          <div class="sk-kv"><span class="sk-kv__k">课次</span><span class="sk-kv__v">12-09 07:55-09:45</span></div>
          <div class="sk-kv"><span class="sk-kv__k">分段笔记</span><span class="sk-kv__v">12 / 12</span></div>
        </div>
        <div class="uix-spinrow">
          <span class="sk-spinner"></span>
          <span>正在合并分段笔记…</span>
          <span class="sk-badge" style="margin-left:auto">处理中</span>
        </div>
      </section>
    </div>
  `;
  return { el };
});
