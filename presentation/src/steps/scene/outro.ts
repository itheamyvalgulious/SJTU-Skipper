/**
 * src/steps/scene/outro.ts — 3D 世界的后半段（精简后的 4 个超级步骤）：
 *
 *   laptop-dive  实时抓 manim 视频帧合成到 3D 笔记本屏幕 → 拉肩 → 冲入转轴暗部进入主板内部
 *                 → 刚切入机内立刻叠加无底框电影感 STT HUD 并以 3.2s 渐进显示全部数字
 *                 （与 3.5s 低飞同步完成，停在 GPU 主板 + 完整 HUD）
 *   timelapse    白闪回教室 → 紧凑昼夜时间流逝（同学含 hero 自然进出）→ 无需点击直接一镜推向
 *                 主角电脑屏幕 → 交叉淡入「初等数论 · 学期总复习」并立即持续缓滚到文末
 *   earth        review 当前滚动画面随 3D 镜头同步拉远（DOM 贴屏透视投影，不跳回首页）→
 *                 升空叠化太空 → 地球偏左 + 右侧无框极简数据排版（大数字/发丝线/折线引线）
 *   thanks       太空中虚拟鼠标点"退出全屏"→ 平滑缩回居中无假边框 Thanks 壳
 */
import * as THREE from 'three';
import type { Step, StepCtx } from '../../core/director';
import type { Classroom, FlyPath } from '../../world/classroom';
import type { SpaceLabel } from '../../world/space';
import { gsap } from 'gsap';
import { USAGE, createSttPage } from '../../ui/pages';
import { attachTimeline } from '../../ui/timeline-utils';
import { world } from '../shared/world';
import {
  activateNow,
  concealApp,
  ensureTab,
  getApp,
  getReviewDoc,
  getThanks,
  mountTab,
  revealApp,
  settleLayerMode,
} from './_app';
import {
  applyFlyPose,
  applySpaceFlight,
  applyPose,
  callAt,
  camDrift,
  captureStageOverlay,
  clonePose,
  ensureFlash,
  finishSceneExit,
  flashDown,
  flashUp,
  hideOwnedDom3d,
  lerpPose,
  LOGICAL_H,
  LOGICAL_W,
  logicalRectOf,
  lookPose,
  markOwned3d,
  poseFromCameraPose,
  restoreOwned,
  restoreOwnedBySelector,
  setVignette,
  smoothstep,
  trackStep,
  type Pose,
} from './helpers';

/* ---------------------------------------------------------------- 共享 */

let cachedPath: FlyPath | null = null;
function flyPathFor(classroom: Classroom): FlyPath {
  if (!cachedPath) cachedPath = classroom.createFlyPath();
  return cachedPath;
}

function waypointU(path: FlyPath, label: string): number {
  return path.waypoints.find((w) => w.label === label)?.u ?? 0;
}

function cam(ctx: StepCtx): THREE.PerspectiveCamera {
  return world.classCamera;
}

/** 主角笔记本转轴/键盘缝隙近景机位（教室侧俯冲落点，衔接机内 fly 的 p=0）。 */
function heroDivePose(classroom: Classroom): Pose {
  classroom.object3D.updateMatrixWorld(true);
  const group = classroom.heroLaptop.group;
  // 贴近转轴与键盘后缘的暗部缝隙：视野被深色键盘/转轴填满，近处安全超过 near=0.05
  const eye = new THREE.Vector3(0.012, 0.102, 0.082);
  const target = new THREE.Vector3(0, 0.014, -0.025);
  group.localToWorld(eye);
  group.localToWorld(target);
  return lookPose(eye, target, 58);
}

/* ---------------------------------------------------------------- manim 实时帧合成 */

interface LiveScreen {
  canvas: HTMLCanvasElement;
  ctx: CanvasRenderingContext2D;
  texture: THREE.CanvasTexture;
}
let manimLiveScreen: LiveScreen | null = null;

function ensureManimLiveScreen(): LiveScreen {
  if (manimLiveScreen) return manimLiveScreen;
  const canvas = document.createElement('canvas');
  canvas.width = 1920;
  canvas.height = 1080;
  const ctx = canvas.getContext('2d');
  if (!ctx) throw new Error('[steps3d] 无法创建 Canvas2D（laptop-dive 实时屏幕合成）');
  const texture = world.createCanvasTexture(canvas);
  manimLiveScreen = { canvas, ctx, texture };
  return manimLiveScreen;
}

function roundRectPath(
  g: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  radius: number,
): void {
  const r = Math.max(0, Math.min(radius, w / 2, h / 2));
  g.beginPath();
  if (r <= 0.01) {
    g.rect(x, y, w, h);
    return;
  }
  g.moveTo(x + r, y);
  g.arcTo(x + w, y, x + w, y + h, r);
  g.arcTo(x + w, y + h, x, y + h, r);
  g.arcTo(x, y + h, x, y, r);
  g.arcTo(x, y, x + w, y, r);
  g.closePath();
}

/** 重绘 manim 播放器底部的标题遮罩（视频帧覆盖了 snapshot 中的旧画面）。 */
function drawManimOverlay(g: CanvasRenderingContext2D, video: HTMLVideoElement): void {
  const overlay = video
    .closest('.pg-manim__player')
    ?.querySelector<HTMLElement>('.pg-manim__video-overlay');
  if (!overlay) return;
  const r = logicalRectOf(overlay);
  if (r.width <= 0 || r.height <= 0) return;
  const grad = g.createLinearGradient(0, r.y, 0, r.y + r.height);
  grad.addColorStop(0, 'rgba(4,8,14,0)');
  grad.addColorStop(1, 'rgba(4,8,14,0.84)');
  g.fillStyle = grad;
  g.fillRect(r.x, r.y, r.width, r.height);

  const drawText = (el: HTMLElement | null): void => {
    if (!el) return;
    const text = el.textContent ?? '';
    if (!text) return;
    const tr = logicalRectOf(el);
    const cs = getComputedStyle(el);
    const fontSize = parseFloat(cs.fontSize) || 24;
    const leading = Math.max(0, (tr.height - fontSize) / 2);
    g.font = `${cs.fontStyle} ${cs.fontWeight} ${fontSize}px ${cs.fontFamily}`;
    g.fillStyle = cs.color;
    g.textBaseline = 'top';
    g.fillText(text, tr.x, tr.y + leading);
  };
  drawText(overlay.querySelector<HTMLElement>('.pg-manim__video-title'));
  drawText(overlay.querySelector<HTMLElement>('.pg-manim__video-range'));
}

/**
 * 进入 laptop-dive 的瞬间，把 manim 页当前真正显示的画面合成为 hero 屏幕贴图：
 * 以 manim 快照为底（保证 shell/排版逐像素一致），把当前 <video> 的实时帧按元素矩形
 * 叠加进去并重绘底部标题遮罩 —— 彻底消除“视频在播却硬跳回静帧”的闪切。
 */
