/**
 * src/steps/index.ts — 全剧总装配（编排层）。
 *
 * 顺序（每个 Step = 演讲者点击一次）：
 *   uiStepsA      cover / ui-intro / ui-need / ui-cycle （steps-ui）
 *   introScene    3D 场景：推近教室 → 老师 PPT → 粒子化（steps-3d）
 *   uiStepsB      seg-notes / seg-progress / full-notes / supplement / ask / manim（steps-ui）
 *   outroScene    3D 场景：笔记本 / STT / 时间流逝 / 复习 / 地球 / Thanks（steps-3d）
 *
 * 启动时在这里触发：
 * - warmFiguresEarly()：人物网格生成（一次性 1–2.5s），发生在 #boot 启动屏后面；
 * - bootWorld()：等 main.ts 装配完 window.skipperDemo 后绑定 stage，
 *   并在封面/需求步骤的空闲期分批预热教室 / 笔记本 / 太空 / 快照贴图。
 */
import type { Step } from '../core/director';
import { introScene, prewarmTeacherCanvas } from './scene/intro';
import { outroScene, prewarmReviewDoc } from './scene/outro';
import { prewarmFullNotes } from './shared/app';
import { uiStepsA, uiStepsB } from './ui';
import { bootWorld, warmFiguresEarly, world } from './shared/world';

// 人物网格生成放在 import 期（此时浏览器还盖着 #boot 启动屏，不会卡动画）。
warmFiguresEarly();

export const steps: Step[] = [...uiStepsA, ...introScene, ...uiStepsB, ...outroScene];

export const stepIds: readonly string[] = steps.map((step) => step.id);

// 额外的空闲预热：老师幻灯片 canvas + 完整笔记 / 复习文稿 markdown/KaTeX 预渲染
// （避免首次进入 full-notes 右栏滑入掉帧或 review 空白期）。
world.extraPrewarmJob = () => {
  prewarmTeacherCanvas();
  prewarmFullNotes();
  prewarmReviewDoc();
};

// 等 main.ts 创建出 Stage/Director 后启动空闲预热队列。
bootWorld();
