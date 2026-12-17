/**
 * src/steps/shared/world.ts — 3D 世界的统一创建 / 预热 / 切换。
 *
 * 职责：
 * - 按需创建并缓存 教室 / 笔记本内部 / 太空 / 粒子 四个世界资源（幂等）；
 * - 单一 stage.onFrame 分发每帧 update（只更新当前激活的场景，不渲染的模块零开销）；
 * - 场景切换：stage.setScene + 画布显隐 + 首帧同步渲染（无缝衔接）；
 * - 预热：figures 在模块 import 期一次性生成（此时还盖着 #boot 启动屏），
 *   其余资源在封面/需求步骤的空闲期用 requestIdleCallback 分批创建 +
 *   renderer.compileAsync 预编译着色器；
 * - 教室粒子化改用整体「线框转化」（classroom.setWireframeTransition，兼容 setDissolve）：
 *   0 = 常态纯净 Early-Z 实体；>0 全模型原地变半透明淡蓝线框并随粒子浮出优雅渐隐。
 */
import * as THREE from 'three';
import type { AudioMeter } from '../../core/audio';
import type { Stage } from '../../core/stage';
import { createClassroom, type Classroom } from '../../world/classroom';
import { createClassroomFigureFactory, prewarmFigures } from '../../world/figures';
import {
  createParticleMorph,
  prepareTitleFont,
  sampleObject3D,
  type ParticleMorph,
} from '../../world/fx-particles';
import { createLaptopInternals, type LaptopInternals } from '../../world/laptop-internals';
import { createSpace, type Space } from '../../world/space';

export type WorldSceneId = 'class' | 'laptop' | 'space';

export interface WorldBindings {
  stage: Stage;
  audio: AudioMeter;
  ui: HTMLElement;
  overlay: HTMLElement;
}

const ASPECT = 16 / 9;
const PARTICLE_COUNT = 28_000;
const SNAPSHOT_NAMES = ['ui-cycle', 'manim', 'review'] as const;

/** p2-world 新增的线框转化接口；兼容旧的 setDissolve 别名。 */
interface ClassroomWireframeApi {
  setWireframeTransition?: (progress: number) => void;
  setDissolve?: (progress: number) => void;
}

function applyClassroomWireframe(classroom: Classroom | null, progress: number): void {
  if (!classroom) return;
  const p = Number.isFinite(progress) ? Math.min(1, Math.max(0, progress)) : 0;
  const api = classroom as unknown as ClassroomWireframeApi;
  if (typeof api.setWireframeTransition === 'function') api.setWireframeTransition(p);
  else api.setDissolve?.(p);
}
export type SnapshotName = (typeof SNAPSHOT_NAMES)[number];

/* --------------------------------------------------------------------------
   figures 预热：必须是 import 期同步一次性生成（约 1-2.5s，无法分片）。
   此时 main.ts 还没创建 Stage，用户看到的是 #boot 启动屏，不会有动画卡顿。
   -------------------------------------------------------------------------- */
let figuresWarmed = false;
export function warmFiguresEarly(): void {
  if (figuresWarmed) return;
  figuresWarmed = true;
  try {
    const t0 = performance.now();
    prewarmFigures();
    console.info(`[steps3d] prewarmFigures ${(performance.now() - t0).toFixed(0)}ms`);
  } catch (err) {
    console.warn('[steps3d] prewarmFigures 失败（将按需生成）', err);
  }
}

const _titleDriftQuat = new THREE.Quaternion();
const _titleDriftEuler = new THREE.Euler();

function makePlaceholderSnapshot(name: string): THREE.CanvasTexture {
  const canvas = document.createElement('canvas');
  canvas.width = 1920;
  canvas.height = 1080;
  const ctx = canvas.getContext('2d');
  if (ctx) {
    const grad = ctx.createLinearGradient(0, 0, 0, 1080);
    grad.addColorStop(0, '#0e1116');
    grad.addColorStop(1, '#05070a');
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, 1920, 1080);
    ctx.fillStyle = 'rgba(143,179,255,0.5)';
    ctx.font = '600 40px system-ui, sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText(`snapshot: ${name}`, 960, 540);
  }
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

