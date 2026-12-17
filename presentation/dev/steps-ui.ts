/* ==========================================================================
   steps-ui 自测入口（临时）：只跑 uiStepsA + uiStepsB，复用 core 的引擎。
   用法：bun run dev → http://127.0.0.1:5180/dev/steps-ui.html
   ========================================================================== */
import '../src/style.css';
import 'katex/dist/katex.min.css';

import { AudioMeter } from '../src/core/audio';
import { Cursor } from '../src/core/cursor';
import { Director } from '../src/core/director';
import { setupScaling } from '../src/core/scaling';
import { Stage } from '../src/core/stage';
import { uiStepsA, uiStepsB } from '../src/steps/ui';
import type { StepCtx } from '../src/core/director';

function must<T extends HTMLElement>(id: string): T {
  const el = document.getElementById(id);
  if (!el) throw new Error(`[steps-ui] 缺少 #${id}`);
  return el as T;
}

const stageEl = must<HTMLDivElement>('stage');
const canvas = must<HTMLCanvasElement>('gl');
const ui = must<HTMLDivElement>('ui');
const overlay = must<HTMLDivElement>('overlay');
const cursorLayer = must<HTMLDivElement>('cursor');

const scaling = setupScaling(stageEl);
const stage = new Stage({ canvas });
const cursor = new Cursor(cursorLayer, { scaling });
const audio = new AudioMeter();

const steps = [...uiStepsA, ...uiStepsB];

const director = new Director({
  stage,
  ui,
  overlay,
  cursor,
  audio,
  steps,
  onStepChange: (step) => {
    stageEl.dataset.step = step.id;
  },
});

director.attach();
director.start();

const boot = document.getElementById('boot');
if (boot) {
  boot.classList.add('gone');
  window.setTimeout(() => boot.remove(), 600);
}

declare global {
  interface Window {
    /** 自测/验证脚本入口 */
    __stepsUi?: {
      director: Director;
      cursor: Cursor;
      stage: Stage;
      steps: typeof steps;
    };
  }
}

window.__stepsUi = { director, cursor, stage, steps };

// 便于在 console 里检查 StepCtx 类型（仅类型使用）
export type { StepCtx };