async function applyLiveManimHeroScreen(classroom: Classroom): Promise<void> {
  const snapshot = await world.snapshotTexture('manim');
  const screen = ensureManimLiveScreen();
  const g = screen.ctx;
  g.save();
  g.setTransform(1, 0, 0, 1, 0, 0);
  g.clearRect(0, 0, 1920, 1080);
  const bg = snapshot.image as CanvasImageSource | undefined;
  if (bg) {
    try {
      g.drawImage(bg, 0, 0, 1920, 1080);
    } catch {
      /* 快照未就绪时保持空白，随后由视频/占位覆盖 */
    }
  }
  const video = document.querySelector<HTMLVideoElement>('.pg-manim__video');
  if (video && video.readyState >= 2 && video.videoWidth > 0 && video.videoHeight > 0) {
    const vr = logicalRectOf(video);
    if (vr.width > 2 && vr.height > 2) {
      const player = video.closest<HTMLElement>('.pg-manim__player');
      const pr = player ? logicalRectOf(player) : vr;
      const style = player ? getComputedStyle(player) : null;
      const radius = style ? parseFloat(style.borderTopLeftRadius || '0') || 0 : 0;
      g.save();
      roundRectPath(g, pr.x, pr.y, pr.width, pr.height, radius);
      g.clip();
      g.fillStyle = '#0b0f16';
      g.fillRect(pr.x, pr.y, pr.width, pr.height);
      // 视频 CSS 为 object-fit: contain —— 按等比缩放置中绘制
      const scale = Math.min(vr.width / video.videoWidth, vr.height / video.videoHeight);
      const dw = video.videoWidth * scale;
      const dh = video.videoHeight * scale;
      const dx = vr.x + (vr.width - dw) / 2;
      const dy = vr.y + (vr.height - dh) / 2;
      try {
        g.drawImage(video, dx, dy, dw, dh);
      } catch {
        /* 解码未就绪：保留 snapshot 画面 */
      }
      drawManimOverlay(g, video);
      g.restore();
    }
  }
  g.restore();
  screen.texture.needsUpdate = true;
  classroom.setHeroScreen(screen.texture);
}

/* ---------------------------------------------------------------- STT 视图适配 */

let sttView: ReturnType<typeof createSttPage> | null = null;

interface SttProgressiveApi {
  revealProgressive?: (duration?: number) => gsap.core.Timeline;
  settleProgressive?: () => void;
}

function ensureSttView(ctx: StepCtx): ReturnType<typeof createSttPage> {
  if (!sttView) {
    sttView = createSttPage({ theme: 'dark' });
    ctx.ui.appendChild(sttView.el);
  }
  markOwned3d(sttView.el);
  restoreOwned(sttView.el);
  return sttView;
}

function clearSttView(): void {
  sttView?.el.remove();
  sttView = null;
}

/** 调无底框 HUD 的渐进时间线（兼容旧版本的 reveal(0)+reveal(1) 回退）。 */
function attachSttProgressive(
  raw: gsap.core.Timeline,
  view: ReturnType<typeof createSttPage>,
  duration: number,
  at: number,
): void {
  const api = view as unknown as SttProgressiveApi;
  if (typeof api.revealProgressive === 'function') {
    const prog = api.revealProgressive(duration);
    attachTimeline(raw, prog, at);
    return;
  }
  attachTimeline(raw, view.reveal(0), at);
  attachTimeline(raw, view.reveal(1), at + Math.max(0.4, duration * 0.55));
}

function settleSttFinal(view: ReturnType<typeof createSttPage>): void {
  const api = view as unknown as SttProgressiveApi;
  if (typeof api.settleProgressive === 'function') {
    api.settleProgressive();
    return;
  }
  view.settleReveal(1);
}

/* ---------------------------------------------------------------- laptop-dive */

function makeLaptopDiveStep(): Step {
  let snapEl: HTMLCanvasElement | null = null;

  return {
    id: 'laptop-dive',
    title: '飞入笔记本 · 本地 STT',
    async enter(ctx: StepCtx) {
      trackStep(ctx, 'laptop-dive');
      ctx.cursor.hide();
      const classroom = await world.ensureClassroom();
      const laptop = await world.ensureLaptopReady();
      hideOwnedDom3d(ctx);
      clearSttView();
      // 实时合成当前 manim 画面到 hero 屏幕（与 DOM 1:1；视频停在当前精确帧）
      await applyLiveManimHeroScreen(classroom);
      world.resetClassroomAfterDissolve();
      classroom.object3D.visible = true;
      world.classScene.fog = classroom.fog;

      const flash = ensureFlash(ctx);
      flash.style.opacity = '0';
      const camera = cam(ctx);
      const path = flyPathFor(classroom);
      const overU = waypointU(path, 'overShoulder');
      const overPose: Pose = (() => {
        const p = path.getPoseAt(overU);
        return { position: p.position.clone(), quaternion: p.quaternion.clone(), fov: p.fov };
      })();
      const heroPose = poseFromCameraPose(classroom.cameras.getHeroScreenCameraPose(35, 16 / 9));
      const divePose = heroDivePose(classroom);

      applyPose(camera, heroPose);
      setVignette(false);
      world.activate('class');
      ctx.stage.renderNow();
      settleLayerMode(ctx, 'both');

      // STT 无底框 HUD 预先挂好并量好尺寸（透明等待机内切换那一刻）
      const stt = ensureSttView(ctx);
      stt.el.style.opacity = '0';

      // DOM（manim 页）→ 实时合成的 3D 笔记本屏幕：短淡出无缝衔接（同一内容/当前帧）
      ctx.tl.fromTo(
        ctx.ui,
        { opacity: 1 },
        { opacity: 0, duration: 0.26, ease: 'power2.inOut' },
        0.01,
      );
      const pullStart = 0.26;
      callAt(ctx.tl, pullStart, () => {
        concealApp(ctx);
        settleLayerMode(ctx, 'gl');
        setVignette(true);
      });

      // 1) 从 manim 屏幕平滑拉出到肩后
      const pull = { u: 0 };
      ctx.tl.to(
        pull,
        {
          u: overU,
          duration: 1.25,
          ease: 'power2.inOut',
          onUpdate: () => {
            const progress = pull.u / Math.max(1e-6, overU);
            applyFlyPose(camera, path, pull.u, progress * 0.55, 0.55);
          },
        },
        pullStart,
      );
      const overDone = pullStart + 1.25;

      // 2) 连续加速俯冲直奔转轴/键盘缝隙
      const dive = { k: 0 };
      const diveDur = 1.3;
      ctx.tl.to(
        dive,
        {
          k: 1,
          duration: diveDur,
          ease: 'power2.in',
          onUpdate: () => {
            const pose = lerpPose(overPose, divePose, dive.k);
            const arc = Math.sin(Math.PI * dive.k);
            pose.position.x += arc * 0.055;
            pose.position.y += arc * 0.025;
            applyPose(camera, pose);
          },
        },
        overDone,
      );
      const diveDone = overDone + diveDur;
      callAt(ctx.tl, diveDone, () => applyPose(camera, divePose));
      const swapAt = diveDone + 0.12;

      // 3) 柔和光晕 + 定格帧叠化进入笔记本内部
      ctx.tl.fromTo(
        flash,
        { opacity: 0 },
        { opacity: 0.5, duration: 0.22, ease: 'power1.in' },
        swapAt - 0.2,
      );
      ctx.tl.to(flash, { opacity: 0, duration: 0.5, ease: 'power2.out' }, swapAt + 0.02);
      const snapFade = { t: 0 };
      ctx.tl.to(
        snapFade,
        {
          t: 1,
          duration: 0.48,
          ease: 'power2.inOut',
          onUpdate: () => {
            if (snapEl) snapEl.style.opacity = String(1 - snapFade.t);
          },
        },
        swapAt + 0.04,
      );
      callAt(ctx.tl, swapAt, () => {
        applyPose(camera, divePose);
        snapEl?.remove();
        snapEl = captureStageOverlay(ctx, 86);
        world.gpuLoad = 0.16;
        laptop.setFlyProgress(world.laptopCamera, 0);
        world.activate('laptop');
        // 进入机内后立刻让 #ui 层可见，STT 无底框 HUD 才能叠在 3D 主板上
        settleLayerMode(ctx, 'both');
      });
      callAt(ctx.tl, swapAt + 0.54, () => {
        snapEl?.remove();
        snapEl = null;
      });

      // 4) 机内低飞 3.5s 与 STT HUD 渐进呈现 3.2s 完全同步：
      //    刚切入主板内部那一刻（swapAt）立刻淡入 HUD 并开始逐个浮现核心数字，不等飞行播完。
      const fly = { p: 0 };
      const flyDur = 3.5;
      ctx.tl.to(
        fly,
        {
          p: 1,
          duration: flyDur,
          ease: 'none',
          onUpdate: () => laptop.setFlyProgress(world.laptopCamera, fly.p),
        },
        swapAt,
      );
      const flyEnd = swapAt + flyDur;
      callAt(ctx.tl, flyEnd, () => {
        laptop.setFlyProgress(world.laptopCamera, 1);
        world.gpuLoad = 1;
      });

      const hudAt = swapAt + 0.02;
      ctx.tl.fromTo(
        stt.el,
        { opacity: 0 },
        { opacity: 1, duration: 0.45, ease: 'power2.out' },
        hudAt,
      );
      attachSttProgressive(ctx.tl.raw, stt, 3.2, hudAt + 0.04);

      const load = { g: 0.16 };
      ctx.tl.to(
        load,
        {
          g: 1,
          duration: 3.0,
          ease: 'power1.inOut',
          onUpdate: () => {
            world.gpuLoad = load.g;
          },
        },
        hudAt + 0.15,
      );
      callAt(ctx.tl, swapAt + 3.35, () => {
        world.gpuLoad = 1;
      });

      // 到达 GPU 终点后机位微微活着（等 HUD 收尾）
      const drift = { t: 0 };
      ctx.tl.to(
        drift,
        {
          t: 0.55,
          duration: 0.55,
          ease: 'none',
          onUpdate: () => {
            laptop.setFlyProgress(world.laptopCamera, 1);
            camDrift(world.laptopCamera, drift.t, 0.55);
          },
        },
        flyEnd,
      );
      await ctx.tl.play();
    },
    settle(ctx: StepCtx) {
      snapEl?.remove();
      snapEl = null;
      hideOwnedDom3d(ctx);
      if (!world.laptop) world.ensureLaptop();
      if (!world.laptop) return;
      world.gpuLoad = 1;
      world.laptop.setFlyProgress(world.laptopCamera, 1);
      world.activate('laptop');
      world.restorePixelRatio('laptop');
      setVignette(true);
      concealApp(ctx);
      settleLayerMode(ctx, 'both');
      const view = ensureSttView(ctx);
      view.el.style.opacity = '1';
      settleSttFinal(view);
    },
    exit(ctx: StepCtx, next: Step) {
      snapEl?.remove();
      snapEl = null;
      clearSttView();
      finishSceneExit(ctx, next);
    },
  };
}

