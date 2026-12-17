import katex from 'katex';

export interface MathRenderOptions {
  displayMode?: boolean;
  /** 解析失败时是否抛错（默认 false，渲染为红色原文） */
  throwOnError?: boolean;
}

/** KaTeX 本地渲染（已随 main.ts 打包，禁止运行时 CDN）。 */
export function renderMath(tex: string, options: MathRenderOptions = {}): string {
  return katex.renderToString(tex, {
    displayMode: options.displayMode ?? false,
    throwOnError: options.throwOnError ?? false,
    output: 'html',
  });
}
