/**
 * src/steps/scene/helpers.ts — 镜头/转场/图层的小工具（编排层私有）。
 *
 * - 相机姿态插值：位置 lerp + 四元数 slerp + fov lerp（和 world 模块的机位算法一致）；
 * - 手持感：位置/滚转的极轻微噪声（两端包络为 0，中段最强），避免匀速生硬；
 * - 白闪 / 径向过渡、CSS 暗角开关、#ui 图层透明度、逻辑坐标换算；
 * - 调试钩子：把当前步骤 timeline 暴露到 window.__lastTl（验证脚本逐帧截图用）。
 */
import * as THREE from 'three';
import type { Step, StepCtx } from '../../core/director';
import { world } from '../shared/world';
import type { CameraPose, FlyPath, FlyPathPose } from '../../world/classroom';

export const LOGICAL_W = 1920;
export const LOGICAL_H = 1080;

export interface Pose {
  position: THREE.Vector3;
  quaternion: THREE.Quaternion;
  fov: number;
}

export function poseOf(camera: THREE.PerspectiveCamera): Pose {
  return {
    position: camera.position.clone(),
    quaternion: camera.quaternion.clone(),
    fov: camera.fov,
  };
}

export function poseFromCameraPose(pose: CameraPose): Pose {
  return {
    position: pose.position.clone(),
    quaternion: pose.quaternion.clone(),
    fov: pose.fov,
  };
}

export function clonePose(pose: Pose): Pose {
  return { position: pose.position.clone(), quaternion: pose.quaternion.clone(), fov: pose.fov };
}

export function applyPose(camera: THREE.PerspectiveCamera, pose: Pose): void {
  camera.position.copy(pose.position);
  camera.quaternion.copy(pose.quaternion);
  if (Math.abs(camera.fov - pose.fov) > 1e-4) {
    camera.fov = pose.fov;
    camera.updateProjectionMatrix();
  }
  camera.updateMatrixWorld(true);
}

/** 相机之间的姿态插值（out 可复用；不传则新建）。 */
export function lerpPose(a: Pose, b: Pose, t: number, out?: Pose): Pose {
  const target = out ?? clonePose(a);
  target.position.copy(a.position).lerp(b.position, t);
  target.quaternion.copy(a.quaternion).slerp(b.quaternion, t);
  target.fov = a.fov + (b.fov - a.fov) * t;
  return target;
}

const _right = new THREE.Vector3();
const _up = new THREE.Vector3();
const _q = new THREE.Quaternion();

/**
 * 手持噪声：t 是这一步的归一化进度 0..1；包络在中段最强、两端归零。
 * 返回米级位移（相机局部 right/up 方向）与滚转角（弧度）。
 */
export function handheld(t: number, amp = 1): [number, number, number] {
  const c = Math.min(1, Math.max(0, t));
  const env = Math.sin(Math.PI * c) ** 1.6 * amp;
  const x = (Math.sin(c * 21.3) * 0.0042 + Math.sin(c * 47.7) * 0.0016) * env;
  const y = (Math.cos(c * 17.9) * 0.0036 + Math.sin(c * 39.1) * 0.0013) * env;
  const roll = (Math.sin(c * 12.7) * 0.0032 + Math.cos(c * 31.1) * 0.0012) * env;
  return [x, y, roll];
}

/** 在相机局部坐标系里叠加手持噪声（progress 0..1 的包络：两端 0、中段最强）。 */
export function applyHandheld(camera: THREE.PerspectiveCamera, progress: number, amp = 1): void {
  const [x, y, roll] = handheld(progress, amp);
  if (x === 0 && y === 0 && roll === 0) return;
  camera.updateMatrixWorld(true);
  _right.setFromMatrixColumn(camera.matrixWorld, 0);
  _up.setFromMatrixColumn(camera.matrixWorld, 1);
  camera.position.addScaledVector(_right, x).addScaledVector(_up, y);
  _q.setFromAxisAngle(new THREE.Vector3(0, 0, 1), roll);
  camera.quaternion.multiply(_q);
}

