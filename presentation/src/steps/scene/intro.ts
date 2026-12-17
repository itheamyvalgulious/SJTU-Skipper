/**
 * src/steps/scene/intro.ts — 进入 3D 世界的前两步：
 *
 *   teacher-ppt   ui-cycle 学生电脑屏幕 1:1 贴屏起手 → 1.05s power2.inOut 慢加速再慢减速：
 *                 拉出扫过明亮阶梯教室 → 精准推满 3D 老师高清幕布（1:1 贴屏，不切 DOM，
 *                 从物理上杜绝 teacher-ppt → particles 的任何内容/暗角突变）
 *   particles     同一 3D 幕布原地丝滑拉回教室中景（0.55s）→ 教室/人物/电脑原地变半透明淡蓝线框
 *                 + 28k 粒子原地析出并直接沿简洁弧线拼成 3D 冰蓝发光「核心功能」（~1.9s）
 *                 → 成形后粒子持续缓慢有机漂浮呼吸（相机稳停零抽搐）
 */
import * as THREE from 'three';
import type { Step, StepCtx } from '../../core/director';
import type { Classroom, FlyPath } from '../../world/classroom';
import { drawTeacherSlideToCanvas } from '../../ui/pages';
import { world } from '../shared/world';
import { concealApp, revealApp, settleLayerMode } from './_app';
import {
  applyFlyPose,
  applyPose,
  callAt,
  finishSceneExit,
  hideOwnedDom3d,
  isSceneStep,
  lerpPose,
  lookPose,
  poseFromCameraPose,
  setVignette,
  trackStep,
  type Pose,
} from './helpers';

/* ---------------------------------------------------------------- 共享常量 */

let cachedPath: FlyPath | null = null;
function flyPathFor(classroom: Classroom): FlyPath {
  if (!cachedPath) cachedPath = classroom.createFlyPath();
  return cachedPath;
}

/**
 * 老师幻灯片的高清 Canvas 贴图缓存（2560×1440 超采样，1:1 贴屏文字锐利如 DOM）。
 * 全程直接渲染在 3D 幕布上，teacher-ppt 与 particles 共用同一张幕布贴图与机位，
 * 物理上 100% 杜绝 DOM ↔ 3D 交接导致的排版、字号、暗角突变。
 */
const TEACHER_FULL_PROGRESS = 1;
interface TeacherCanvas {
  canvas: HTMLCanvasElement;
  texture: THREE.CanvasTexture;
  progress: number;
}
const teacherCanvasCache = new Map<string, TeacherCanvas>();

function teacherKey(progress: number): string {
  return progress.toFixed(3);
}

function ensureTeacherCanvas(progress = TEACHER_FULL_PROGRESS): TeacherCanvas {
  const key = teacherKey(progress);
  const cached = teacherCanvasCache.get(key);
  if (cached) return cached;
  const canvas = document.createElement('canvas');
  canvas.width = 2560;
  canvas.height = 1440;
  drawTeacherSlideToCanvas(canvas, progress);
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.minFilter = THREE.LinearMipmapLinearFilter;
  texture.magFilter = THREE.LinearFilter;
  texture.anisotropy = 4;
  texture.generateMipmaps = true;
  texture.needsUpdate = true;
  const tc: TeacherCanvas = { canvas, texture, progress };
  teacherCanvasCache.set(key, tc);
  return tc;
}

/** 预热：把老师幻灯片完整三条态提前画好缓存（bootWorld 空闲队列调用）。 */
export function prewarmTeacherCanvas(): void {
  ensureTeacherCanvas(TEACHER_FULL_PROGRESS);
}

/** 把幕布贴图设为老师幻灯片（完整三条态）。 */
function applyTeacherScreen(
  classroom: Classroom,
  progress: number = TEACHER_FULL_PROGRESS,
): void {
  const tc = ensureTeacherCanvas(progress);
  const projector = classroom.materials.projector;
  if (projector.map !== tc.texture) classroom.setFrontScreen(tc.texture);
}

/** particles 标题成形时的机位：拉回位姿 + 轻微推进偏移。 */
function particleTitlePose(): Pose {
  const pose = pullbackPose();
  pose.position.x += 0.12;
  pose.position.y += 0.22;
  pose.position.z += 0.3;
  return pose;
}

/** particles 的教室中景机位（幕布上半屏 + 学生席下半屏） */
function pullbackPose(): Pose {
  return lookPose(
    new THREE.Vector3(0.3, 3.05, 1.45),
    new THREE.Vector3(0, 2.7, -6.85),
    46,
  );
}

function cam(_ctx: StepCtx): THREE.PerspectiveCamera {
  return world.classCamera;
}

/* ---------------------------------------------------------------- teacher-ppt */