/**
 * 粒子化采样源：只取教室 `getSampleableMeshes()` 的精确网格集合（与线框转化的
 * 网格一致，不把透明光片/特效片混进固体粒子云）。
 *
 * fx-particles 的 sampleObject3D 当前入口是 Object3D 根节点；这里用一个不改变
 * 原对象层级的轻量代理把网格列表喂给它。若第一波把入口扩展为数组，也仍走同一条
 * Object3D 路径；极端情况下回退到教室自带采样器。
 */
function sampleClassroomSource(
  classroom: Classroom,
  count: number,
): { positions: Float32Array; colors?: Float32Array } {
  const meshes = classroom.getSampleableMeshes();
  const proxy = {
    visible: true,
    isMesh: false,
    children: meshes,
    updateMatrixWorld: () => {
      for (const mesh of meshes) mesh.updateMatrixWorld(true);
    },
  } as unknown as THREE.Object3D;
  try {
    const samples = sampleObject3D(proxy, count, { seed: 7 });
    if (samples.positions.length >= 3) return samples;
  } catch (err) {
    console.warn('[steps3d] sampleObject3D(meshes) 失败，回退 classroom.sampleSurfacePoints', err);
  }
  return classroom.sampleSurfacePoints(count, { seed: 7 });
}

class WorldManager {
  /** 教室 + 粒子的共享场景（雾由教室模块提供） */
  readonly classScene = new THREE.Scene();
  readonly classCamera = new THREE.PerspectiveCamera(45, ASPECT, 0.05, 220);
  readonly laptopCamera = new THREE.PerspectiveCamera(45, ASPECT, 0.05, 400);
  readonly spaceCamera = new THREE.PerspectiveCamera(40, ASPECT, 0.01, 5000);
  readonly spaceScene = new THREE.Scene();

  classroom: Classroom | null = null;
  laptop: LaptopInternals | null = null;
  space: Space | null = null;
  morph: ParticleMorph | null = null;

  /** 笔记本 GPU 负载（0..1），stt 步骤驱动 */
  gpuLoad = 0;

  /** 时间流逝夜段的补充环境光（timelapse 步骤驱动；不参与教室模块的昼夜曲线） */
  private nightFill: THREE.HemisphereLight | null = null;

  /** 粒子标题成形后的极缓"呼吸"运镜基准（相对基准位姿叠加，不累积） */
  private titleDrift: { position: THREE.Vector3; quaternion: THREE.Quaternion } | null = null;

  private bindings: WorldBindings | null = null;
  private readonly bindWaiters: Array<() => void> = [];
  private activeScene: WorldSceneId | null = null;
  private tickInstalled = false;
  private classroomPromise: Promise<Classroom> | null = null;
  private spacePromise: Promise<Space> | null = null;
  private particlesPromise: Promise<ParticleMorph> | null = null;
  private readonly textureCache = new Map<string, Promise<THREE.Texture>>();

  private prewarmStarted = false;
  private prewarmCursor = 0;
  private prewarmTimer = 0;

  /** 教室是否处于「网格溶解」状态（供延迟恢复判断，不再改 transparent/depthWrite） */
  private dissolveActive = false;
  private dissolveRestorePending = false;

  /* ---------------------------------------------------------------- 绑定 */

  bind(partial: WorldBindings): void {
    this.bindings = partial;
    this.installTick();
    for (const resolve of this.bindWaiters) resolve();
    this.bindWaiters.length = 0;
    (window as unknown as Record<string, unknown>).__world = this;
  }

  /** main.ts 在 director.start() 之后才挂 window.skipperDemo —— 深的资源请求要等绑定。 */
  waitForBindings(): Promise<void> {
    if (this.bindings) return Promise.resolve();
    return new Promise<void>((resolve) => {
      this.bindWaiters.push(resolve);
    });
  }