/** 静帧上的相机微呼吸（t 秒，无包络；用于"机位不动但画面活着"的停留段）。 */
export function camDrift(camera: THREE.PerspectiveCamera, t: number, amp = 1): void {
  const x = (Math.sin(t * 0.43) * 0.012 + Math.sin(t * 1.31) * 0.004) * amp;
  const y = Math.cos(t * 0.37) * 0.009 * amp;
  camera.updateMatrixWorld(true);
  _right.setFromMatrixColumn(camera.matrixWorld, 0);
  _up.setFromMatrixColumn(camera.matrixWorld, 1);
  camera.position.addScaledVector(_right, x).addScaledVector(_up, y);
}

/** 应用长镜头路径在 u 处的机位（progress 驱动手持包络，0 = 无抖动）。 */
export function applyFlyPose(
  camera: THREE.PerspectiveCamera,
  path: FlyPath,
  u: number,
  progress = 0,
  handheldAmp = 1,
): FlyPathPose {
  const pose = path.getPoseAt(u);
  camera.position.copy(pose.position);
  camera.quaternion.copy(pose.quaternion);
  if (Math.abs(camera.fov - pose.fov) > 1e-4) {
    camera.fov = pose.fov;
    camera.updateProjectionMatrix();
  }
  if (progress > 0 && handheldAmp > 0) applyHandheld(camera, progress, handheldAmp);
  camera.updateMatrixWorld(true);
  return pose;
}

/** 从 eye 看向 target 的机位（up = +Y）。 */
export function lookPose(eye: THREE.Vector3, target: THREE.Vector3, fov: number): Pose {
  const m = new THREE.Matrix4().lookAt(eye, target, new THREE.Vector3(0, 1, 0));
  return {
    position: eye.clone(),
    quaternion: new THREE.Quaternion().setFromRotationMatrix(m),
    fov,
  };
}

/**
 * 复刻 world/space 的 flyIn 拉远轨迹（方向 nlerp + 距离 easeOutQuart + 四元数 slerp）。
 * k = 0..1 线性时间；k=1 时精确落在 wide 预设。
 */
export function applySpaceFlight(
  camera: THREE.PerspectiveCamera,
  from: Pose,
  to: Pose,
  k: number,
): void {
  const ease = 1 - Math.pow(1 - Math.min(1, Math.max(0, k)), 4);
  const dirFrom = from.position.clone().normalize();
  const dirTo = to.position.clone().normalize();
  const dir = dirFrom.lerp(dirTo, ease).normalize();
  const distFrom = from.position.length();
  const distTo = to.position.length();
  const dist = distFrom + (distTo - distFrom) * ease;
  camera.position.copy(dir).multiplyScalar(dist);
  camera.quaternion.slerpQuaternions(from.quaternion, to.quaternion, ease);
  const fov = from.fov + (to.fov - from.fov) * ease;
  if (Math.abs(camera.fov - fov) > 1e-4) {
    camera.fov = fov;
    camera.updateProjectionMatrix();
  }
  camera.updateMatrixWorld(true);
}

export function smoothstep(a: number, b: number, x: number): number {
  const t = Math.min(1, Math.max(0, (x - a) / Math.max(1e-6, b - a)));
  return t * t * (3 - 2 * t);
}

/** 场景逻辑坐标换算：元素包围盒 → 1920×1080 逻辑坐标。 */
export function logicalRectOf(el: Element): { x: number; y: number; width: number; height: number } {
  const stageEl = document.getElementById('stage') ?? document.body;
  const sr = stageEl.getBoundingClientRect();
  const r = el.getBoundingClientRect();
  const sx = sr.width > 0 ? LOGICAL_W / sr.width : 1;
  const sy = sr.height > 0 ? LOGICAL_H / sr.height : 1;
  return {
    x: (r.left - sr.left) * sx,
    y: (r.top - sr.top) * sy,
    width: r.width * sx,
    height: r.height * sy,
  };
}

/* ---------------------------------------------------------------- 注入样式 */