/* ---------------------------------------------------------------- 复习文稿共享 */

interface ReviewDocAmbientApi {
  startAmbientScroll?: (pxPerSec?: number) => void;
  stopAmbientScroll?: () => void;
}

let reviewDocVisible = false;
let activeReviewDoc: ReturnType<typeof getReviewDoc> | null = null;
let fallbackScrollRaf = 0;

/** 启动持续匀速缓滚（直到文末；不阻塞点击）。优先用 ReviewDocView 原生实现。 */
function startReviewAmbient(doc: ReturnType<typeof getReviewDoc>, pxPerSec = 36): void {
  activeReviewDoc = doc;
  const api = doc as unknown as ReviewDocAmbientApi;
  if (typeof api.startAmbientScroll === 'function') {
    api.startAmbientScroll(pxPerSec);
    return;
  }
  // 并行开发期间的兜底实现（p2-pages-notes 合入后自动走原生实现）
  if (fallbackScrollRaf) cancelAnimationFrame(fallbackScrollRaf);
  const scroller = doc.el.querySelector<HTMLElement>('.pg-rdoc__scroll');
  if (!scroller) return;
  let last = performance.now();
  const step = (now: number): void => {
    const dt = Math.min(0.1, Math.max(0, (now - last) / 1000));
    last = now;
    const max = Math.max(0, scroller.scrollHeight - scroller.clientHeight);
    if (scroller.scrollTop < max - 0.5) {
      scroller.scrollTop = Math.min(max, scroller.scrollTop + pxPerSec * dt);
      const fill = doc.el.querySelector<HTMLElement>('.pg-rdoc__progress-fill');
      if (fill) fill.style.transform = `scaleX(${max > 0 ? scroller.scrollTop / max : 0})`;
      fallbackScrollRaf = requestAnimationFrame(step);
    } else {
      fallbackScrollRaf = 0;
    }
  };
  fallbackScrollRaf = requestAnimationFrame(step);
}

function stopReviewAmbient(doc: ReturnType<typeof getReviewDoc> | null = activeReviewDoc): void {
  const api = doc as unknown as ReviewDocAmbientApi | null;
  api?.stopAmbientScroll?.();
  if (fallbackScrollRaf) cancelAnimationFrame(fallbackScrollRaf);
  fallbackScrollRaf = 0;
}

/**
 * 复习文稿 / Thanks 步骤的应用壳状态：显式固定布局与页签集合。
 * 深链（快照来源）与顺序播放必须完全一致，否则交叉淡入时内容会"错位/跳一下"。
 */
function settleReadingShell(ctx: StepCtx, activeTab: string): void {
  const app = getApp(ctx);
  // 复位可能残留的全屏壳状态（browserChrome:false 的无假边框壳由 setLayout 统一居中）
  app.shell.setFullscreen(false);
  app.shell.settleExitFullscreen();
  for (const title of ['课次', '笔记', '分段笔记', '完整笔记', 'Manim 视频']) {
    ensureTab(app, title);
  }
  ensureTab(app, activeTab);
  app.shell.setLayout('center-only');
}

/**
 * 预热：复习文稿的 markdown + KaTeX 预渲染（bootWorld 空闲队列调用）。
 * 首次进入 timelapse 的文稿段时不再有内容空白期；深链/跳转同样即时可见。
 */
export function prewarmReviewDoc(): void {
  try {
    const ctxLike = { ui: world.uiEl, overlay: world.overlayEl } as unknown as StepCtx;
    getReviewDoc(ctxLike);
  } catch (err) {
    console.warn('[steps3d] 复习文稿预渲染失败（步骤内会重试）', err);
  }
}

/* ---------------------------------------------------------------- timelapse */

function timelapsePose(): Pose {
  return lookPose(
    new THREE.Vector3(0.9, 3.05, -2.6),
    new THREE.Vector3(0.35, 1.75, 3.6),
    50,
  );
}