  private requireBindings(): WorldBindings {
    if (!this.bindings) throw new Error('[steps3d] world 未绑定（先调用 world.bind）');
    return this.bindings;
  }

  get active(): WorldSceneId | null {
    return this.activeScene;
  }

  get audio(): AudioMeter {
    return this.requireBindings().audio;
  }

  get uiEl(): HTMLElement {
    return this.requireBindings().ui;
  }

  get overlayEl(): HTMLElement {
    return this.requireBindings().overlay;
  }

  /** 编排层可注册一个额外的空闲预热任务（如复习文稿的 markdown/KaTeX 预渲染）。 */
  extraPrewarmJob: (() => void) | null = null;

  private installTick(): void {
    if (this.tickInstalled) return;
    this.tickInstalled = true;
    const stage = this.requireBindings().stage;
    stage.onFrame(({ dt, time }) => {
      const active = this.activeScene;
      if (active === 'class') {
        const classroom = this.classroom;
        if (!classroom) return;
        if (classroom.object3D.visible) {
          classroom.update(dt, time, { audioLevel: this.audio.level });
          stage.renderer.toneMappingExposure = classroom.lighting.exposureHint;
        }
        if (this.morph && this.morph.object3D.visible) this.morph.update(dt, time);
        this.applyTitleDrift(time);
      } else if (active === 'laptop') {
        this.laptop?.update(dt, time, { gpuLoad: this.gpuLoad });
      } else if (active === 'space') {
        this.space?.update(dt, time, this.spaceCamera);
      }
    });
  }

  /* ---------------------------------------------------------------- 场景切换 */

  /**
   * 切换激活场景（null = 停止 3D 渲染，释放 GPU；画布隐藏保留最后一帧）。
   * 切换后立即同步渲染一帧，保证 DOM 淡出时看到的已经是新场景。
   *
   * 注意（#16 全站切页黑屏根治）：
   * - 同场景激活必须最先短路，绝不能无故重设 pixelRatio（setPixelRatio 会
   *   无条件重设 canvas.width/height 清空 WebGL 缓冲，产生 1+ 帧纯黑）；
   * - 只有真正发生场景切换 / pixelRatio 变化时才重设，并在同一同步 tick 里
   *   立刻 renderNow()，绝不让缓冲停留在空白态。
   */
  activate(id: WorldSceneId | null): void {
    const b = this.requireBindings();
    if (id === this.activeScene) {
      if (id === null) return;
      // 同场景：保持 pixelRatio 不变（避免清空 WebGL 缓冲）；相机由调用方接管，
      // 清掉旧的呼吸运镜基准，只确保画布可见并补渲当前帧
      this.titleDrift = null;
      b.stage.canvas.style.visibility = 'visible';
      b.stage.canvas.style.opacity = '1';
      b.stage.renderNow();
      return;
    }
    this.titleDrift = null;
    (window as unknown as Record<string, unknown>).__worldActive = id;
    if (id === null) {
      this.activeScene = null;
      b.stage.setScene(null);
      b.stage.canvas.style.visibility = 'hidden';
      return;
    }
    if (this.dissolveRestorePending) this.resetClassroomAfterDissolve();
    if (id === 'class') {
      if (!this.classroom) throw new Error('[steps3d] 教室未创建，先 await world.ensureClassroom()');
      b.stage.renderer.toneMappingExposure = this.classroom.lighting.exposureHint;
      b.stage.setScene(this.classScene, this.classCamera);
    } else if (id === 'laptop') {
      if (!this.laptop) throw new Error('[steps3d] 笔记本内部未创建，先 world.ensureLaptop()');
      b.stage.renderer.toneMappingExposure = 1.0;
      b.stage.setScene(this.laptop.scene, this.laptopCamera);
    } else {
      if (!this.space) throw new Error('[steps3d] 太空未创建，先 await world.ensureSpace()');
      b.stage.renderer.toneMappingExposure = 1.0;
      b.stage.setScene(this.spaceScene, this.spaceCamera);
    }
    this.activeScene = id;
    // 场景已就位后再按场景归一化 pixelRatio（变化时内部会同步补渲一帧）
    this.restorePixelRatio(id);
    b.stage.canvas.style.visibility = 'visible';
    b.stage.canvas.style.opacity = '1';
    b.stage.renderNow();
  }

