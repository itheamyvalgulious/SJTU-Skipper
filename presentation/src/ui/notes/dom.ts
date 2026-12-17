/* 笔记视图共用的轻量 DOM / 图标 / 时间工具。 */

export type IconName =
  | 'note'
  | 'layers'
  | 'clock'
  | 'check'
  | 'loader'
  | 'chevron'
  | 'book'
  | 'bell'
  | 'chat'
  | 'spark'
  | 'bolt'
  | 'search'
  | 'quote'
  | 'send'
  | 'close'
  | 'arrow'
  | 'file'
  | 'plus'
  | 'message';

const ICON_PATHS: Record<IconName, string> = {
  note: '<path d="M6 3h9l4 4v14a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1Z"/><path d="M14 3v5h5"/><path d="M8 13h8M8 17h6"/>',
  layers: '<path d="m12 3 9 5-9 5-9-5 9-5Z"/><path d="m3 12 9 5 9-5"/><path d="m3 16 9 5 9-5"/>',
  clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3.2 2"/>',
  check: '<path d="m5 12.5 4.2 4.2L19 7"/>',
  loader: '<path d="M12 3a9 9 0 1 0 9 9" />',
  chevron: '<path d="m6 9 6 6 6-6"/>',
  book: '<path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v16H6.5A2.5 2.5 0 0 0 4 21.5Z"/><path d="M4 5.5v16"/><path d="M8 7h8M8 11h6"/>',
  bell: '<path d="M18 9a6 6 0 1 0-12 0c0 5-2 6.5-2 6.5h16S18 14 18 9Z"/><path d="M10 20h4"/>',
  chat: '<path d="M20 12a8 8 0 0 1-8 8H4l2.2-3.4A8 8 0 1 1 20 12Z"/><path d="M8.5 11h7M8.5 15h4.5"/>',
  spark: '<path d="m12 3 1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8Z"/><path d="m18.5 15 .8 2.2 2.2.8-2.2.8-.8 2.2-.8-2.2-2.2-.8 2.2-.8Z"/>',
  bolt: '<path d="M13 2 4.5 13.5H11l-1 8.5 8.5-11.5H12Z"/>',
  search: '<circle cx="11" cy="11" r="6.5"/><path d="m16 16 4.5 4.5"/>',
  quote: '<path d="M9.5 6C6.5 7.5 5 10 5 13v5h6v-6H8c0-2 .8-3.5 2.5-4.5Z"/><path d="M19 6c-3 1.5-4.5 4-4.5 7v5h6v-6H17c0-2 .8-3.5 2.5-4.5Z"/>',
  send: '<path d="m21 3-7.2 18-3.6-7.2L3 10.2Z"/><path d="M21 3 10.2 13.8"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
  arrow: '<path d="M4 12h15"/><path d="m13.5 6 6 6-6 6"/>',
  file: '<path d="M6 3h8l4 4v14H6Z"/><path d="M14 3v5h4"/><path d="M9 13h6M9 17h4"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  message: '<path d="M4 5h16v11H9l-5 4Z"/><path d="M8 9h8M8 12.5h5"/>',
};

/** 生成一枚线性图标（24×24 视口，currentColor 描边）。 */
export function icon(name: IconName, size = 26): SVGSVGElement {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('width', String(size));
  svg.setAttribute('height', String(size));
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '1.8');
  svg.setAttribute('stroke-linecap', 'round');
  svg.setAttribute('stroke-linejoin', 'round');
  svg.setAttribute('aria-hidden', 'true');
  svg.innerHTML = ICON_PATHS[name];
  return svg;
}

/** 简单元素工厂。html 仅用于本模块内的静态文案。 */
export function h<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  html?: string,
): HTMLElementTagNameMap[K] {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (html !== undefined) el.innerHTML = html;
  return el;
}

/** 秒 → mm:ss（超过 1 小时自动加小时位）。 */
export function clock(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  const hh = Math.floor(s / 3600);
  const mm = Math.floor((s % 3600) / 60);
  const ss = s % 60;
  const pad = (v: number) => String(v).padStart(2, '0');
  return hh > 0 ? `${hh}:${pad(mm)}:${pad(ss)}` : `${pad(mm)}:${pad(ss)}`;
}

/** "600.000s-750.220s" → "10:00–12:30"。 */
export function clockRange(span: string): string {
  const match = /([\d.]+)s\s*[-–]\s*([\d.]+)s/.exec(span);
  if (!match) return span;
  return `${clock(Number(match[1]))}–${clock(Number(match[2]))}`;
}

export function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

/** 去掉 markdown 的第一个一级标题（用于分段笔记）。 */
export function stripFirstHeading(markdown: string): string {
  return markdown.replace(/^\s*#\s+[^\n]*\n+/, '');
}

/** 把字符串切成逐字 span，用于打字 / 流式浮现。 */
export function charSpans(text: string, className: string): HTMLSpanElement[] {
  return Array.from(text, (ch) => {
    const span = h('span', className);
    span.textContent = ch === ' ' ? '\u00a0' : ch;
    return span;
  });
}

/** 触发一次性的 CSS 重排，拿到真实布局。 */
export function reflow(el: HTMLElement): void {
  void el.offsetHeight;
}
