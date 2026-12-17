/* Markdown / KaTeX 渲染（对应真实项目 components/markdown.ts 的关键能力）：
 * - 行内 / 行间公式（KaTeX，失败不抛错）；
 * - 脚注 [^label] + 定义，文末生成 .footnotes；
 * - 补充块 ::: fill / ::: extra（标题可选）；
 * - 行内补充 {+...+}。
 */
import 'katex/dist/katex.min.css';

import MarkdownIt from 'markdown-it';
import footnote from 'markdown-it-footnote';
import type { Token } from 'markdown-it';

import { renderMath } from '../../core/math';

export interface RenderOptions {
  /** 去掉首个 H1（分段笔记用，标题由视图自己提供） */
  stripFirstHeading?: boolean;
}

type Md = InstanceType<typeof MarkdownIt>;

function slugify(text: string): string {
  return text
    .replace(/<[^>]+>/g, '')
    .replace(/[^\p{L}\p{N}]+/gu, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 48)
    .toLowerCase();
}

function createRenderer(): Md {
  const md = new MarkdownIt({ html: false, linkify: false, breaks: false, typographer: false });
  md.use(footnote);

  let headingIndex = 0;
  md.renderer.rules.heading_open = (tokens, idx) => {
    const token = tokens[idx];
    const inline = tokens[idx + 1];
    const title = inline?.content ?? '';
    const id = slugify(title) || `section-${headingIndex}`;
    headingIndex += 1;
    return `<${token.tag} id="${id}">`;
  };

  /* ---------------- 行间公式 ---------------- */
  md.block.ruler.before(
    'fence',
    'math_block',
    (state, startLine, endLine, silent) => {
      if (startLine >= endLine) return false;
      const pos = state.bMarks[startLine] + state.tShift[startLine];
      const max = state.eMarks[startLine];
      const first = state.src.slice(pos, max).trim();

      let marker: '$$' | '\\[' | '\\]' | null = null;
      if (first.startsWith('$$')) marker = '$$';
      else if (first.startsWith('\\[')) marker = '\\[';
      if (!marker) return false;
      if (silent) return true;

      const close = marker === '$$' ? '$$' : '\\]';
      const open = marker;
      let content = '';
      let found = false;
      let line = startLine;

      if (open === '$$') {
        const searchFrom = state.src.indexOf(open, pos) + open.length;
        const closeAt = state.src.indexOf(close, searchFrom);
        if (closeAt >= 0) {
          content = state.src.slice(searchFrom, closeAt);
          const consumed = state.src.slice(pos, closeAt + close.length);
          const lineCount = consumed.split('\n').length - 1;
          line = startLine + lineCount;
          found = true;
        }
      } else {
        let cursor = pos + open.length;
        for (; line < endLine; line += 1) {
          const lineStart = state.bMarks[line];
          const lineEnd = state.eMarks[line];
          cursor = Math.max(cursor, lineStart);
          const at = state.src.indexOf(close, cursor);
          if (at >= 0 && at <= lineEnd) {
            content = state.src.slice(pos + open.length, at);
            found = true;
            break;
          }
        }
      }

      if (!found) return false;
      const token = state.push('math_block', 'math', 0);
      token.block = true;
      token.content = content.trim();
      token.markup = open;
      token.map = [startLine, line + 1];
      state.line = line + 1;
      return true;
    },
    { alt: ['paragraph', 'reference', 'blockquote', 'list'] },
  );

  md.renderer.rules.math_block = (tokens, idx) =>
    `<div class="md-math-block">${renderMath(tokens[idx].content, { displayMode: true })}</div>`;

  /* ---------------- 行内公式 ---------------- */
  md.inline.ruler.after('escape', 'math_inline', (state, silent) => {
    const src = state.src;
    const start = state.pos;
    let open = '';
    let close = '';
    if (src.startsWith('$', start) && !src.startsWith('$$', start)) {
      open = '$';
      close = '$';
    } else if (src.startsWith('\\(', start)) {
      open = '\\(';
      close = '\\)';
    } else {
      return false;
    }

    let pos = start + open.length;
    let end = -1;
    while (pos < state.posMax) {
      if (src.startsWith(close, pos) && src[pos - 1] !== '\\') {
        end = pos;
        break;
      }
      if (src[pos] === '\n') return false;
      pos += 1;
    }
    if (end < 0 || end === start + open.length) return false;
    if (silent) return true;

    const token = state.push('math_inline', 'math', 0);
    token.content = src.slice(start + open.length, end);
    token.markup = open;
    state.pos = end + close.length;
    return true;
  });

  md.renderer.rules.math_inline = (tokens, idx) =>
    renderMath(tokens[idx].content, { displayMode: false });

  /* ---------------- ::: fill / ::: extra ---------------- */
  md.block.ruler.before(
    'fence',
    'note_supplement',
    (state, startLine, endLine, silent) => {
      if (startLine >= endLine) return false;
      const pos = state.bMarks[startLine] + state.tShift[startLine];
      const max = state.eMarks[startLine];
      const line = state.src.slice(pos, max);
      const opening = /^:::[ \t]*(fill|extra)(?:[ \t]+([^\n]*?))?[ \t]*$/.exec(line);
      if (!opening) return false;
      if (silent) return true;

      let nextLine = startLine + 1;
      let fence = '';
      let content = '';
      let closed = false;
      for (; nextLine < endLine; nextLine += 1) {
        const p = state.bMarks[nextLine] + state.tShift[nextLine];
        const l = state.src.slice(p, state.eMarks[nextLine]);
        const marker = /^\s*(`{3,}|~{3,})/.exec(l)?.[1];
        if (marker) {
          if (!fence) fence = marker;
          else if (marker[0] === fence[0] && marker.length >= fence.length) fence = '';
        }
        if (!fence && /^:::[ \t]*$/.test(l)) {
          closed = true;
          break;
        }
        content += `${l}\n`;
      }
      if (!closed) return false;

      const token = state.push('note_supplement', '', 0);
      token.block = true;
      token.content = content;
      token.info = opening[1];
      token.meta = { kind: opening[1], title: (opening[2] ?? '').trim() };
      token.map = [startLine, nextLine + 1];
      state.line = nextLine + 1;
      return true;
    },
    { alt: ['paragraph', 'reference', 'blockquote', 'list'] },
  );

  md.renderer.rules.note_supplement = (tokens, idx) => {
    const token = tokens[idx];
    const meta = token.meta as { kind?: string; title?: string } | undefined;
    const kind = meta?.kind === 'extra' ? 'extra' : 'fill';
    const base = kind === 'fill' ? '课堂内容补充' : '课外补充';
    const title = meta?.title ? `：${meta.title}` : '';
    const label = `${base}${title}`;
    const inner = md.render(token.content);
    return `<aside class="md-note-marker md-${kind}"><p class="md-note-marker-label">${label}</p>${inner}</aside>`;
  };

  /* ---------------- 行内补充 {+...+} ---------------- */
  md.inline.ruler.before('emphasis', 'note_fill_inline', (state, silent) => {
    const src = state.src;
    const start = state.pos;
    if (!src.startsWith('{+', start)) return false;
    const end = src.indexOf('+}', start + 2);
    if (end < 0) return false;
    const content = src.slice(start + 2, end);
    if (!content.trim()) return false;
    if (silent) return true;

    const token = state.push('note_fill_inline', '', 0);
    token.content = content;
    token.markup = '{++}';
    state.pos = end + 2;
    return true;
  });

  md.renderer.rules.note_fill_inline = (tokens, idx) =>
    `<mark class="md-fill-inline" title="课堂内容补充">${md.renderInline(tokens[idx].content)}</mark>`;

  return md;
}

const renderer = createRenderer();

/** 同步渲染 markdown 为 HTML 字符串。 */
export function renderMarkdown(source: string, options: RenderOptions = {}): string {
  let src = source;
  if (options.stripFirstHeading) src = src.replace(/^\s*#\s+[^\n]*\n+/, '');
  return renderer.render(src).trim();
}

/** 渲染单行 / 行内 markdown（概要卡片等使用）。 */
export function renderInlineMarkdown(source: string): string {
  return renderer.renderInline(source.trim());
}

/** 占位：把一段 markdown 渲染进容器，并清掉 KaTeX 的控制台噪音。 */
export function mountMarkdown(container: HTMLElement, source: string, options: RenderOptions = {}): void {
  container.innerHTML = renderMarkdown(source, options);
}

export type { Token };