function timelapseEndPoseFor(base: Pose): Pose {
  const pose = clonePose(base);
  const fwd = new THREE.Vector3(0, 0, -1).applyQuaternion(base.quaternion);
  pose.position.addScaledVector(fwd, 0.15);
  return pose;
}

function makeTimelapseStep(): Step {
  return {
    id: 'timelapse',
    title: '时间流逝 → 学期总复习文稿',
    async enter(ctx: StepCtx) {
      trackStep(ctx, 'timelapse');
      ctx.cursor.hide();
      const classroom = await world.ensureClassroom();
      const reviewSnapshot = await world.snapshotTexture('review');
      world.resetClassroomAfterDissolve();
      classroom.object3D.visible = true;
      world.classScene.fog = classroom.fog;
      clearSttView();
      const flash = ensureFlash(ctx);
      flash.style.opacity = '0';
      const camera = cam(ctx);
      const base = timelapsePose();

      // 复习文稿 DOM 预先挂好（透明），结尾直接交叉淡入
      settleReadingShell(ctx, '学期复习');
      const app = getApp(ctx);
      const doc = getReviewDoc(ctx);
      activeReviewDoc = doc;
      mountTab(app, '学期复习', doc.el);
      activateNow(app, '学期复习');
      settleLayerMode(ctx, 'gl');
      concealApp(ctx);

      flashUp(ctx.tl, flash, 0, 0.09);
      callAt(ctx.tl, 0.08, () => {
        clearSttView();
        applyPose(camera, base);
        classroom.setTimeOfDay(0.25);
        world.setNightFill(0);
        world.activate('class');
        world.setPixelRatioLimit(0.9);
        concealApp(ctx);
        settleLayerMode(ctx, 'gl');
      });
      flashDown(ctx.tl, flash, 0.08, 0.22);
      setVignette(true);

      // 1) 紧凑流畅的昼夜时间流逝（5 圈，3.52s）：
      //    每次人走出门同步变暗（0.25 → 0.72），人走进来落座同步变明（0.72 → 0.25），
      //    5 圈 = 5 次清清楚楚的「人出变暗 → 人进变明」节律。
      const tlStart = 0.26;
      const tlDur = 3.52;
      const applyCycleLight = (p: number): void => {
        // p ∈ [0, 0.47]: 人走出门 → 渐暗；p ∈ [0.47, 1]: 人走进来 → 渐明
        const dark =
          p < 0.47
            ? smoothstep(0.05, 0.42, p)
            : 1 - smoothstep(0.5, 0.88, p);
        classroom.setTimeOfDay(0.25 + dark * 0.47);
        world.setNightFill(dark * 0.42);
      };
      callAt(ctx.tl, tlStart, () => {
        applyCycleLight(0);
        classroom.playTimelapse({
          cycles: 5,
          startCycleDuration: 1.15,
          endCycleDuration: 0.36,
          phaseJitter: 0.1,
          onProgress: (p) => applyCycleLight(p),
          onDone: () => applyCycleLight(1),
        });
      });
      const seq = { c: 0 };
      const applyTl = (): void => {
        const pose = clonePose(base);
        const fwd = new THREE.Vector3(0, 0, -1).applyQuaternion(base.quaternion);
        pose.position.addScaledVector(fwd, 0.15 * seq.c);
        applyPose(camera, pose);
      };
      ctx.tl.to(
        seq,
        { c: 1, duration: tlDur, ease: 'power1.inOut', onUpdate: applyTl },
        tlStart,
      );
      const tlEnd = tlStart + tlDur;
      callAt(ctx.tl, tlEnd, () => {
        classroom.stopTimelapse();
        classroom.setTimeOfDay(0.25);
        world.setNightFill(0);
      });
      const timelapseEndPose = timelapseEndPoseFor(base);

      // 2) 中间无需点击：无缝一镜推向主角电脑屏幕（屏幕已是复习文稿画面）
      const heroPose = poseFromCameraPose(classroom.cameras.getHeroScreenCameraPose(35, 16 / 9));
      const pushStart = tlEnd;
      const pushDur = 1.42;
      callAt(ctx.tl, pushStart - 0.04, () => {
        classroom.setHeroScreen(reviewSnapshot);
      });
      const push = { k: 0 };
      ctx.tl.to(
        push,
        {
          k: 1,
          duration: pushDur,
          ease: 'power2.inOut',
          onUpdate: () => {
            const pose = lerpPose(timelapseEndPose, heroPose, push.k);
            const env = Math.sin(Math.PI * push.k) ** 1.6 * 0.4;
            if (env > 0.001) {
              pose.position.x += Math.sin(push.k * 13.7) * 0.008 * env;
              pose.position.y += Math.cos(push.k * 11.3) * 0.006 * env;
            }
            applyPose(camera, pose);
          },
        },
        pushStart,
      );
      const pushEnd = pushStart + pushDur; // 5.13
      callAt(ctx.tl, pushEnd, () => applyPose(camera, heroPose));

      // 3) 交叉淡入复习文稿 DOM；文稿出现即 enter 结束，同时立刻启动持续缓滚
      const fadeStart = pushEnd - 0.24;
      const fadeDur = 0.4;
      callAt(ctx.tl, fadeStart - 0.02, () => {
        revealApp(ctx, 0);
        settleLayerMode(ctx, 'both');
        setVignette(false);
      });
      callAt(ctx.tl, fadeStart, () => {
        doc.settleReveal();
        reviewDocVisible = true;
      });
      ctx.tl.to(app.wrap, { opacity: 1, duration: fadeDur, ease: 'power1.inOut' }, fadeStart);
      const fadeEnd = fadeStart + fadeDur; // 5.29
      callAt(ctx.tl, fadeEnd, () => {
        applyPose(camera, heroPose);
        world.restorePixelRatio('class');
        setVignette(true);
        settleLayerMode(ctx, 'both');
        startReviewAmbient(doc, 36);
      });
      await ctx.tl.play();
    },
    settle(ctx: StepCtx) {
      hideOwnedDom3d(ctx);
      const classroom = world.classroom;
      if (!classroom) return;
      const heroPose = poseFromCameraPose(classroom.cameras.getHeroScreenCameraPose(35, 16 / 9));
      applyPose(cam(ctx), heroPose);
      world.activate('class');
      world.restorePixelRatio('class');
      setVignette(true);
      settleReadingShell(ctx, '学期复习');
      const app = getApp(ctx);
      const doc = getReviewDoc(ctx);
      activeReviewDoc = doc;
      mountTab(app, '学期复习', doc.el);
      activateNow(app, '学期复习');
      revealApp(ctx, 1);
      settleLayerMode(ctx, 'both');
      restoreOwned(doc.el);
      doc.settleReveal();
      reviewDocVisible = true;
      startReviewAmbient(doc, 36);
    },
    exit(ctx: StepCtx, next: Step) {
      stopReviewAmbient(activeReviewDoc);
      finishSceneExit(ctx, next);
    },
  };
}

/* ---------------------------------------------------------------- earth */

