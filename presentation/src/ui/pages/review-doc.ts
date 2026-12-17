/* ==========================================================================
   学期总复习文稿（阅读器，填满应用壳内容区 ≈1772×624）
   --------------------------------------------------------------------------
   左栏 = 阅读器（徽章/面包屑 + 标题 + 进度条 + 滚动正文，正文 30px）
   右栏 = 目录卡（按 h3 / 定理块自动生成，随滚动高亮）+ 文档信息卡
   内容：assets/content/review-section.md（学期复习总纲 3.6–3.7 节节选，
   来源 data/agent/users/1/courses/98447/phases/semester/note_semester_review.md）。
   Markdown/KaTeX 复用 ui-notes 的渲染器；本页只做“定理/证明/例题”分块与阅读器排版。
   API：
     reveal(0) / settleReveal()              显示文稿（滚动到顶）
     slowScroll(duration = 6) / settleScroll()  兼容旧调用（中段可读位）
     startAmbientScroll(pxPerSec = 38) / stopAmbientScroll()  持续匀速滚到底
   ========================================================================== */
import { gsap } from 'gsap';
import 'katex/dist/katex.min.css';
import { renderMarkdown } from '../notes/markdown';
import { EASE, hide, pageTimeline, show } from './anim';
import { REVIEW_DOC } from './content';
import { add, h, iconEl } from './dom';
import source from '../../../public/assets/content/review-section.md?raw';
import './review-doc.css';

export interface ReviewDocView {
  el: HTMLElement;
  reveal(i: number): gsap.core.Timeline;
  settleReveal(i?: number): void;
  slowScroll(duration?: number): gsap.core.Timeline;
  settleScroll(): void;
  /** 持续匀速（默认约 38 px/s）向下滚动到底，不阻塞步骤点击 */
  startAmbientScroll(pxPerSec?: number): void;
  stopAmbientScroll(): void;
  /** 滚动容器的最大可滚动距离（慢滚动到底用） */
  readonly maxScroll: number;
  readonly revealCount: number;
}

type BlockKind = 'thm' | 'proof' | 'eg' | 'note' | 'ask';

const KIND_BY_LABEL: Array<[RegExp, BlockKind]> = [
  [/^(定理|引理|推论|命题|定义)/, 'thm'],
  [/^证(明)?$/, 'proof'],
  [/^(例|例题)/, 'eg'],
  [/^(注|备注|说明)/, 'note'],
  [/^(课堂提问|思考|问题)/, 'ask'],
];

function labelOf(text: string): { kind: BlockKind; label: string; sub: string } | null {
  const clean = text.replace(/[*：:]/g, '').trim();
  for (const [pattern, kind] of KIND_BY_LABEL) {
    if (!pattern.test(clean)) continue;
    const match = /^([^（(]+)[（(]?([^）)]*)[）)]?$/.exec(clean);
    const label = (match?.[1] ?? clean).trim();
    const sub = (match?.[2] ?? '').trim();
    return { kind, label, sub };
  }
  return null;
}

interface TocEntry {
  block: HTMLElement;
  item: HTMLElement;
}