  /* ---------------------------------------------------------------- 资源创建 */

  async ensureClassroom(): Promise<Classroom> {
    if (this.classroom) return this.classroom;
    if (this.classroomPromise) return this.classroomPromise;
    this.classroomPromise = (async () => {
      await this.waitForBindings();
      if (!figuresWarmed) warmFiguresEarly();
      const classroom = createClassroom({ shadows: true, timeOfDay: 0.25 });
      this.classScene.add(classroom.object3D);
      this.classScene.fog = classroom.fog;
      classroom.populate(createClassroomFigureFactory(), { occupancy: 0.82, seed: 7 });
      for (const entry of classroom.students) {
        if (entry.seat.isHero) {
          (entry.figure as { setLod?: (lod: 'hero' | 'crowd') => void }).setLod?.('hero');
        }
      }
      (classroom.teacher as { setLod?: (lod: 'hero' | 'crowd') => void } | null)?.setLod?.('hero');
      classroom.enableEnvironment(this.requireBindings().stage.renderer, 0.26);
      this.classroom = classroom;
      await this.compile(this.classScene, this.classCamera);
      console.info('[steps3d] classroom ready');
      return classroom;
    })();
    return this.classroomPromise;
  }

  ensureLaptop(): LaptopInternals {
    if (this.laptop) return this.laptop;
    const laptop = createLaptopInternals();
    this.laptop = laptop;
    this.laptopCamera.fov = 45;
    this.laptopCamera.updateProjectionMatrix();
    void this.compile(laptop.scene, this.laptopCamera);
    console.info('[steps3d] laptop ready');
    return laptop;
  }

  /** 异步版本：深链直达 3d 步骤时先等 world 绑定（需要 renderer 做预编译）。 */
  async ensureLaptopReady(): Promise<LaptopInternals> {
    await this.waitForBindings();
    return this.ensureLaptop();
  }

  async ensureSpace(): Promise<Space> {
    if (this.space) return this.space;
    if (this.spacePromise) return this.spacePromise;
    this.spacePromise = (async () => {
      await this.waitForBindings();
      const b = this.requireBindings();
      const space = createSpace({
        camera: this.spaceCamera,
        container: b.overlay,
        landDots: 60_000,
        stars: 3_400,
        // 地球略偏左、垂直居中偏上：右侧留出通透的无框数据区
        wideNdc: { x: -0.42, y: -0.06 },
      });
      this.spaceScene.add(space.object3D);
      await space.ready;
      this.space = space;
      await this.compile(this.spaceScene, this.spaceCamera);
      console.info('[steps3d] space ready');
      return space;
    })();
    return this.spacePromise;
  }

  async ensureParticles(): Promise<ParticleMorph> {
    if (this.morph) return this.morph;
    if (this.particlesPromise) return this.particlesPromise;
    this.particlesPromise = (async () => {
      const classroom = await this.ensureClassroom();
      await prepareTitleFont(undefined, 900, '核心功能');
      const samples = sampleClassroomSource(classroom, PARTICLE_COUNT);
      const morph = createParticleMorph({
        count: PARTICLE_COUNT,
        source: samples,
        text: '核心功能',
        camera: this.classCamera,
        // 冰蓝发光配色、稀疏精致颗粒点径全部走 world-fx 新默认（不覆盖 size/minSize/maxSize）。
        textFraction: 0.9,
      });
      morph.setProgress(0);
      morph.setOpacity(0);
      (morph.object3D as THREE.Mesh).visible = false;
      this.classScene.add(morph.object3D);
      this.morph = morph;
      await this.compile(this.classScene, this.classCamera);
      console.info('[steps3d] particle morph ready', morph.particleCount);
      return morph;
    })();
    return this.particlesPromise;
  }

