/* ==========================================================================
   UI 预览台：/dev/ui.html?view=<name>&state=<start|end|...>&play=1
   --------------------------------------------------------------------------
   - 1920×1080 逻辑分辨率，按视口等比缩放、居中、留黑边；
   - 各 worker 在 dev/ui-previews/<worker>.ts 顶层调用 registerPreview(name, factory)；
   - 本文件用 import.meta.glob 自动加载全部预览模块（懒加载，避免循环依赖）；
   - 截图脚本可访问 window.__ui.seek(0..1) 把播放中的 timeline 定格在中途。
   ========================================================================== */
import '../src/ui/styles/tokens.css';
import '../src/ui/styles/components.css';
import {
  getPreview,
  listPreviews,
  registerPreview,
  type PreviewContext,
  type PreviewInstance,
  type UiTimeline,
} from './ui-registry';

export { registerPreview };
export type { PreviewContext, PreviewInstance };

interface DebugApi {
  name: string;
  state: string;
  instance: PreviewInstance | null;
  timeline: UiTimeline | null;
  applyState: (name: string) => Promise<void>;
  play: () => Promise<void>;
  seek: (ratio: number) => void;
}

declare global {
  interface Window {
    __ui?: DebugApi;
    __uiReady?: boolean;
  }
}

const stage = document.getElementById('stage') as HTMLElement;
const errorBox = document.getElementById('error') as HTMLElement;
const hudView = document.getElementById('hud-view') as HTMLElement;
const hudState = document.getElementById('hud-state') as HTMLElement;

const params = new URLSearchParams(location.search);
const wantedView = params.get('view') ?? '';
const wantedState = params.get('state') ?? '';
const wantPlay = params.get('play') === '1';

document.body.dataset.bg = params.get('bg') ?? 'dark';
document.body.dataset.hud = params.get('hud') === '1' ? '1' : '0';

// 预览台自动移除 Vite 的全屏错误遮罩：其他 worker 的临时编译错误不应挡住
// 当前 worker 的预览；错误仍完整打印在 console（并会在预览创建失败时显示）。
const removeViteOverlay = (): void => {
  document.querySelectorAll('vite-error-overlay').forEach((el) => el.remove());
};
removeViteOverlay();
new MutationObserver(removeViteOverlay).observe(document.documentElement, {
  childList: true,
  subtree: true,
});

/** 舞台逻辑分辨率 */
const W = 1920;
const H = 1080;

function fitStage(): void {
  const scale = Math.min(window.innerWidth / W, window.innerHeight / H);
  stage.style.transform = `scale(${scale})`;
}
window.addEventListener('resize', fitStage);
fitStage();

function showError(message: string): void {
  errorBox.textContent = message;
  errorBox.classList.add('show');
}

function asTimeline(value: unknown): UiTimeline | null {
  if (
    value &&
    typeof value === 'object' &&
    'play' in (value as Record<string, unknown>) &&
    'progress' in (value as Record<string, unknown>) &&
    typeof (value as { play?: unknown }).play === 'function'
  ) {
    return value as UiTimeline;
  }
  return null;
}

function seekTimeline(tl: UiTimeline, ratio: number): void {
  const r = Math.min(1, Math.max(0, ratio));
  tl.pause();
  tl.progress(r);
}

function isThenable(value: unknown): value is PromiseLike<unknown> {
  return (
    !!value &&
    (typeof value === 'object' || typeof value === 'function') &&
    typeof (value as { then?: unknown }).then === 'function'
  );
}

/**
 * 状态/播放函数可能返回 void / Promise<timeline> / gsap timeline。
 * 注意 gsap timeline 本身是 thenable：必须先识别 timeline，绝不能直接 await，
 * 否则未播放的 timeline 会永远等不到完成。
 */
/** 用对象包一层，避免 TS 的 Awaited 把 gsap timeline 自身当作 thenable 递归解包。 */
async function resolveStepResult(result: unknown): Promise<{ timeline: UiTimeline | null }> {
  const immediate = asTimeline(result);
  if (immediate) return { timeline: immediate };
  if (!isThenable(result)) return { timeline: null };
  const awaited = (await result) as unknown;
  return { timeline: asTimeline(awaited) };
}