/** 右侧 2×2 通透开放网格（文字放大至 1.5 倍后的宽裕排版；相对上海光点投影的偏移） */
const EARTH_COL1_OFFSET_X = 420;
const EARTH_COL2_OFFSET_X = 875;
const EARTH_TOP_OFFSET_Y = -255;
const EARTH_BOTTOM_OFFSET_Y = 175;
const EARTH_LABEL_SPECS: Array<{
  main: number;
  sub: string;
  unit?: string;
  decimals?: number;
  offsetX: number;
  offsetY: number;
  ruleWidth: number;
}> = [
  {
    main: USAGE.fullNotes,
    sub: '完整笔记',
    unit: '节',
    offsetX: EARTH_COL1_OFFSET_X,
    offsetY: EARTH_TOP_OFFSET_Y,
    ruleWidth: 220,
  },
  {
    main: 3.3,
    sub: '累计 Token（约）',
    unit: '亿',
    decimals: 1,
    offsetX: EARTH_COL2_OFFSET_X,
    offsetY: EARTH_TOP_OFFSET_Y,
    ruleWidth: 270,
  },
  {
    main: USAGE.chunkNotes,
    sub: '分段笔记',
    unit: '段',
    offsetX: EARTH_COL1_OFFSET_X,
    offsetY: EARTH_BOTTOM_OFFSET_Y,
    ruleWidth: 230,
  },
  {
    main: USAGE.transcriptHours,
    sub: '课堂转写',
    unit: '小时',
    decimals: 1,
    offsetX: EARTH_COL2_OFFSET_X,
    offsetY: EARTH_BOTTOM_OFFSET_Y,
    ruleWidth: 290,
  },
];

let earthLabels: SpaceLabel[] | null = null;

const EARTH_STYLE_ID = 'step3d-earth-styles';

