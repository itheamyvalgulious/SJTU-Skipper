/* ui-pages 组共用的小工具：元素创建、图标、文本。 */
import { icon as shellIcon, type IconName as ShellIconName } from '../shell/icons';
import './pages-base.css';

export type PageIconName = ShellIconName | 'film' | 'compass' | 'quote' | 'arrow-up-right';

const LOCAL_PATHS: Record<'film' | 'compass' | 'quote' | 'arrow-up-right', string> = {
  film: '<rect x="3" y="4" width="18" height="16" rx="2.5"/><path d="M7 4v16"/><path d="M17 4v16"/><path d="M3 9h4"/><path d="M3 15h4"/><path d="M17 9h4"/><path d="M17 15h4"/>',
  compass:
    '<circle cx="12" cy="12" r="9"/><path d="m15.5 8.5-2 5.5-5.5 2 2-5.5z"/>',
  quote:
    '<path d="M9.5 6C6.5 7.5 5 10 5 13v5h6v-6H8c0-2 .8-3.5 2.5-4.5Z"/><path d="M19 6c-3 1.5-4.5 4-4.5 7v5h6v-6H17c0-2 .8-3.5 2.5-4.5Z"/>',
  'arrow-up-right': '<path d="M7 17 17 7"/><path d="M9 7h8v8"/>',
};

function localIcon(name: keyof typeof LOCAL_PATHS, size: number): string {
  return `<svg viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${LOCAL_PATHS[name]}</svg>`;
}

/** 图标元素（1em 大小，用 font-size 控制尺寸）。 */
export function iconEl(name: PageIconName, size = 26): HTMLElement {
  const span = document.createElement('span');
  span.className = 'pg-ico';
  if (name in LOCAL_PATHS) {
    span.innerHTML = localIcon(name as keyof typeof LOCAL_PATHS, size);
  } else {
    span.innerHTML = shellIcon(name as ShellIconName);
    span.style.fontSize = `${size}px`;
  }
  return span;
}

/** 创建元素：`h('div', 'cls', '文本')`。 */
export function h<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

/** 追加子节点（返回父节点，便于链式）。 */
export function add<T extends HTMLElement>(parent: T, ...children: (Node | string)[]): T {
  for (const child of children) {
    parent.appendChild(typeof child === 'string' ? document.createTextNode(child) : child);
  }
  return parent;
}

/** 带 class 与 innerHTML 的元素（少量图标/公式直接写 HTML）。 */
export function html(className: string, markup: string, tag: 'div' | 'span' = 'div'): HTMLElement {
  const node = h(tag, className);
  node.innerHTML = markup;
  return node;
}

/** public/assets 下资源的运行时 URL（dev 与 build 都能用）。 */
export function assetUrl(path: string): string {
  return `${import.meta.env.BASE_URL}${path.replace(/^\/+/, '')}`;
}

export function escapeHtml(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

/** 文本折行（SVG / 画布标签用）。 */
export function wrapText(text: string, perLine: number): string[] {
  const lines: string[] = [];
  let current = '';
  for (const ch of text) {
    current += ch;
    if (current.length >= perLine) {
      lines.push(current);
      current = '';
    }
  }
  if (current) lines.push(current);
  return lines;
}