  /** 供演示期间空闲时刻调用：teacher-ppt 期间提前把粒子系统建好 */
  prepareParticlesInBackground(): void {
    void this.ensureParticles().catch((err) => {
      console.warn('[steps3d] 粒子预建失败（步骤内会重试）', err);
    });
  }

  /* ---------------------------------------------------------------- 贴图 */

  /** public/assets/snapshots/<name>.png → sRGB 贴图（含 mipmap/各向异性；缺失时回落占位图） */
  snapshotTexture(name: SnapshotName): Promise<THREE.Texture> {
    const cached = this.textureCache.get(name);
    if (cached) return cached;
    const url = `${import.meta.env.BASE_URL}assets/snapshots/${name}.png`;
    const promise = new Promise<THREE.Texture>((resolve) => {
      new THREE.TextureLoader().load(
        url,
        (tex) => {
          this.setupScreenTexture(tex);
          resolve(tex);
        },
        undefined,
        () => {
          console.warn(`[steps3d] 快照缺失：${url}（使用占位贴图）`);
          resolve(makePlaceholderSnapshot(name));
        },
      );
    });
    this.textureCache.set(name, promise);
    return promise;
  }

  private setupScreenTexture(tex: THREE.Texture): void {
    tex.colorSpace = THREE.SRGBColorSpace;
    const renderer = this.bindings?.stage.renderer;
    tex.anisotropy = Math.min(4, renderer ? renderer.capabilities.getMaxAnisotropy() : 1);
    tex.minFilter = THREE.LinearMipmapLinearFilter;
    tex.magFilter = THREE.LinearFilter;
    tex.generateMipmaps = true;
    tex.needsUpdate = true;
  }

  /* ---------------------------------------------------------------- 粒子化交接 */

  /**
   * 教室/人物/电脑整体「线框转化」进度：0 = 纯净 Early-Z 实体；0→0.25 显现半透明淡蓝线框，
   * 0.25→0.85 随粒子原地挣脱优雅渐隐，>=0.85 完全淡隐。兼容旧的 setDissolve。
   */
  setClassroomWireframe(progress: number): void {
    const classroom = this.classroom;
    if (!classroom) return;
    const p = Number.isFinite(progress) ? Math.min(1, Math.max(0, progress)) : 0;
    applyClassroomWireframe(classroom, p);
    this.dissolveActive = true;
    this.dissolveRestorePending = true;
  }

  /** 兼容旧名：委托线框转化。 */
  setClassroomDissolve(progress: number): void {
    this.setClassroomWireframe(progress);
  }

  /** 直接给教室幕布/屏幕贴图做 sRGB + mipmap/各向异性配置（复用在动态 CanvasTexture 上）。 */
  createCanvasTexture(canvas: HTMLCanvasElement, existing?: THREE.CanvasTexture): THREE.CanvasTexture {
    const texture = existing ?? new THREE.CanvasTexture(canvas);
    this.setupScreenTexture(texture);
    return texture;
  }

  /**
   * 夜段补充环境光强度（0..1）。教室模块夜间把 hemi/key/fill 压得很低，
   * 人物会变成黑剪影；timelapse 的夜段用这盏灯把人物轮廓抬回可辨识的灰白。
   */
  setNightFill(v: number): void {
    if (!this.nightFill) {
      const light = new THREE.HemisphereLight(0xcdd9e8, 0x5b6470, 0);
      light.name = 'steps3d_nightFill';
      this.classScene.add(light);
      this.nightFill = light;
    }
    this.nightFill.intensity = Math.max(0, Math.min(1.2, v));
  }