function ensureEarthLabelStyles(): void {
  if (typeof document === 'undefined' || document.getElementById(EARTH_STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = EARTH_STYLE_ID;
  style.textContent = `
/* 极简无框遥测排版：推倒深色圆角卡，保留清晰数字 + 发丝线 + 冷灰标签 */
.sk-space-label.step3d-earth-label {
  font-family: "Inter", "SF Pro Display", "PingFang SC", "HarmonyOS Sans SC", "Noto Sans CJK SC", "Microsoft YaHei", sans-serif;
  z-index: 6;
  transition: opacity 780ms cubic-bezier(.22,.61,.36,1), filter 780ms cubic-bezier(.22,.61,.36,1);
}
.sk-space-label.step3d-earth-label .sk-space-label__card {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  min-width: 0;
  padding: 0;
  border: 0;
  border-radius: 0;
  background: none;
  box-shadow: none;
  transform: translateY(-50%);
}
.sk-space-label.step3d-earth-label .sk-space-label__value {
  order: 1;
  display: flex;
  align-items: baseline;
  gap: 14px;
  white-space: nowrap;
}
.sk-space-label.step3d-earth-label .sk-space-label__num {
  font-family: "Inter", "SF Pro Display", "Helvetica Neue", "PingFang SC", sans-serif;
  font-size: 123px;
  line-height: 0.92;
  font-weight: 300;
  letter-spacing: -0.035em;
  font-variant-numeric: tabular-nums;
  color: #F2F8FF;
  text-shadow: 0 0 32px rgba(102, 184, 255, 0.28), 0 0 8px rgba(220, 240, 255, 0.18);
}
.sk-space-label.step3d-earth-label .sk-space-label__unit {
  font-size: 39px;
  line-height: 1;
  font-weight: 600;
  color: #70BCFF;
  letter-spacing: 0.04em;
  text-shadow: 0 0 16px rgba(102, 184, 255, 0.34);
}
.sk-space-label.step3d-earth-label .sk-space-label__rule {
  order: 2;
  width: 240px;
  height: 1.5px;
  margin: 18px 0 14px;
  border-radius: 0;
  background: linear-gradient(90deg, rgba(102, 184, 255, 0.45) 0%, rgba(102, 184, 255, 0) 100%);
  box-shadow: none;
}
.sk-space-label.step3d-earth-label .sk-space-label__sub {
  order: 3;
  margin-top: 0;
  font-size: 35px;
  line-height: 1.25;
  font-weight: 500;
  color: #A8BEDA;
  letter-spacing: 0.05em;
  white-space: nowrap;
}
.sk-space-label__svg.step3d-earth-svg {
  transition: opacity 780ms cubic-bezier(.22,.61,.36,1);
}
.sk-space-label__svg.step3d-earth-svg path {
  stroke: rgba(102, 184, 255, 0.42);
  stroke-width: 1;
  stroke-opacity: 1;
  fill: none;
  filter: drop-shadow(0 0 3px rgba(102, 184, 255, 0.28));
}
.sk-space-label__svg.step3d-earth-svg circle {
  fill: #9ED8FF;
  filter: drop-shadow(0 0 4px rgba(102, 184, 255, 0.55));
}
.sk-space-label__svg.step3d-earth-svg .step3d-earth-endglow { fill-opacity: 0.16; }
.sk-space-label__svg.step3d-earth-svg .step3d-earth-enddot { fill-opacity: 0.95; }
`;
  document.head.appendChild(style);
}

const SVG_NS = 'http://www.w3.org/2000/svg';

/**
 * 重塑单条数据的引线与排版：
 * - 2×2 网格的 4 条数据由「锚点光源 → 水平干线 → 两根垂直总线（中段水平馈线相连）→
 *   四根行支线」组成精致折线，每段只描一次边、绝不重叠；锚点光源圆点只画一次；
 * - 每条支线末端补一个微弱发光端点小圆点；
 * - 发丝线宽度按格微调，保持错落的呼吸感。
 */
function customizeEarthLabel(label: SpaceLabel, index: number, ruleWidth: number): void {
  const root = label.element;
  const rule = root.querySelector<HTMLElement>('.sk-space-label__rule');
  if (rule) {
    rule.style.width = `${ruleWidth}px`;
    // spaceLabel.ts 用内联样式写了旧渐变/发光，这里覆盖为极细冰蓝发丝线
    rule.style.background =
      'linear-gradient(90deg, rgba(102, 184, 255, 0.45) 0%, rgba(102, 184, 255, 0) 100%)';
    rule.style.boxShadow = 'none';
  }

  const svg = root.nextElementSibling as SVGSVGElement | null;
  if (!svg || svg.tagName.toLowerCase() !== 'svg') return;
  svg.classList.add('step3d-earth-svg');
  svg.dataset.owner = '3d';

  const path = svg.querySelector<SVGPathElement>('path');
  const dots = Array.from(svg.querySelectorAll<SVGCircleElement>('circle'));
  // 四个标签锚定同一个上海光点：只让第 0 条保留原始发光锚点，避免 4 倍叠加
  if (index !== 0) {
    for (const dot of dots) dot.style.display = 'none';
  }

  const endGlow = document.createElementNS(SVG_NS, 'circle');
  endGlow.setAttribute('r', '6.5');
  endGlow.setAttribute('cx', '0');
  endGlow.setAttribute('cy', '0');
  endGlow.setAttribute('class', 'step3d-earth-endglow');
  const endDot = document.createElementNS(SVG_NS, 'circle');
  endDot.setAttribute('r', '2.1');
  endDot.setAttribute('cx', '0');
  endDot.setAttribute('cy', '0');
  endDot.setAttribute('class', 'step3d-earth-enddot');
  svg.append(endGlow, endDot);

  if (!path) return;
  const originalSet = path.setAttribute.bind(path);
  const trunk1X = LOGICAL_W * 0.495; // ≈ 950（第一列左侧留白，适配 1.5× 放大排版）
  const trunk2X = LOGICAL_W * 0.728; // ≈ 1398（第二列左侧留白）
  const setAttr = (name: string, value: string): void => {
    if (name !== 'd') {
      originalSet(name, value);
      return;
    }
    const m =
      /M\s*(-?[\d.]+)\s+(-?[\d.]+)\s+L\s*(-?[\d.]+)\s+(-?[\d.]+)\s+L\s*(-?[\d.]+)\s+(-?[\d.]+)/.exec(
        value,
      );
    if (!m) {
      originalSet(name, value);
      return;
    }
    const sx = parseFloat(m[1]);
    const sy = parseFloat(m[2]);
    const edgeX = parseFloat(m[5]);
    const cardY = parseFloat(m[6]);
    let d: string;
    if (index === 0) {
      // 左上：锚点水平干线 + 第一根垂直总线上半段 + 支线
      d = `M ${sx.toFixed(1)} ${sy.toFixed(1)} L ${trunk1X.toFixed(1)} ${sy.toFixed(1)} L ${trunk1X.toFixed(1)} ${cardY.toFixed(1)} L ${edgeX.toFixed(1)} ${cardY.toFixed(1)}`;
    } else if (index === 1) {
      // 右上：中段水平馈线连到第二根总线 + 上半段 + 支线
      d = `M ${trunk1X.toFixed(1)} ${sy.toFixed(1)} L ${trunk2X.toFixed(1)} ${sy.toFixed(1)} L ${trunk2X.toFixed(1)} ${cardY.toFixed(1)} L ${edgeX.toFixed(1)} ${cardY.toFixed(1)}`;
    } else if (index === 2) {
      // 左下：第一根垂直总线下半段 + 支线
      d = `M ${trunk1X.toFixed(1)} ${sy.toFixed(1)} L ${trunk1X.toFixed(1)} ${cardY.toFixed(1)} L ${edgeX.toFixed(1)} ${cardY.toFixed(1)}`;
    } else {
      // 右下：第二根垂直总线下半段 + 支线
      d = `M ${trunk2X.toFixed(1)} ${sy.toFixed(1)} L ${trunk2X.toFixed(1)} ${cardY.toFixed(1)} L ${edgeX.toFixed(1)} ${cardY.toFixed(1)}`;
    }
    originalSet(name, d);
    endGlow.setAttribute('cx', edgeX.toFixed(1));
    endGlow.setAttribute('cy', cardY.toFixed(1));
    endDot.setAttribute('cx', edgeX.toFixed(1));
    endDot.setAttribute('cy', cardY.toFixed(1));
  };
  (path as unknown as { setAttribute: (n: string, v: string) => void }).setAttribute = setAttr;
}

function ensureEarthLabels(): SpaceLabel[] {
  const space = world.space;
  if (!space) return [];
  // UI 步骤的 clearForeignOverlays 会移除 #overlay 里的 data-owner="3d" 节点（只删
  // 标签根节点、不删 SVGElement）；若标签已脱离 DOM 必须销毁重建，否则文字永远消失。
  if (earthLabels && (!earthLabels[0] || !earthLabels[0].element.isConnected)) {
    for (const label of earthLabels) {
      try {
        label.dispose();
      } catch {
        /* ignore */
      }
    }
    earthLabels = null;
  }
  if (!earthLabels) {
    ensureEarthLabelStyles();
    earthLabels = EARTH_LABEL_SPECS.map((spec, index) => {
      const label = space.createLabel(spec.main, spec.sub, {
        unit: spec.unit,
        decimals: spec.decimals,
        screenOffset: { x: spec.offsetX, y: spec.offsetY },
        className: 'step3d-earth-label',
        leaderInset: 18,
      });
      label.element.dataset.owner = '3d';
      label.element.dataset.earthIndex = String(index);
      customizeEarthLabel(label, index, spec.ruleWidth);
      return label;
    });
  }
  return earthLabels;
}

/** cleanup 会把卡片和引线 SVG 置成 display:none；重新进入太空时恢复显示。 */
function restoreEarthLabelDisplay(ctx: StepCtx, labels: SpaceLabel[]): void {
  for (const label of labels) restoreOwned(label.element);
  restoreOwnedBySelector(ctx, '.sk-space-label__svg');
}

function resetEarthLabels(labels: SpaceLabel[]): void {
  for (const label of labels) {
    label.hide();
    label.setValue(0);
  }
}

function settleEarthLabels(labels: SpaceLabel[]): void {
  labels.forEach((label, index) => {
    label.show();
    label.setValue(EARTH_LABEL_SPECS[index]?.main ?? 0);
  });
}

/* ------------------------------------------------ DOM 屏幕透视贴屏（earth 离场） */

const _screenProj = new THREE.Vector3();
const _quad = [0, 0, 0, 0, 0, 0, 0, 0];

function heroScreenWorldCorners(classroom: Classroom): THREE.Vector3[] {
  classroom.object3D.updateMatrixWorld(true);
  const screen = classroom.heroScreen;
  screen.updateWorldMatrix(true, false);
  const w = classroom.heroLaptop.screenWidth / 2;
  const h = classroom.heroLaptop.screenHeight / 2;
  return [
    new THREE.Vector3(-w, h, 0), // top-left
    new THREE.Vector3(w, h, 0), // top-right
    new THREE.Vector3(-w, -h, 0), // bottom-left
    new THREE.Vector3(w, -h, 0), // bottom-right
  ].map((v) => screen.localToWorld(v));
}

function solve8(A: number[][], b: number[]): number[] | null {
  const n = 8;
  for (let i = 0; i < n; i++) {
    let pivot = i;
    for (let r = i + 1; r < n; r++) {
      if (Math.abs(A[r][i] ?? 0) > Math.abs(A[pivot][i] ?? 0)) pivot = r;
    }
    if (Math.abs(A[pivot][i] ?? 0) < 1e-12) return null;
    if (pivot !== i) {
      const tmpA = A[i];
      A[i] = A[pivot];
      A[pivot] = tmpA;
      const tmpB = b[i];
      b[i] = b[pivot];
      b[pivot] = tmpB;
    }
    const div = A[i][i];
    for (let c = i; c < n; c++) A[i][c] /= div;
    b[i] /= div;
    for (let r = 0; r < n; r++) {
      if (r === i) continue;
      const f = A[r][i];
      if (Math.abs(f) < 1e-14) continue;
      for (let c = i; c < n; c++) A[r][c] -= f * A[i][c];
      b[r] -= f * b[i];
    }
  }
  return b;
}

/** 把 1920×1080 矩形精确透视映射到投影后的屏幕四边形（CSS matrix3d）。 */
function quadToMatrix3d(w: number, h: number, q: number[]): number[] {
  const src: Array<[number, number]> = [
    [0, 0],
    [w, 0],
    [0, h],
    [w, h],
  ];
  const A: number[][] = [];
  const rhs: number[] = [];
  for (let i = 0; i < 4; i++) {
    const [u, v] = src[i];
    const x = q[i * 2];
    const y = q[i * 2 + 1];
    A.push([u, v, 1, 0, 0, 0, -u * x, -v * x]);
    rhs.push(x);
    A.push([0, 0, 0, u, v, 1, -u * y, -v * y]);
    rhs.push(y);
  }
  const sol = solve8(A, rhs);
  if (!sol) return [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1];
  const [h11, h12, h13, h21, h22, h23, h31, h32] = sol;
  return [h11, h21, 0, h31, h12, h22, 0, h32, 0, 0, 1, 0, h13, h23, 0, 1];
}

function applyDomScreenTransform(
  el: HTMLElement,
  camera: THREE.PerspectiveCamera,
  corners: THREE.Vector3[],
): void {
  camera.updateMatrixWorld(true);
  for (let i = 0; i < 4; i++) {
    _screenProj.copy(corners[i]).project(camera);
    _quad[i * 2] = (_screenProj.x * 0.5 + 0.5) * LOGICAL_W;
    _quad[i * 2 + 1] = (0.5 - _screenProj.y * 0.5) * LOGICAL_H;
  }
  const m = quadToMatrix3d(LOGICAL_W, LOGICAL_H, _quad);
  el.style.transformOrigin = '0 0';
  el.style.transform = `matrix3d(${m.map((v) => v.toFixed(6)).join(',')})`;
  el.style.willChange = 'transform';
}

function clearDomScreenTransform(el: HTMLElement): void {
  gsap.set(el, { clearProps: 'transform,transformOrigin' });
  el.style.transform = '';
  el.style.transformOrigin = '';
  el.style.willChange = '';
}

function makeEarthStep(): Step {
  let revealed: boolean[] = [];
  let snapEl: HTMLCanvasElement | null = null;
  return {
    id: 'earth',
    title: '地球 · 使用数据',
    async enter(ctx: StepCtx) {
      trackStep(ctx, 'earth');
      ctx.cursor.hide();
      const classroom = await world.ensureClassroom();
      const space = await world.ensureSpace();

      // 确保复习文稿仍在页面上（保留当前滚动位置；深链时在顶部 settle）
      stopReviewAmbient(activeReviewDoc);
      settleReadingShell(ctx, '学期复习');
      const app = getApp(ctx);
      const doc = getReviewDoc(ctx);
      activeReviewDoc = doc;
      mountTab(app, '学期复习', doc.el);
      activateNow(app, '学期复习');
      revealApp(ctx, 1);
      if (!reviewDocVisible) {
        doc.settleReveal();
        reviewDocVisible = true;
      }
      settleLayerMode(ctx, 'both');

      // hero 屏幕贴 review 静态快照（DOM 淡出时笔记本屏幕已缩小，内容错位不可见）
      const snapshot = await world.snapshotTexture('review');
      classroom.setHeroScreen(snapshot);
      world.resetClassroomAfterDissolve();
      classroom.object3D.visible = true;
      world.classScene.fog = classroom.fog;
      // 升空段切回明亮白天教室（时间流逝夜段已结束）
      classroom.setTimeOfDay(0.25);
      world.setNightFill(0);

      const labels = ensureEarthLabels();
      restoreEarthLabelDisplay(ctx, labels);
      resetEarthLabels(labels);
      revealed = labels.map(() => false);
      snapEl?.remove();
      snapEl = null;

      const camera = cam(ctx);
      const path = flyPathFor(classroom);
      const heroPose = poseFromCameraPose(classroom.cameras.getHeroScreenCameraPose(35, 16 / 9));
      const hallPose = poseOfFly(path, waypointU(path, 'hallWide'));
      const escapePose = lookPose(
        new THREE.Vector3(0.4, 7.4, 13.5),
        new THREE.Vector3(0, 2.4, -4),
        52,
      );
      const screenCorners = heroScreenWorldCorners(classroom);

      applyPose(camera, heroPose);
      world.activate('class');
      setVignette(false);
      settleLayerMode(ctx, 'both');
      applyDomScreenTransform(app.wrap, camera, screenCorners);

      // 1) DOM 当前滚动画面随 3D 镜头同步拉远（精确透视贴屏，不跳回文稿首页）
      const pull1 = { k: 0 };
      const pull1Dur = 1.15;
      ctx.tl.to(
        pull1,
        {
          k: 1,
          duration: pull1Dur,
          ease: 'power2.inOut',
          onUpdate: () => {
            const pose = lerpPose(heroPose, hallPose, pull1.k);
            applyPose(camera, pose);
            applyDomScreenTransform(app.wrap, camera, screenCorners);
          },
        },
        0,
      );
      callAt(ctx.tl, 0.68, () => setVignette(true));
      ctx.tl.to(
        app.wrap,
        { opacity: 0, duration: 0.44, ease: 'power1.inOut' },
        0.72,
      );
      const pull2Start = pull1Dur;
      callAt(ctx.tl, pull2Start, () => {
        concealApp(ctx);
        settleLayerMode(ctx, 'gl');
        clearDomScreenTransform(app.wrap);
      });

      // 2) 教室继续升空冲出
      const pull2 = { k: 0 };
      ctx.tl.to(
        pull2,
        {
          k: 1,
          duration: 0.95,
          ease: 'power1.in',
          onUpdate: () => applyPose(camera, lerpPose(hallPose, escapePose, pull2.k)),
        },
        pull2Start,
      );
      const escapeDone = pull2Start + 0.95;
      callAt(ctx.tl, escapeDone, () => applyPose(camera, escapePose));

      // 3) 定格教室升空画面 → 平滑叠化进入太空（上海近景）
      const swapAt = escapeDone + 0.02;
      const from = clonePose(poseFromCameraPose(space.cameraPresets.close));
      const to = clonePose(poseFromCameraPose(space.cameraPresets.wide));
      callAt(ctx.tl, swapAt, () => {
        snapEl?.remove();
        snapEl = captureStageOverlay(ctx, 86);
        applyPose(world.spaceCamera, clonePose(from));
        world.activate('space');
      });
      const fade = { t: 0 };
      ctx.tl.to(
        fade,
        {
          t: 1,
          duration: 0.62,
          ease: 'power2.inOut',
          onUpdate: () => {
            if (snapEl) snapEl.style.opacity = String(1 - fade.t);
          },
        },
        swapAt + 0.02,
      );
      callAt(ctx.tl, swapAt + 0.68, () => {
        snapEl?.remove();
        snapEl = null;
      });

      // 4) 平滑升空到 wide；无框数据在 64% 处逐组浮现（countUp 自动）
      const flight = { k: 0 };
      const flightDur = 2.5;
      const revealAt = (index: number): number => 0.64 + index * 0.055;
      ctx.tl.to(
        flight,
        {
          k: 1,
          duration: flightDur,
          ease: 'none',
          onUpdate: () => {
            applySpaceFlight(world.spaceCamera, from, to, flight.k);
            for (let i = 0; i < labels.length; i++) {
              if (!revealed[i] && flight.k > revealAt(i)) {
                revealed[i] = true;
                labels[i]?.show(0);
                labels[i]?.countUp(undefined, 1.7);
              }
            }
          },
        },
        swapAt + 0.04,
      );
      const flightEnd = swapAt + 0.04 + flightDur;
      callAt(ctx.tl, flightEnd, () => {
        applySpaceFlight(world.spaceCamera, from, to, 1);
        labels.forEach((label, index) => {
          if (revealed[index]) return;
          revealed[index] = true;
          label.show(0);
          label.countUp(undefined, 1.7);
        });
      });
      ctx.tl.wait(1.25);
      await ctx.tl.play();
    },
    settle(ctx: StepCtx) {
      snapEl?.remove();
      snapEl = null;
      hideOwnedDom3d(ctx);
      const app = getApp(ctx);
      clearDomScreenTransform(app.wrap);
      const space = world.space;
      if (!space) return;
      world.activate('space');
      space.applyPreset('wide');
      const labels = ensureEarthLabels();
      restoreEarthLabelDisplay(ctx, labels);
      settleEarthLabels(labels);
      setVignette(true);
      concealApp(ctx);
      settleLayerMode(ctx, 'gl');
    },
    exit(ctx: StepCtx, next: Step) {
      snapEl?.remove();
      snapEl = null;
      hideEarthLabels();
      const app = getApp(ctx);
      clearDomScreenTransform(app.wrap);
      settleLayerMode(ctx, 'gl');
      finishSceneExit(ctx, next);
    },
  };
}

function hideEarthLabels(): void {
  for (const label of earthLabels ?? []) label.hide();
}

function poseOfFly(path: FlyPath, u: number): Pose {
  const p = path.getPoseAt(u);
  return { position: p.position.clone(), quaternion: p.quaternion.clone(), fov: p.fov };
}

/* ---------------------------------------------------------------- thanks */

function makeExitButton(ctx: StepCtx): HTMLElement {
  const existing = ctx.overlay.querySelector<HTMLElement>('.step3d-exitfs');
  if (existing) {
    markOwned3d(existing);
    existing.style.display = '';
    return existing;
  }
  const el = document.createElement('div');
  el.className = 'step3d-exitfs';
  el.innerHTML = `<span class="step3d-exitfs__icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9 4H5a1 1 0 0 0-1 1v4"/><path d="M15 4h4a1 1 0 0 1 1 1v4"/><path d="M9 20H5a1 1 0 0 1-1-1v-4"/><path d="M15 20h4a1 1 0 0 0 1-1v-4"/></svg></span><span>退出全屏</span>`;
  markOwned3d(el);
  ctx.overlay.appendChild(el);
  return el;
}

function makeThanksStep(): Step {
  let pill: HTMLElement | null = null;
  let frameEl: HTMLCanvasElement | null = null;
  let shrinkRect: { x: number; y: number; width: number; height: number } | null = null;

  return {
    id: 'thanks',
    title: '退出全屏 · Thanks',
    async enter(ctx: StepCtx) {
      trackStep(ctx, 'thanks');
      hideOwnedDom3d(ctx);
      ctx.cursor.show();
      const space = await world.ensureSpace();
      space.applyPreset('wide');
      const labels = ensureEarthLabels();
      restoreEarthLabelDisplay(ctx, labels);
      settleEarthLabels(labels);
      world.activate('space');
      setVignette(true);

      // 共享外壳 + Thanks（先在透明态量好内容区；browserChrome:false 后无假浏览器边框）
      settleReadingShell(ctx, 'Thanks');
      const app = getApp(ctx);
      clearDomScreenTransform(app.wrap);
      const view = getThanks(ctx);
      view.reset();
      mountTab(app, 'Thanks', view.el);
      activateNow(app, 'Thanks');
      revealApp(ctx, 0);
      settleLayerMode(ctx, 'both');
      shrinkRect = logicalRectOf(app.shell.centerBody);
      frameEl?.remove();
      frameEl = null;

      pill = makeExitButton(ctx);
      pill.style.opacity = '0';

      // 虚拟鼠标出现在太空中 → 移到右下角的"退出全屏"并点击（挂入 ctx.tl，一次快进即可完成）
      ctx.cursor.setPos(1150, 618);
      callAt(ctx.tl, 0.02, () => {
        if (ctx.tl.isInstant || ctx.tl.finished) return;
        void ctx.cursor.moveToEl(pill!, 'center', { duration: 1.35, ease: 'power2.inOut' });
      });
      callAt(ctx.tl, 1.58, () => {
        if (ctx.tl.isInstant || ctx.tl.finished) return;
        void ctx.cursor.click();
      });

      ctx.tl.to(pill, { opacity: 1, duration: 0.45, ease: 'power2.out' }, 0.85);
      ctx.tl.to(pill, { opacity: 0, duration: 0.18, ease: 'power2.in' }, 2.42);

      // 单击瞬间（2.5s）：同步截取当前 WebGL 画布贴在 #overlay 上（逐像素一致、零解码延迟）
      const rect = shrinkRect ?? { x: 0, y: 0, width: 1920, height: 1080 };
      const shrink = { k: 0 };
      const fade = { t: 0 };
      callAt(ctx.tl, 2.5, () => {
        frameEl?.remove();
        frameEl = captureStageOverlay(ctx, 85);
        if (frameEl) {
          frameEl.style.borderRadius = '0px';
          frameEl.style.overflow = 'hidden';
          frameEl.style.boxShadow = '0 26px 80px rgb(2 6 23 / 35%)';
          frameEl.style.opacity = '1';
        }
        for (const label of labels) label.hide();
      });
      ctx.tl.to(app.wrap, { opacity: 1, duration: 0.65, ease: 'power2.out' }, 2.56);
      ctx.tl.to(
        shrink,
        {
          k: 1,
          duration: 1.2,
          ease: 'power3.inOut',
          onUpdate: () => {
            if (!frameEl) return;
            const k = shrink.k;
            const mix = (a: number, b: number): number => a + (b - a) * k;
            frameEl.style.left = `${mix(0, rect.x)}px`;
            frameEl.style.top = `${mix(0, rect.y)}px`;
            frameEl.style.width = `${mix(1920, rect.width)}px`;
            frameEl.style.height = `${mix(1080, rect.height)}px`;
            frameEl.style.borderRadius = `${22 * k}px`;
          },
        },
        2.5,
      );
      ctx.tl.to(
        fade,
        {
          t: 1,
          duration: 0.36,
          ease: 'power1.out',
          onUpdate: () => {
            if (frameEl) frameEl.style.opacity = String(1 - fade.t);
          },
        },
        3.48,
      );
      callAt(ctx.tl, 3.88, () => {
        frameEl?.remove();
        frameEl = null;
      });
      ctx.tl.raw.add(view.enter(), 3.05);
      // 空间画面停止渲染（缩到内容区、被外壳遮住之后）
      callAt(ctx.tl, 4.0, () => world.activate(null));
      ctx.tl.wait(0.5);
      await ctx.tl.play();
    },
    settle(ctx: StepCtx) {
      hideOwnedDom3d(ctx);
      frameEl?.remove();
      frameEl = null;
      settleReadingShell(ctx, 'Thanks');
      const app = getApp(ctx);
      clearDomScreenTransform(app.wrap);
      const view = getThanks(ctx);
      view.reset();
      mountTab(app, 'Thanks', view.el);
      activateNow(app, 'Thanks');
      revealApp(ctx, 1);
      settleLayerMode(ctx, 'ui');
      view.settleEnter();
      for (const label of earthLabels ?? []) label.hide();
      if (pill) pill.style.opacity = '0';
      world.activate(null);
    },
    exit(ctx: StepCtx, next: Step) {
      frameEl?.remove();
      frameEl = null;
      hideEarthLabels();
      finishSceneExit(ctx, next);
    },
  };
}

export const outroScene: Step[] = [
  makeLaptopDiveStep(),
  makeTimelapseStep(),
  makeEarthStep(),
  makeThanksStep(),
];
