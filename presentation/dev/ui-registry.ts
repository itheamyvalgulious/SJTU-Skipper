/* 预览注册表：与 dev/ui.ts 分离，避免各 worker 预览模块与入口循环依赖。 */
export interface PreviewContext {
  /** 预览名（URL ?view=） */
  name: string;
  /** 状态名（URL ?state=），可能为空 */
  state: string;
  /** 是否请求播放（URL ?play=1） */
  play: boolean;
  /** 1920×1080 的舞台容器 */
  host: HTMLElement;
  params: URLSearchParams;
}

export type UiTimeline = ReturnType<typeof import('gsap').gsap.timeline>;

export type PreviewStep = () => void | UiTimeline | Promise<void>;

export interface PreviewInstance {
  /** 视图根节点；省略时使用 host */
  el?: HTMLElement;
  /** 命名状态：同步设置起始/完成态（可返回 timeline，预览器会播放它） */
  states?: Record<string, PreviewStep>;
  /** 整段动画工厂（?play=1 时调用；未提供时回退到 states.start） */
  play?: PreviewStep;
  /** 视口尺寸变化时回调（一般无需实现） */
  resize?: (width: number, height: number) => void;
}

export type PreviewFactory = (ctx: PreviewContext) => PreviewInstance | Promise<PreviewInstance>;

const registry = new Map<string, PreviewFactory>();

/** 注册一个预览视图（在 dev/ui-previews/*.ts 顶层调用）。 */
export function registerPreview(name: string, factory: PreviewFactory): void {
  registry.set(name, factory);
}

export function getPreview(name: string): PreviewFactory | undefined {
  return registry.get(name);
}

export function listPreviews(): string[] {
  return [...registry.keys()].sort();
}