  /**
   * 仅在目标 pixelRatio 真正变化时才调用 renderer.setPixelRatio。
   * Three.js 的 setPixelRatio 会无条件重设 canvas.width/height 清空 WebGL 缓冲
   * （不会自动重绘）；因此调用后必须在同一同步 tick 立刻 renderNow()，
   * 否则浏览器会合成出一帧纯黑。
   */
  private applyPixelRatio(next: number): void {
    const b = this.bindings;
    if (!b) return;
    const renderer = b.stage.renderer;
    if (Math.abs(next - renderer.getPixelRatio()) <= 1e-3) return;
    renderer.setPixelRatio(next);
    b.stage.renderNow();
  }

  /** 按场景恢复默认 pixelRatio（laptop = min(dpr,0.8)；class/space = min(dpr, cap)）。 */
  restorePixelRatio(scene: WorldSceneId = this.activeScene ?? 'class'): void {
    const b = this.bindings;
    if (!b) return;
    const dpr = window.devicePixelRatio || 1;
    const next = scene === 'laptop' ? Math.min(dpr, 0.8) : Math.min(dpr, b.stage.pixelRatioCap);
    this.applyPixelRatio(next);
  }

  /**
   * 临时限制 pixelRatio（0..cap）。用于 fill-rate 瓶颈机位的降级：
   * teacher-ppt 0.9 / timelapse 0.9。退出后 restorePixelRatio()。
   */
  setPixelRatioLimit(cap: number): void {
    const b = this.bindings;
    if (!b) return;
    const dpr = window.devicePixelRatio || 1;
    this.applyPixelRatio(Math.min(dpr, cap));
  }

  /**
   * 粒子标题成形后的极缓呼吸运镜：以当前机位为基准做 1–2° 级别的 yaw/pitch 正弦
   * 与 1–2cm 位移（相对基准位姿计算，不累积），让深空星尘、透视网格、双环与
   * 0.42m 立体字产生纵深视差。settle 幂等：基准位姿由 settle 时的机位决定。
   */
  enableTitleDrift(enabled: boolean): void {
    if (!enabled) {
      this.titleDrift = null;
      return;
    }
    const cam = this.classCamera;
    cam.updateMatrixWorld(true);
    this.titleDrift = { position: cam.position.clone(), quaternion: cam.quaternion.clone() };
  }

  private applyTitleDrift(time: number): void {
    const drift = this.titleDrift;
    if (!drift) return;
    const cam = this.classCamera;
    cam.position.copy(drift.position);
    cam.position.x += Math.sin(time * 0.16) * 0.02;
    cam.position.y += Math.sin(time * 0.23 + 0.7) * 0.012;
    cam.quaternion.copy(drift.quaternion).multiply(_titleDriftQuat.setFromEuler(_titleDriftEuler.set(
      Math.sin(time * 0.17 + 1.3) * 0.009,
      Math.sin(time * 0.21) * 0.014 + Math.sin(time * 0.083) * 0.008,
      0,
    )));
    cam.updateMatrixWorld(true);
  }

  /** 恢复教室实体与可见性（粒子化交接的反向操作，幂等）。 */
  resetClassroomAfterDissolve(): void {
    const classroom = this.classroom;
    if (classroom) {
      applyClassroomWireframe(classroom, 0);
      classroom.object3D.visible = true;
      this.classScene.fog = classroom.fog;
    }
    if (this.morph) {
      (this.morph.object3D as THREE.Mesh).visible = false;
      this.morph.setProgress(0);
      this.morph.setOpacity(0);
    }
    this.dissolveActive = false;
    this.dissolveRestorePending = false;
  }

  /** 不渲染时（UI 步骤）恢复解体状态，避免在镜头中间触发重新编译 */
  resetClassroomAfterDissolveDeferred(): void {
    if (!this.dissolveActive && !this.dissolveRestorePending) return;
    if (this.activeScene === 'class') {
      this.resetClassroomAfterDissolve();
      return;
    }
    const run = (): void => {
      if (this.activeScene === 'class') return; // 场景又开了，交给 activate 前的同步恢复
      this.resetClassroomAfterDissolve();
    };
    if (typeof window.requestIdleCallback === 'function') {
      window.requestIdleCallback(run, { timeout: 2500 });
    } else {
      window.setTimeout(run, 400);
    }
  }