export function createReviewDoc(): ReviewDocView {
  const el = h('section', 'pg-rdoc');

  /* --- 左栏：阅读器 -------------------------------------------------------- */
  const crumb = add(
    h('div', 'pg-rdoc__crumb'),
    h('span', 'sk-badge', REVIEW_DOC.badge),
    h('span', 'pg-rdoc__path', REVIEW_DOC.path),
  );
  const h1 = h('h1', 'pg-rdoc__title', REVIEW_DOC.title);
  const sub = h('div', 'pg-rdoc__sub', REVIEW_DOC.subtitle);
  const fullscreenBtn = h('button', 'sk-btn sk-btn--outline sk-btn--sm', REVIEW_DOC.fullscreen);
  fullscreenBtn.type = 'button';
  const closeBtn = h('button', 'sk-icon-btn sk-icon-btn--sm');
  closeBtn.type = 'button';
  closeBtn.appendChild(iconEl('x', 28));
  const tools = add(h('div', 'pg-rdoc__tools'), fullscreenBtn, closeBtn);
  const titleRow = add(h('div', 'pg-rdoc__titlerow'), add(h('div', 'pg-rdoc__titles'), h1, sub), tools);
  const head = add(h('header', 'pg-rdoc__head'), crumb, titleRow);

  const progressFill = h('i', 'pg-rdoc__progress-fill');
  const progress = add(h('div', 'pg-rdoc__progress'), progressFill);

  const doc = h('article', 'pg-rdoc__doc');
  /* 去掉源文件里的 HTML 注释（markdown-it 配置为 html:false，否则会当正文渲染） */
  doc.innerHTML = renderMarkdown(source.replace(/<!--[\s\S]*?-->/g, ''));
  restructure(doc);
  const scroll = add(h('div', 'pg-rdoc__scroll sk-scroll'), doc);
  const reader = add(h('div', 'pg-rdoc__reader'), head, progress, scroll);

  /* --- 右栏：目录 + 信息卡 -------------------------------------------------- */
  const tocList = h('ul', 'pg-rdoc__toc-list');
  const tocEntries = buildToc(doc, tocList);
  const tocCard = add(
    h('div', 'pg-rdoc__card'),
    add(
      h('div', 'pg-rdoc__card-head'),
      h('span', 'pg-rdoc__card-title', '目录'),
      h('span', 'pg-rdoc__card-note', `${REVIEW_DOC.subtitle.split('·').length} 节`),
    ),
    tocList,
  );
  const infoCard = add(
    h('div', 'pg-rdoc__card pg-rdoc__card--soft'),
    add(h('div', 'pg-rdoc__card-head'), h('span', 'pg-rdoc__card-title', '文档')),
    add(
      h('div', 'pg-rdoc__meta'),
      ...REVIEW_DOC.meta.map((text) => h('span', 'pg-rdoc__meta-chip', text)),
    ),
    h('div', 'pg-rdoc__hint', '生成自 24 节课次笔记 + 课件，KaTeX 公式可读'),
  );
  const side = add(h('aside', 'pg-rdoc__side'), tocCard, infoCard);

  add(el, reader, side);

  /* --- 滚动 / 进度 / 目录高亮 --------------------------------------------- */
  const maxScroll = (): number => Math.max(0, scroll.scrollHeight - scroll.clientHeight);

  function syncScroll(): void {
    const max = maxScroll();
    const ratio = max > 0 ? scroll.scrollTop / max : 0;
    gsap.set(progressFill, { scaleX: Math.min(1, Math.max(0, ratio)), transformOrigin: 'left center' });
    for (const entry of tocEntries) {
      const top = entry.block.offsetTop;
      const active = scroll.scrollTop + 120 >= top;
      entry.item.classList.toggle('is-active', active);
    }
  }

  /* --- 揭示 -------------------------------------------------------------- */
  hide(head, 20);
  hide([scroll, side], 26);

  function reveal(_i = 0): gsap.core.Timeline {
    const tl = pageTimeline();
    tl.fromTo(
      head,
      { opacity: 0, y: 20, visibility: 'visible' },
      { opacity: 1, y: 0, duration: 0.66, ease: EASE.enter, immediateRender: false },
      0,
    );
    tl.fromTo(
      scroll,
      { opacity: 0, y: 26, visibility: 'visible' },
      { opacity: 1, y: 0, duration: 0.72, ease: EASE.enter, immediateRender: false },
      0.16,
    );
    tl.fromTo(
      side,
      { opacity: 0, y: 26, visibility: 'visible' },
      { opacity: 1, y: 0, duration: 0.72, ease: EASE.enter, immediateRender: false },
      0.24,
    );
    tl.call(() => {
      stopAmbientScroll();
      scroll.scrollTop = 0;
      syncScroll();
    }, undefined, 0);
    return tl;
  }

  function settleReveal(): void {
    stopAmbientScroll();
    show(head);
    show([scroll, side]);
    scroll.scrollTop = 0;
    syncScroll();
  }

  /** 慢滚停在文稿中段（定理与例题清晰可读），兼容旧调用。 */
  const READ_FOCUS_RATIO = 0.4;
  const readFocusTop = (): number => Math.round(maxScroll() * READ_FOCUS_RATIO);

  /* 持续缓滚（独立 RAF，不阻塞步骤点击；到文末自动停止） */
  let ambientRaf = 0;
  let ambientLast = 0;
  let ambientPos = 0;

  function stopAmbientScroll(): void {
    if (ambientRaf) {
      cancelAnimationFrame(ambientRaf);
      ambientRaf = 0;
    }
  }

  function startAmbientScroll(pxPerSec = 38): void {
    stopAmbientScroll();
    const speed = Number.isFinite(pxPerSec) && pxPerSec > 0 ? pxPerSec : 38;
    ambientPos = scroll.scrollTop;
    ambientLast = performance.now();
    const step = (now: number): void => {
      const dt = Math.min(0.05, Math.max(0, (now - ambientLast) / 1000));
      ambientLast = now;
      if (Math.abs(scroll.scrollTop - ambientPos) > 1.5) ambientPos = scroll.scrollTop;
      const max = maxScroll();
      ambientPos = Math.min(max, ambientPos + speed * dt);
      scroll.scrollTop = ambientPos;
      syncScroll();
      if (ambientPos >= max - 0.5) {
        ambientRaf = 0;
        scroll.scrollTop = max;
        syncScroll();
        return;
      }
      ambientRaf = requestAnimationFrame(step);
    };
    ambientRaf = requestAnimationFrame(step);
  }

  function slowScroll(duration = 6): gsap.core.Timeline {
    stopAmbientScroll();
    const tl = pageTimeline();
    const targetTop = readFocusTop();
    const safeDuration = Math.min(Math.max(duration, 0.4), 7);
    const state = { y: scroll.scrollTop };
    tl.to(state, {
      y: targetTop,
      duration: safeDuration,
      ease: 'power1.inOut',
      onUpdate: () => {
        scroll.scrollTop = state.y;
        syncScroll();
      },
      onComplete: syncScroll,
    }, 0);
    return tl;
  }

  function settleScroll(): void {
    stopAmbientScroll();
    scroll.scrollTop = readFocusTop();
    syncScroll();
  }

  return {
    el,
    reveal,
    settleReveal,
    slowScroll,
    settleScroll,
    startAmbientScroll,
    stopAmbientScroll,
    get maxScroll() {
      return maxScroll();
    },
    revealCount: 1,
  };
}