async function boot(): Promise<void> {
  // 懒加载所有预览模块（每个模块在顶层调用 registerPreview）。
  // 单个 worker 的预览模块出错不应阻断其他预览。
  const modules = import.meta.glob('./ui-previews/*.ts');
  // &worker=<文件名> 只加载某个 worker 的预览，避免其他 worker 的临时编译错误
  // 通过 Vite 错误遮罩阻断整个预览页。
  const onlyWorker = params.get('worker');
  const entries = Object.entries(modules).filter(([path]) =>
    onlyWorker ? path.endsWith(`/${onlyWorker}.ts`) : true,
  );
  const loaded = await Promise.allSettled(entries.map(([, load]) => load()));
  for (const result of loaded) {
    if (result.status === 'rejected') {
      console.error('[ui] 预览模块加载失败', result.reason);
    }
  }

  const available = listPreviews();
  const name = wantedView || available[0] || '';
  const factory = name ? getPreview(name) : undefined;

  if (!factory) {
    const message = name
      ? `预览 “${name}” 未注册。\n可用：${available.join(', ') || '（无）'}`
      : '没有注册任何预览。请在 dev/ui-previews/ 下添加模块。';
    console.error(message);
    showError(message);
    return;
  }

  hudView.textContent = name;
  hudState.textContent = wantedState || '(default)';

  const ctx: PreviewContext = {
    name,
    state: wantedState,
    play: wantPlay,
    host: stage,
    params,
  };

  let instance: PreviewInstance;
  try {
    instance = await factory(ctx);
  } catch (err) {
    console.error(err);
    showError(`预览 ${name} 创建失败：\n${String(err)}`);
    return;
  }

  stage.innerHTML = '';
  stage.appendChild(instance.el ?? stage);

  let stateTimeline: UiTimeline | null = null;
  const stateFn = wantedState ? instance.states?.[wantedState] : instance.states?.start;
  if (wantedState && !stateFn) {
    console.warn(`[ui] 预览 ${name} 没有状态 “${wantedState}”`);
  }
  if (stateFn) {
    try {
      stateTimeline = asTimeline(await stateFn());
    } catch (err) {
      console.error(err);
      showError(`状态 ${wantedState} 应用失败：\n${String(err)}`);
    }
  }

  let current: UiTimeline | null = stateTimeline;

  const debug: DebugApi = {
    name,
    state: wantedState,
    instance,
    timeline: current,
    applyState: async (stateName: string) => {
      const fn = instance.states?.[stateName];
      if (!fn) {
        console.warn(`[ui] 无状态 ${stateName}`);
        return;
      }
      current = (await resolveStepResult(fn())).timeline;
      debug.timeline = current;
    },
    play: async () => {
      const fn = instance.play ?? instance.states?.start;
      if (!fn) {
        console.warn('[ui] 该预览没有 play()');
        return;
      }
      current = (await resolveStepResult(fn())).timeline;
      debug.timeline = current;
      if (current) {
        current.play(0);
      }
    },
    seek: (ratio: number) => {
      if (current) seekTimeline(current, ratio);
    },
  };
  window.__ui = debug;

  if (wantPlay) {
    try {
      // 优先级：显式 play() → 当前 state 返回的 timeline → states.start
      let tl: UiTimeline | null = null;
      if (instance.play) {
        tl = (await resolveStepResult(instance.play())).timeline;
      } else if (stateTimeline) {
        tl = stateTimeline;
      } else if (instance.states?.start) {
        tl = (await resolveStepResult(instance.states.start())).timeline;
      }
      if (tl) {
        current = tl;
        debug.timeline = tl;
        tl.play(0);
      }
    } catch (err) {
      console.error(err);
      showError(`播放失败：\n${String(err)}`);
    }
  }

  window.__uiReady = true;
  window.dispatchEvent(new CustomEvent('ui-preview-ready', { detail: { name, state: wantedState } }));
}

document.getElementById('hud-replay')?.addEventListener('click', () => {
  location.reload();
});

void boot();