  /* ---------------------------------------------------------------- 截图 */

  /** 同步渲染一帧并读回 PNG dataURL（thanks 步骤"退出全屏"用）。 */
  captureFrameDataUrl(): string | null {
    const b = this.bindings;
    if (!b || !this.activeScene) return null;
    try {
      b.stage.renderNow();
      return b.stage.canvas.toDataURL('image/png');
    } catch (err) {
      console.warn('[steps3d] 帧读回失败', err);
      return null;
    }
  }

  /* ---------------------------------------------------------------- 预热队列 */

  /**
   * 启动空闲预热队列（封面/需求步骤期间逐项执行）：
   * 教室 → 笔记本 → 太空 → 快照贴图 → 额外任务（老师幻灯片 / 复习文稿）。
   * 场景激活（3D 步骤）时暂停，避免在镜头动画中间造成卡顿。
   */
  startPrewarmQueue(): void {
    if (this.prewarmStarted) return;
    this.prewarmStarted = true;
    const jobs: Array<() => Promise<unknown> | void> = [
      () => this.ensureClassroom(),
      () => {
        this.ensureLaptop();
      },
      () => this.ensureSpace(),
      () => Promise.all(SNAPSHOT_NAMES.map((name) => this.snapshotTexture(name))),
      () => this.extraPrewarmJob?.(),
    ];
    const runNext = (): void => {
      if (this.prewarmCursor >= jobs.length) return;
      if (this.activeScene !== null) {
        // 正在放 3D 步骤：等它结束再继续（deferred 恢复同理）
        window.clearTimeout(this.prewarmTimer);
        this.prewarmTimer = window.setTimeout(runNext, 1500);
        return;
      }
      const job = jobs[this.prewarmCursor++];
      const invoke = (): void => {
        try {
          const result = job?.();
          if (result && typeof (result as Promise<unknown>).then === 'function') {
            void (result as Promise<unknown>).then(scheduleNext, scheduleNext);
          } else {
            scheduleNext();
          }
        } catch (err) {
          console.warn('[steps3d] 预热任务失败', err);
          scheduleNext();
        }
      };
      const scheduleNext = (): void => {
        if (this.prewarmCursor >= jobs.length) return;
        window.clearTimeout(this.prewarmTimer);
        this.prewarmTimer = window.setTimeout(() => {
          if (typeof window.requestIdleCallback === 'function') {
            window.requestIdleCallback(runNext, { timeout: 3500 });
          } else {
            runNext();
          }
        }, 350);
      };
      invoke();
    };
    window.clearTimeout(this.prewarmTimer);
    this.prewarmTimer = window.setTimeout(runNext, 250);
  }

  private async compile(scene: THREE.Scene, camera: THREE.Camera): Promise<void> {
    const renderer = this.bindings?.stage.renderer;
    if (!renderer) return;
    try {
      await Promise.race([
        renderer.compileAsync(scene, camera),
        new Promise((resolve) => window.setTimeout(resolve, 6000)),
      ]);
    } catch (err) {
      console.warn('[steps3d] 着色器预编译失败', err);
    }
  }
}

export const world = new WorldManager();

/**
 * 等 main.ts 装配出 window.skipperDemo 后绑定 world 并启动空闲预热。
 * 在 steps/index.ts 模块顶层调用一次。
 */
export function bootWorld(): void {
  const attempt = (): void => {
    const demo = window.skipperDemo;
    if (!demo) {
      window.requestAnimationFrame(attempt);
      return;
    }
    const overlay = document.getElementById('overlay');
    const ui = document.getElementById('ui');
    world.bind({
      stage: demo.stage,
      audio: demo.audio,
      ui: (ui as HTMLElement | null) ?? document.body,
      overlay: (overlay as HTMLElement | null) ?? document.body,
    });
    world.startPrewarmQueue();
  };
  window.requestAnimationFrame(attempt);
}