/* --------------------------------------------------------------------------
   目录：按 h3 分组，组下列出该节的“定理 / 证 / 例 …”块
   -------------------------------------------------------------------------- */
function buildToc(doc: HTMLElement, list: HTMLElement): TocEntry[] {
  const entries: TocEntry[] = [];
  const children = Array.from(doc.children);
  let currentGroup: HTMLElement | null = null;
  let subList: HTMLElement | null = null;

  for (const node of children) {
    const el = node as HTMLElement;
    if (el.classList.contains('pg-rdoc__h3')) {
      const item = h('li', 'pg-rdoc__toc-section');
      const link = h('span', 'pg-rdoc__toc-link', el.textContent ?? '');
      item.appendChild(link);
      subList = h('ul', 'pg-rdoc__toc-sub');
      item.appendChild(subList);
      list.appendChild(item);
      currentGroup = el;
      const entry: TocEntry = { block: el, item: link };
      entries.push(entry);
      continue;
    }
    if (!subList || !currentGroup) continue;
    const labelEl = el.querySelector<HTMLElement>('.pg-rdoc__label');
    if (!labelEl) continue;
    const item = h('li', 'pg-rdoc__toc-item', labelEl.textContent ?? '');
    subList.appendChild(item);
    entries.push({ block: el, item });
  }
  return entries;
}

/* --------------------------------------------------------------------------
   把渲染后的 markdown 重新分块：定理 / 证明 / 例 各自成块，配左侧色条与标签
   -------------------------------------------------------------------------- */
function restructure(doc: HTMLElement): void {
  const nodes = Array.from(doc.children);
  const out = document.createDocumentFragment();
  let body: HTMLElement | null = null;

  for (const node of nodes) {
    const tag = node.tagName;
    const strong = node.firstElementChild?.tagName === 'STRONG' ? node.firstElementChild : null;
    const info = strong ? labelOf(strong.textContent ?? '') : null;

    if (info) {
      const block = h('section', `pg-rdoc__block pg-rdoc__block--${info.kind}`);
      const labelRow = add(
        h('div', 'pg-rdoc__block-label'),
        h('span', `pg-rdoc__label pg-rdoc__label--${info.kind}`, info.label),
      );
      if (info.sub) labelRow.appendChild(h('span', 'pg-rdoc__label-sub', info.sub));
      block.appendChild(labelRow);
      body = h('div', 'pg-rdoc__block-body');
      block.appendChild(body);
      out.appendChild(block);

      /* 去掉正文里重复的 “定理（CRT）：”，只留内容 */
      strong?.remove();
      const firstNode = node.firstChild;
      if (firstNode && firstNode.nodeType === Node.TEXT_NODE) {
        const trimmed = (firstNode.textContent ?? '').replace(/^[：:、\s]+/, '');
        if (trimmed) firstNode.textContent = trimmed;
        else firstNode.remove();
      }
      const empty = !(node.textContent ?? '').trim() && node.children.length === 0;
      if (!empty) body.appendChild(node);
      continue;
    }

    if (tag === 'H1' || tag === 'H2' || tag === 'H3') {
      body = null;
      const heading = node as HTMLElement;
      heading.className = tag === 'H3' ? 'pg-rdoc__h3' : 'pg-rdoc__h2';
      out.appendChild(heading);
      continue;
    }

    const attachable =
      body && (tag === 'P' || tag === 'UL' || tag === 'OL' || node.classList.contains('md-math-block'));
    if (attachable && body) {
      body.appendChild(node);
    } else {
      body = null;
      out.appendChild(node);
    }
  }

  doc.replaceChildren(out);
}