const STYLE_ID = 'steps3d-style';
function ensureStyles(): void {
  if (document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = `
.step3d-flash {
  position: absolute;
  inset: 0;
  z-index: 90;
  pointer-events: none;
  opacity: 0;
  /* 径向爆闪：中心纯白、边缘快速透明 —— 只盖住切换瞬间，不做整屏灰 */
  background: radial-gradient(circle at 50% 47%, #ffffff 0%, rgba(248,251,255, 0.97) 20%, rgba(226,237,255, 0.7) 44%, rgba(198,216,248, 0.26) 66%, rgba(180,200,240, 0) 86%);
}
.step3d-exitfs {
  position: absolute;
  right: 26px;
  bottom: 24px;
  z-index: 91;
  height: 58px;
  display: inline-flex;
  align-items: center;
  gap: 10px;
  padding: 0 24px 0 18px;
  border: 1px solid rgb(15 23 42 / 12%);
  border-radius: 999px;
  background: rgb(255 255 255 / 94%);
  color: #0f172a;
  font-family: "Inter", "PingFang SC", "Noto Sans CJK SC", sans-serif;
  font-size: 24px;
  font-weight: 600;
  box-shadow: 0 18px 50px rgb(2 6 23 / 35%);
  pointer-events: none;
  opacity: 0;
  transform: translateY(8px);
}
.step3d-exitfs__icon {
  display: inline-flex;
  width: 28px;
  height: 28px;
  color: #1f6feb;
}
.step3d-exitfs__icon svg { width: 100%; height: 100%; }
#stage::before { transition: opacity 0.6s ease; }
#stage.vg-off::before { opacity: 0; transition: none; }
`;
  document.head.appendChild(style);
}

/** 白闪/径向过渡层（overlay 内，z-index 90）。 */
export function ensureFlash(ctx: StepCtx): HTMLElement {
  ensureStyles();
  let el = ctx.overlay.querySelector<HTMLElement>('.step3d-flash');
  if (!el) {
    el = document.createElement('div');
    el.className = 'step3d-flash';
    ctx.overlay.appendChild(el);
  }
  el.dataset.owner = '3d';
  el.style.display = '';
  return el;
}

export function flashUp(tl: StepCtx['tl'], el: HTMLElement, at: number, dur = 0.12): void {
  tl.fromTo(el, { opacity: 0 }, { opacity: 1, duration: dur, ease: 'power2.in' }, at);
}

export function flashDown(tl: StepCtx['tl'], el: HTMLElement, at: number, dur = 0.5): void {
  tl.to(el, { opacity: 0, duration: dur, ease: 'power2.out' }, at);
}

/** CSS 暗角开关（hero 屏幕无缝切换时需要关掉：DOM 态没有暗角）。 */
export function setVignette(enabled: boolean): void {
  document.getElementById('stage')?.classList.toggle('vg-off', !enabled);
}

/** 同步截取当前 WebGL 画布，做成覆盖在 overlay 上的 2D 快照（场景间平滑叠化用）。 */
export function captureStageOverlay(ctx: StepCtx, zIndex = 86): HTMLCanvasElement | null {
  try {
    ctx.stage.renderNow();
  } catch {
    /* ignore */
  }
  const src = ctx.stage.canvas;
  const canvas = document.createElement('canvas');
  canvas.width = LOGICAL_W;
  canvas.height = LOGICAL_H;
  const g = canvas.getContext('2d');
  if (!g) return null;
  try {
    g.drawImage(src, 0, 0, LOGICAL_W, LOGICAL_H);
  } catch (err) {
    console.warn('[steps3d] 画布快照失败', err);
    return null;
  }
  canvas.className = 'step3d-snap';
  markOwned3d(canvas);
  canvas.style.cssText = `position:absolute;left:0;top:0;width:${LOGICAL_W}px;height:${LOGICAL_H}px;z-index:${zIndex};pointer-events:none;display:block;opacity:1;`;
  ctx.overlay.appendChild(canvas);
  return canvas;
}

/* ---------------------------------------------------------------- 3d 自有 DOM 登记 / 清理 */

/** 本编排层（3d 步骤）在 #ui / #overlay 里创建的全部 DOM 根节点。 */
export const OWNED_DOM_SELECTOR =
  '.step3d-flash, .step3d-exitfs, .step3d-frame, .step3d-snap, .pg-tsl, .pg-stt, .sk-space-label, .sk-space-label__svg';

/** 标记某个节点属于 3d 步骤（steps-ui 会在其 settle 里兜底隐藏 [data-owner="3d"]）。 */
export function markOwned3d(el: HTMLElement): void {
  el.dataset.owner = '3d';
}

/**
 * 同步隐藏所有 3d 步骤创建的 DOM（瞬隐，不做淡出）。
 * 每个 3d 步骤的 settle 开头、以及 exit 时调用，保证任意跳转（G 菜单/后退/深链）
 * 都不会把自己的数据卡、STT 玻璃卡、老师 DOM 幻灯片、白闪遮罩等留在画面上。
 */
export function hideOwnedDom3d(ctx: StepCtx): void {
  for (const root of [ctx.ui, ctx.overlay]) {
    for (const el of root.querySelectorAll<HTMLElement>(OWNED_DOM_SELECTOR)) {
      el.dataset.owner = '3d';
      el.style.display = 'none';
      if (el.classList.contains('sk-space-label')) el.dataset.visible = '0';
    }
  }
}

/** 把 cleanup 置成 display:none 的节点恢复可见（本步自己要用的 DOM）。 */
export function restoreOwned(el: HTMLElement | null | undefined): void {
  if (!el) return;
  el.dataset.owner = '3d';
  el.style.display = '';
}

/** 按选择器恢复（例如太空数据卡的引线 SVG，无法从 SpaceLabel 句柄拿到）。 */
export function restoreOwnedBySelector(ctx: StepCtx, selector: string): void {
  for (const root of [ctx.ui, ctx.overlay]) {
    for (const el of root.querySelectorAll<HTMLElement>(selector)) {
      el.dataset.owner = '3d';
      el.style.display = '';
    }
  }
}

/** 本编排层拥有的 3d 步骤 id（exit 时判断下一个步骤是否仍由 3d 接管）。 */
export const SCENE_STEP_IDS = [
  'teacher-ppt',
  'particles',
  'laptop-dive',
  'timelapse',
  'earth',
  'thanks',
] as const;

export function isSceneStep(stepId: string): boolean {
  return (SCENE_STEP_IDS as readonly string[]).includes(stepId);
}

/**
 * 3d 步骤 exit 的统一收尾：同步清走本编排层创建的 DOM；
 * 若下一个步骤不是 3d 步骤，再停止 3D 渲染（释放 GPU）。
 */
export function finishSceneExit(ctx: StepCtx, next: Step): void {
  hideOwnedDom3d(ctx);
  world.setNightFill(0);
  if (!isSceneStep(next.id)) world.activate(null);
}

/* ---------------------------------------------------------------- 调试钩子 */

interface DebugWindow extends Window {
  __lastTl?: StepCtx['tl'] | null;
  __worldActive?: string | null;
  __stepId?: string;
}

/** 暴露当前步骤 timeline 与场景状态（仅用于验证脚本/调试，无语义副作用）。 */
export function trackStep(ctx: StepCtx, stepId: string): void {
  const w = window as DebugWindow;
  w.__lastTl = ctx.tl;
  w.__stepId = stepId;
}

export function nextFrame(): Promise<void> {
  return new Promise((resolve) => window.requestAnimationFrame(() => resolve()));
}

/**
 * 在时间线的指定位置挂副作用回调（会随快进 / instant 一起触发）。
 * core/timeline.ts 的 add() 只支持追加到末尾，这里直接走 gsap raw.call。
 */
export function callAt(tl: StepCtx['tl'], at: number, fn: () => void): void {
  tl.raw.call(fn, undefined, at);
}
