import './style.css';
import 'katex/dist/katex.min.css';

import { AudioMeter } from './core/audio';
import { Cursor } from './core/cursor';
import { DebugPanel } from './core/debug';
import { Director } from './core/director';
import { setupScaling } from './core/scaling';
import { Stage } from './core/stage';
import { steps } from './steps';

function must<T extends HTMLElement>(id: string): T {
  const el = document.getElementById(id);
  if (!el) throw new Error(`[main] 缺少 #${id} 容器（检查 index.html）`);
  return el as T;
}

const stageEl = must<HTMLDivElement>('stage');
const canvas = must<HTMLCanvasElement>('gl');
const ui = must<HTMLDivElement>('ui');
const overlay = must<HTMLDivElement>('overlay');
const cursorLayer = must<HTMLDivElement>('cursor');

const scaling = setupScaling(stageEl);

let stage: Stage;
try {
  stage = new Stage({ canvas });
} catch (err) {
  showFatal(err);
  throw err;
}

const cursor = new Cursor(cursorLayer, { scaling });
const audio = new AudioMeter();
const debugPanel = new DebugPanel();

let osCursorHidden = false;
function toggleOsCursor(): void {
  osCursorHidden = !osCursorHidden;
  stageEl.classList.toggle('no-os-cursor', osCursorHidden);
}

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
  onDebugToggle: () => {
    debugPanel.toggle();
  },
  onCursorToggle: toggleOsCursor,
});

function debugText(): string {
  const step = director.currentStep;
  const info = stage.renderInfo;
  const lines = [
    `fps ${stage.fps.toFixed(0).padStart(3)}   dpr ${window.devicePixelRatio.toFixed(2)} (cap ${stage.pixelRatioCap})`,
    `step ${director.currentIndex + 1}/${director.stepsList.length}  ${
      step ? `${step.id} · ${step.title}` : '-'
    }`,
    `audio ${audio.currentMode}  level ${audio.level.toFixed(2)}`,
    `triangles ${info.triangles.toLocaleString()}  calls ${info.calls.toLocaleString()}`,
    `scale ${scaling.scale.toFixed(3)}  postfx ${stage.postFxEnabled ? 'on' : 'off'}`,
  ];
  return lines.join('\n');
}

stage.onFrame(({ dt, time }) => {
  audio.update(dt, time);
  if (debugPanel.visible) debugPanel.set(debugText());
});

director.attach();
director.start();

// 启动画面淡出
const boot = document.getElementById('boot');
if (boot) {
  boot.classList.add('gone');
  window.setTimeout(() => boot.remove(), 600);
}

function showFatal(err: unknown): void {
  const div = document.createElement('div');
  div.className = 'fatal-error';
  div.textContent = `初始化失败：${
    err instanceof Error ? err.message : String(err)
  }（WebGL 可能不可用，请检查浏览器/显卡设置）`;
  document.body.appendChild(div);
}

declare global {
  interface Window {
    /** 调试/外部编排入口（Console 里可直接使用） */
    skipperDemo?: {
      stage: Stage;
      director: Director;
      cursor: Cursor;
      audio: AudioMeter;
      scaling: ReturnType<typeof setupScaling>;
      debug: DebugPanel;
    };
  }
}

window.skipperDemo = { stage, director, cursor, audio, scaling, debug: debugPanel };