function makeTeacherPptStep(): Step {
  return {
    id: 'teacher-ppt',
    title: '直达老师 PPT',
    async enter(ctx: StepCtx) {
      trackStep(ctx, 'teacher-ppt');
      hideOwnedDom3d(ctx);
      ctx.cursor.hide();
      const [classroom, snapshot] = await Promise.all([
        world.ensureClassroom(),
        world.snapshotTexture('ui-cycle'),
      ]);

      // 起手：hero 屏幕贴 ui-cycle 快照（与 DOM 1:1），前方幕布贴 2560×1440 高清完整三条态
      classroom.setHeroScreen(snapshot);
      applyTeacherScreen(classroom, TEACHER_FULL_PROGRESS);
      world.resetClassroomAfterDissolve();
      classroom.object3D.visible = true;
      world.classScene.fog = classroom.fog;

      const path = flyPathFor(classroom);
      const frontPose = poseFromCameraPose(
        classroom.cameras.getFrontScreenCameraPose(40, 16 / 9),
      );
      const camera = cam(ctx);
      applyFlyPose(camera, path, 0, 0, 0);
      setVignette(false);
      world.activate('class');
      ctx.stage.renderNow();
      settleLayerMode(ctx, 'both');

      // DOM 层平滑淡出：0.16s 内露出贴屏 1:1 的 3D 笔记本画面（零黑帧）
      ctx.tl.fromTo(
        ctx.ui,
        { opacity: 1 },
        { opacity: 0, duration: 0.16, ease: 'power2.out' },
        0,
      );
      callAt(ctx.tl, 0.16, () => {
        concealApp(ctx);
        settleLayerMode(ctx, 'gl');
        setVignette(true);
        world.setPixelRatioLimit(0.9);
      });

      // 单段一镜到底运镜（1.05s，较初版放慢一倍多）：
      // power2.inOut 缓慢加速拉出教室 → 中段掠过明亮阶梯教室 → 缓慢减速精准推满 3D 老师幕布
      const flyStart = 0.04;
      const flyDur = 1.05;
      const flyEnd = flyStart + flyDur;
      const proxy = { u: 0 };
      ctx.tl.to(
        proxy,
        {
          u: 1,
          duration: flyDur,
          ease: 'power2.inOut',
          onUpdate: () => {
            applyFlyPose(camera, path, proxy.u, proxy.u, 0.2);
          },
        },
        flyStart,
      );

      // 幕布推满前关暗角并恢复全分辨率，直接定格在高清 3D 幕布（零 DOM 切换、零突变）
      callAt(ctx.tl, flyEnd - 0.16, () => setVignette(false));
      callAt(ctx.tl, flyEnd, () => {
        applyPose(camera, frontPose);
        applyTeacherScreen(classroom, TEACHER_FULL_PROGRESS);
        world.restorePixelRatio('class');
        setVignette(false);
        // 静默预建 28k 粒子系统（不可见，不打断当前画面）
        world.prepareParticlesInBackground();
      });
      await ctx.tl.play();
    },
    settle(ctx: StepCtx) {
      hideOwnedDom3d(ctx);
      const classroom = world.classroom;
      if (!classroom) return;
      applyPose(
        cam(ctx),
        poseFromCameraPose(classroom.cameras.getFrontScreenCameraPose(40, 16 / 9)),
      );
      applyTeacherScreen(classroom, TEACHER_FULL_PROGRESS);
      classroom.object3D.visible = true;
      world.classScene.fog = classroom.fog;
      world.activate('class');
      world.restorePixelRatio('class');
      setVignette(false);
      concealApp(ctx);
      settleLayerMode(ctx, 'gl');
      world.prepareParticlesInBackground();
    },
    exit(ctx: StepCtx, next: Step) {
      if (next.id === 'particles' && world.classroom) {
        // 保持同一 3D 场景、同一机位、同一幕布贴图原封不动交接给 particles（零闪变）
        world.setNightFill(0);
        return;
      }
      world.restorePixelRatio('class');
      finishSceneExit(ctx, next);
    },
  };
}

/* ---------------------------------------------------------------- particles */

function makeParticlesStep(): Step {
  return {
    id: 'particles',
    title: '线框世界 → 粒子拼成核心功能',
    async enter(ctx: StepCtx) {
      trackStep(ctx, 'particles');
      ctx.cursor.hide();
      hideOwnedDom3d(ctx);
      const classroom = await world.ensureClassroom();
      applyTeacherScreen(classroom, TEACHER_FULL_PROGRESS);
      const morph = await world.ensureParticles();
      const camera = cam(ctx);

      const frontPose = poseFromCameraPose(
        classroom.cameras.getFrontScreenCameraPose(40, 16 / 9),
      );
      const pullPose = pullbackPose();
      const titlePose = particleTitlePose();

      // 回到纯净教室实体（线框 0 / 雾恢复 / 粒子 0），无缝衔接上一步的 3D 幕布画面
      world.resetClassroomAfterDissolve();
      classroom.object3D.visible = true;
      world.classScene.fog = classroom.fog;
      (morph.object3D as THREE.Mesh).visible = true;
      morph.setProgress(0);
      morph.setOpacity(1);

      applyPose(camera, frontPose);
      if (world.active !== 'class') world.activate('class');
      world.restorePixelRatio('class');
      setVignette(false);
      concealApp(ctx);
      settleLayerMode(ctx, 'gl');

      // 1) 从 3D 老师幕布干脆平滑拉回教室中景（0.55s，零停顿零闪切）
      const pullDur = 0.55;
      const pull = { k: 0 };
      ctx.tl.to(
        pull,
        {
          k: 1,
          duration: pullDur,
          ease: 'power2.inOut',
          onUpdate: () => {
            const pose = lerpPose(frontPose, pullPose, pull.k);
            pose.position.y += Math.sin(Math.PI * pull.k) * 0.05;
            applyPose(camera, pose);
          },
        },
        0,
      );
      // 拉开瞬间才开启柔和暗角，避免幕布贴屏时出现边框突变
      callAt(ctx.tl, 0.12, () => setVignette(true));
      callAt(ctx.tl, pullDur, () => applyPose(camera, pullPose));

      // 2) 紧凑简洁的线框析出 + 直接汇聚拼字（总 1.95s，告别冗长混乱旋涡）：
      //    - 前 0.48s（wire 0→0.32, p 0→0.24）：教室原地变淡蓝线框、粒子在表面析出；
      //    - 后 1.47s（wire 0.32→1, p 0.24→1）：线框随粒子离体优雅淡隐，粒子直接沿光滑弧线拼成「核心功能」
      const morphStart = pullDur - 0.04;
      const phaseADur = 0.48;
      const phaseBDur = 1.47;

      const wireA = { v: 0 };
      ctx.tl.to(
        wireA,
        {
          v: 0.32,
          duration: phaseADur,
          ease: 'power1.out',
          onUpdate: () => world.setClassroomWireframe(wireA.v),
        },
        morphStart,
      );

      const wireBStart = morphStart + phaseADur;
      const wireB = { v: 0.32 };
      ctx.tl.to(
        wireB,
        {
          v: 0.92,
          duration: phaseBDur * 0.52,
          ease: 'power2.inOut',
          onUpdate: () => world.setClassroomWireframe(wireB.v),
        },
        wireBStart,
      );

      let classroomHidden = false;
      const hideClassroom = (): void => {
        if (classroomHidden) return;
        classroomHidden = true;
        world.setClassroomWireframe(1);
        classroom.object3D.visible = false;
        world.classScene.fog = null;
      };
      callAt(ctx.tl, wireBStart + phaseBDur * 0.54, hideClassroom);

      const morphState = { p: 0 };
      ctx.tl.to(
        morphState,
        {
          p: 1,
          duration: phaseADur + phaseBDur,
          ease: 'power2.inOut',
          onUpdate: () => {
            morph.setProgress(morphState.p);
            morph.setOpacity(1);
            if (morphState.p > 0.25) {
              const k = (morphState.p - 0.25) / 0.75;
              applyPose(camera, lerpPose(pullPose, titlePose, k));
            }
          },
        },
        morphStart,
      );

      callAt(ctx.tl, morphStart + phaseADur + phaseBDur, () => {
        morph.setProgress(1);
        morph.setOpacity(1);
        applyPose(camera, titlePose);
        hideClassroom();
        // 相机稳停不抽搐；粒子自身在 shader 中持续缓慢随机漂浮呼吸
        world.enableTitleDrift(false);
      });
      await ctx.tl.play();
    },
    settle(ctx: StepCtx) {
      hideOwnedDom3d(ctx);
      const morph = world.morph;
      const classroom = world.classroom;
      if (!morph || !classroom) return;
      world.setClassroomWireframe(1);
      classroom.object3D.visible = false;
      world.classScene.fog = null;
      (morph.object3D as THREE.Mesh).visible = true;
      morph.setProgress(1);
      morph.setOpacity(1);
      const camera = cam(ctx);
      applyPose(camera, particleTitlePose());
      world.enableTitleDrift(false);
      if (world.active !== 'class') {
        world.activate('class');
      }
      world.restorePixelRatio('class');
      setVignette(true);
      concealApp(ctx);
      settleLayerMode(ctx, 'gl');
    },
    exit(ctx: StepCtx, next: Step) {
      // 离开粒子步骤：立刻把教室/人物/电脑恢复为纯净 Early-Z 实体材质
      world.setClassroomWireframe(0);
      world.resetClassroomAfterDissolveDeferred();
      settleLayerMode(ctx, 'gl');
      if (world.morph) {
        (world.morph.object3D as THREE.Mesh).visible = false;
      }
      // 下一个 UI 步骤（seg-notes）用 .su-veil 黑幕接管转场：先把应用壳恢复为
      // 可见（黑幕会盖住），否则黑幕淡出后是黑屏。
      if (!isSceneStep(next.id)) revealApp(ctx, 1);
      finishSceneExit(ctx, next);
    },
  };
}

export const introScene: Step[] = [makeTeacherPptStep(), makeParticlesStep()];
