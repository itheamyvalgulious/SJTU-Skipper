import { gsap } from 'gsap';

import {
  clockRange,
  h,
  icon,
  type IconName,
} from './dom';
import { renderInlineMarkdown, renderMarkdown } from './markdown';
import { createSupplementSection } from './supplement';
import {
  GOSSIP_SUMMARY,
  KNOWLEDGE_STATS,
  NOTICE_SUMMARY,
  curatedSupplements,
  gossipMarkdown,
  knowledgeMarkdown,
  noticeMarkdown,
  outlineBlocks,
} from './data';
import './notes.css';

export type NoteCategory = 'knowledge' | 'notice' | 'gossip';
export type NoteMode = 'summary' | 'detail';

export interface FullNotesOptions {
  category?: NoteCategory;
  mode?: NoteMode;
  /** 是否把课堂补充笔记放在知识详情底部（默认 true） */
  includeSupplement?: boolean;
}

export interface FullNotesView {
  el: HTMLElement;
  scroller: HTMLElement;
  stageEl: HTMLElement;
  switchCategory(category: NoteCategory): gsap.core.Timeline;
  settleCategory(category: NoteCategory): void;
  /** 兼容旧调用：概要 / 详细已移至真实应用右栏「生成」面板，这里为空操作 */
  switchMode(mode: NoteMode): gsap.core.Timeline;
  settleMode(mode: NoteMode): void;
  setMode(mode: NoteMode): gsap.core.Timeline;
  /** 紧凑标题条显示 / 隐藏 */
  setLeadVisible(visible: boolean): void;
  scrollToAnchor(name: string, duration?: number): gsap.core.Timeline;
  settleScrollToAnchor(name: string): void;
  /** 平滑慢滚：target 为 0–1 时视作滚动进度比例，>1 时视作像素位置 */
  scrollSlowly(target: number, duration?: number): gsap.core.Timeline;
  /** 持续匀速缓滚到文末（独立 RAF，不阻塞步骤点击） */
  startAmbientScroll(pxPerSec?: number): void;
  stopAmbientScroll(): void;
  scrollToSupplement(duration?: number): gsap.core.Timeline;
  settleScrollToSupplement(): void;
  settle(category?: NoteCategory, mode?: NoteMode): void;
  activeCategory(): NoteCategory;
  activeMode(): NoteMode;
}

const CATEGORY_META: Record<
  NoteCategory,
  { label: string; icon: IconName; anchor: string; count: string }
> = {
  knowledge: { label: '知识', icon: 'book', anchor: 'cat-knowledge', count: '15 个知识块' },
  notice: { label: '通知', icon: 'bell', anchor: 'cat-notice', count: '3 条提取' },
  gossip: { label: '闲话', icon: 'chat', anchor: 'cat-gossip', count: '3 个主题' },
};

const KIND_LABEL: Record<string, string> = {
  theorem: '定理',
  example: '例题',
  remark: '注记',
  proof: '证明',
};

const KIND_TONE: Record<string, string> = {
  theorem: 'accent',
  example: 'success',
  remark: 'muted',
  proof: 'warning',
};

/** outline.json 里是纯文本公式（x_n、||x||），做一层轻量排版。 */
function prettyOutline(text: string): string {
  return text
    .replace(/\|\|/g, '‖')
    .replace(/x_n/g, 'xₙ')
    .replace(/x_0/g, 'x₀')
    .replace(/x_i/g, 'xᵢ')
    .replace(/T_n/g, 'Tₙ')
    .replace(/T_0/g, 'T₀')
    .replace(/sqrt\(([^)]*)\)/g, '√($1)')
    .replace(/≤/g, '≤')
    .replace(/Σ/g, 'Σ');
}

export function createFullNotes(options: FullNotesOptions = {}): FullNotesView {
  let category: NoteCategory = options.category ?? 'knowledge';
  let mode: NoteMode = options.mode ?? 'detail';
  const includeSupplement = options.includeSupplement ?? true;

  const el = h('div', 'nt-view nt-full');

  const sheet = h('section', 'nt-sheet');
  const toolbar = h('div', 'nt-sheet-toolbar');

  const tabs = h('div', 'sk-tabs nt-tabs');
  tabs.setAttribute('role', 'tablist');
  tabs.setAttribute('aria-label', '笔记分类');
  const tabButtons = new Map<NoteCategory, HTMLButtonElement>();
  for (const key of ['knowledge', 'notice', 'gossip'] as NoteCategory[]) {
    const meta = CATEGORY_META[key];
    const button = h('button', 'sk-tab nt-tab');
    button.type = 'button';
    button.dataset.anchor = meta.anchor;
    button.dataset.category = key;
    button.setAttribute('role', 'tab');
    const iconEl = h('span', 'nt-tab-icon');
    iconEl.append(icon(meta.icon, 24));
    const label = h('span');
    label.textContent = meta.label;
    const count = h('span', 'nt-tab-count');
    count.textContent = meta.count;
    button.append(iconEl, label, count);
    tabs.append(button);
    tabButtons.set(key, button);
  }

  toolbar.append(tabs);

  const viewport = h('div', 'nt-doc-viewport sk-scroll');
  const stage = h('div', 'nt-doc-stage');
  viewport.append(stage);
  sheet.append(toolbar, viewport);
  el.append(sheet);

  const pageCache = new Map<string, HTMLElement>();
  let currentPage: HTMLElement | null = null;
  let stageBasePadTop: number | null = null;
  let stagePadExtra = 0;

  function setStagePadExtra(extra: number): void {
    if (stageBasePadTop === null) {
      stageBasePadTop = parseFloat(getComputedStyle(stage).paddingTop) || 20;
    }
    const next = Math.max(0, extra);
    if (next === stagePadExtra) return;
    const delta = next - stagePadExtra;
    stagePadExtra = next;
    if (next > 0) stage.style.paddingTop = `${stageBasePadTop + next}px`;
    else stage.style.removeProperty('padding-top');
    // 若当前在文末/中段滚动，同步补偿 scrollTop 保持当前视口画面零跳动
    if (viewport.scrollTop > 1) {
      viewport.scrollTop = Math.max(0, viewport.scrollTop + delta);
    }
  }

  /* 持续缓滚（独立 RAF，与步骤时间线解耦；调用 stopAmbientScroll 立即停止） */
  let ambientRaf = 0;
  let ambientLast = 0;
  let ambientPos = 0;

  function stopAmbientScroll(): void {
    if (ambientRaf) {
      cancelAnimationFrame(ambientRaf);
      ambientRaf = 0;
    }
  }

  function startAmbientScroll(pxPerSec = 32): void {
    stopAmbientScroll();
    const speed = Number.isFinite(pxPerSec) && pxPerSec > 0 ? pxPerSec : 32;
    ambientPos = viewport.scrollTop;
    ambientLast = performance.now();
    const step = (now: number): void => {
      const dt = Math.min(0.05, Math.max(0, (now - ambientLast) / 1000));
      ambientLast = now;
      if (Math.abs(viewport.scrollTop - ambientPos) > 1.5) ambientPos = viewport.scrollTop;
      const max = maxScroll();
      ambientPos = Math.min(max, ambientPos + speed * dt);
      viewport.scrollTop = ambientPos;
      if (ambientPos >= max - 0.5) {
        ambientRaf = 0;
        return;
      }
      ambientRaf = requestAnimationFrame(step);
    };
    ambientRaf = requestAnimationFrame(step);
  }

  function cacheKey(cat: NoteCategory, m: NoteMode): string {
    return `${cat}-${m}`;
  }

  function buildDocMeta(cat: NoteCategory, m: NoteMode, stats: string[]): HTMLElement {
    const row = h('div', 'nt-doc-meta');
    const crumb = h('span', 'nt-doc-crumb');
    crumb.append(icon('file', 20));
    const crumbText = h('span');
    crumbText.textContent = `完整笔记 / ${CATEGORY_META[cat].label}`;
    crumb.append(crumbText);
    const badge = h('span', 'sk-badge sk-badge--success');
    badge.textContent = m === 'summary' ? '概要版' : '已发布';
    row.append(crumb, badge);
    for (const stat of stats) {
      const item = h('span', 'nt-doc-stat sk-mono');
      item.textContent = stat;
      row.append(item);
    }
    const dot = h('span', 'nt-doc-meta-spacer');
    row.append(dot);
    return row;
  }

  function buildAbstract(): HTMLElement {
    const abstract = h('aside', 'nt-abstract');
    const label = h('div', 'nt-abstract-label');
    const labelIcon = h('span', 'nt-abstract-icon');
    labelIcon.append(icon('spark', 18));
    const labelText = h('span');
    labelText.textContent = '本课主线';
    label.append(labelIcon, labelText);

    const text = h('p', 'nt-abstract-text');
    text.innerHTML =
      '本课把数学分析中的微分学推广到线性赋范空间：<span data-anchor="ask-sel-start">先建立算子范数与有界线性算子</span>，再用它们<span data-anchor="ask-sel-end">定义 Fréchet 导数</span>。';

    const foot = h('div', 'nt-abstract-foot');
    const footText = h('span');
    footText.textContent = '从“可微”到“线性主部 + 高阶余项”';
    const footArrow = h('span', 'nt-abstract-arrow');
    footArrow.append(icon('arrow', 18));
    foot.append(footText, footArrow);
    abstract.append(label, text, foot);
    return abstract;
  }

  function buildKnowledgeDetail(): HTMLElement {
    const page = h('div', 'nt-doc-page nt-doc-page--knowledge-detail');
    page.dataset.category = 'knowledge';
    page.dataset.mode = 'detail';
    page.append(
      buildDocMeta('knowledge', 'detail', ['27.2 KB', '15 个知识块', '16 条脚注']),
    );

    const article = h('article', 'nt-note-md md-body');
    article.innerHTML = renderMarkdown(knowledgeMarkdown);

    const h1 = article.querySelector('h1');
    const abstract = buildAbstract();
    if (h1) h1.insertAdjacentElement('afterend', abstract);
    else article.prepend(abstract);

    if (includeSupplement) {
      const supplement = createSupplementSection(curatedSupplements);
      const footnotes = article.querySelector('.footnotes');
      if (footnotes) footnotes.before(supplement.el);
      else article.append(supplement.el);
    }

    page.append(article);
    return page;
  }

  function buildKnowledgeSummary(): HTMLElement {
    const page = h('div', 'nt-doc-page nt-doc-page--knowledge-summary');
    page.dataset.category = 'knowledge';
    page.dataset.mode = 'summary';
    page.append(buildDocMeta('knowledge', 'summary', ['15 个知识块', '≈3 分钟读完']));

    const hero = h('header', 'nt-summary-hero');
    const eyebrow = h('div', 'nt-summary-eyebrow');
    eyebrow.textContent = '本课概要 · 先看骨架';
    const title = h('h1', 'nt-summary-title');
    title.textContent = '线性赋范空间上的微分学';
    const lead = h('p', 'nt-summary-lead');
    lead.innerHTML = renderInlineMarkdown(
      '本课把微分学从 $\\mathbb{R}^n$ 推广到赋范空间：范数 → 线性算子 → 算子范数 → 有界性与连续性 → Fréchet 导数。',
    );
    const stats = h('div', 'nt-summary-stats');
    for (const stat of KNOWLEDGE_STATS) {
      const item = h('div', 'nt-summary-stat');
      const value = h('strong', 'nt-summary-stat-value');
      value.textContent = stat.value;
      const label = h('span', 'nt-summary-stat-label');
      label.textContent = stat.label;
      item.append(value, label);
      stats.append(item);
    }
    hero.append(eyebrow, title, lead, stats);

    const list = h('div', 'nt-outline-list');
    for (const block of outlineBlocks) {
      const row = h('div', 'nt-outline-row');
      const id = h('span', 'nt-outline-id sk-mono');
      id.textContent = block.block_id;
      const main = h('div', 'nt-outline-main');
      const rowTitle = h('h3', 'nt-outline-title');
      rowTitle.textContent = prettyOutline(block.title);
      const summary = h('p', 'nt-outline-summary');
      summary.textContent = prettyOutline(block.summary);
      main.append(rowTitle, summary);
      const side = h('div', 'nt-outline-side');
      const kind = h('span', `nt-outline-kind nt-outline-kind--${KIND_TONE[block.kind] ?? 'muted'}`);
      kind.textContent = KIND_LABEL[block.kind] ?? block.kind;
      const time = h('span', 'nt-outline-time sk-mono');
      time.textContent = clockRange(block.span);
      side.append(kind, time);
      row.append(id, main, side);
      list.append(row);
    }

    page.append(hero, list);
    return page;
  }

  function buildNoticeSummary(): HTMLElement {
    const page = h('div', 'nt-doc-page nt-doc-page--notice-summary');
    page.dataset.category = 'notice';
    page.dataset.mode = 'summary';
    page.append(buildDocMeta('notice', 'summary', ['3 条提取', '1 条待办']));

    const hero = h('header', 'nt-summary-hero nt-summary-hero--slim');
    const eyebrow = h('div', 'nt-summary-eyebrow');
    eyebrow.textContent = '通知速览 · 只看要行动的';
    const title = h('h1', 'nt-summary-title');
    title.textContent = '作业、考试与课程安排';
    const lead = h('p', 'nt-summary-lead');
    lead.textContent = '从 110 分钟课堂里只把“要做什么”拎出来——其余都可以稍后再看。';
    hero.append(eyebrow, title, lead);

    const grid = h('div', 'nt-notice-grid');
    for (const notice of NOTICE_SUMMARY) {
      const card = h('article', `nt-notice-card nt-notice-card--${notice.key}`);
      const cardHead = h('div', 'nt-notice-head');
      const cardIcon = h('span', 'nt-notice-icon');
      cardIcon.append(icon(notice.icon, 26));
      const cardTitle = h('h3', 'nt-notice-title');
      cardTitle.textContent = notice.title;
      cardHead.append(cardIcon, cardTitle);
      const body = h('p', 'nt-notice-body');
      body.innerHTML = renderInlineMarkdown(notice.body);
      const foot = h('div', 'nt-notice-foot');
      foot.textContent = notice.meta;
      card.append(cardHead, body, foot);
      grid.append(card);
    }
    page.append(hero, grid);
    return page;
  }

  function buildGossipSummary(): HTMLElement {
    const page = h('div', 'nt-doc-page nt-doc-page--gossip-summary');
    page.dataset.category = 'gossip';
    page.dataset.mode = 'summary';
    page.append(buildDocMeta('gossip', 'summary', ['3 个主题', '0 条考点']));

    const hero = h('header', 'nt-summary-hero nt-summary-hero--slim');
    const eyebrow = h('div', 'nt-summary-eyebrow');
    eyebrow.textContent = '课堂闲话 · 也许有趣';
    const title = h('h1', 'nt-summary-title');
    title.textContent = '老师没写进板书的那部分';
    const lead = h('p', 'nt-summary-lead');
    lead.textContent = '课程定位、讲授取舍与课堂互动——不考，但能帮你理解这门课为什么这样上。';
    hero.append(eyebrow, title, lead);

    const grid = h('div', 'nt-gossip-grid');
    for (const topic of GOSSIP_SUMMARY) {
      const card = h('article', 'nt-gossip-card');
      const titleEl = h('h3', 'nt-gossip-title');
      titleEl.textContent = topic.title;
      const body = h('p', 'nt-gossip-body');
      body.textContent = topic.body;
      const quote = h('blockquote', 'nt-gossip-quote');
      quote.textContent = topic.quote;
      card.append(titleEl, body, quote);
      grid.append(card);
    }
    const quoteCard = h('aside', 'nt-gossip-bigquote');
    const quoteMark = h('span', 'nt-gossip-bigquote-mark');
    quoteMark.append(icon('quote', 36));
    const quoteText = h('p', 'nt-gossip-bigquote-text');
    quoteText.textContent = '“你累了吗？我累了。”“那怎么办？下课呗。”';
    const quoteFoot = h('span', 'nt-gossip-bigquote-foot');
    quoteFoot.textContent = '课堂原话 · 12-09 09:41';
    quoteCard.append(quoteMark, quoteText, quoteFoot);
    page.append(hero, grid, quoteCard);
    return page;
  }

  function buildTextDetail(cat: NoteCategory, source: string, stats: string[]): HTMLElement {
    const page = h('div', `nt-doc-page nt-doc-page--${cat}-detail`);
    page.dataset.category = cat;
    page.dataset.mode = 'detail';
    page.append(buildDocMeta(cat, 'detail', stats));
    const article = h('article', 'nt-note-md md-body');
    article.innerHTML = renderMarkdown(source);
    page.append(article);
    return page;
  }

  function pageFor(cat: NoteCategory, m: NoteMode): HTMLElement {
    const key = cacheKey(cat, m);
    const cached = pageCache.get(key);
    if (cached) return cached;
    let page: HTMLElement;
    if (cat === 'knowledge') {
      page = m === 'detail' ? buildKnowledgeDetail() : buildKnowledgeSummary();
    } else if (cat === 'notice') {
      page = m === 'detail'
        ? buildTextDetail('notice', noticeMarkdown, ['0.4 KB', '3 条提取', '已去重'])
        : buildNoticeSummary();
    } else {
      page = m === 'detail'
        ? buildTextDetail('gossip', gossipMarkdown, ['2.3 KB', '3 个主题', '0 条考点'])
        : buildGossipSummary();
    }
    pageCache.set(key, page);
    return page;
  }

  function updateTabs(): void {
    for (const [key, button] of tabButtons) {
      button.classList.toggle('is-active', key === category);
      button.setAttribute('aria-selected', key === category ? 'true' : 'false');
    }
  }

  interface SwapResult {
    page: HTMLElement;
    ghost: HTMLElement | null;
    changed: boolean;
  }

  function clearPageTransitionStyles(page: HTMLElement): void {
    page.style.removeProperty('z-index');
    page.style.removeProperty('background');
    page.style.removeProperty('min-height');
    page.style.removeProperty('box-shadow');
  }

  function applyState(nextCategory: NoteCategory, animate = false): SwapResult {
    stopAmbientScroll();
    setStagePadExtra(0);
    const changed = nextCategory !== category;
    const old = currentPage;
    const prevScrollTop = viewport.scrollTop;
    category = nextCategory;

    for (const ghost of stage.querySelectorAll<HTMLElement>('.nt-doc-ghost')) ghost.remove();
    const page = pageFor(category, mode);
    gsap.killTweensOf(page);
    clearPageTransitionStyles(page);

    let ghost: HTMLElement | null = null;
    const viewH = Math.max(viewport.clientHeight, 600);
    if (animate && old && old !== page) {
      // 旧页当前视口画面以 opacity:1 冻结在底层（按 prevScrollTop 平移对齐，避免滚回顶部跳闪）；
      // 新页放在上层(z-index:4)配纯白底色与四周遮罩，从 opacity:0 → 1 平滑覆盖，
      // 每一帧叠加不透明度恒为 1，彻底杜绝切换瞬间的白闪与布局跳动。
      ghost = h('div', 'nt-doc-ghost');
      ghost.style.height = `${viewH}px`;
      const inner = old.cloneNode(true) as HTMLElement;
      clearPageTransitionStyles(inner);
      inner.style.opacity = '1';
      inner.style.transform = `translateY(${-prevScrollTop}px)`;
      ghost.append(inner);
      stage.append(ghost);
      old.remove();
    } else if (old && old !== page) {
      old.remove();
    }
    if (!page.isConnected) stage.append(page);
    if (animate && changed) {
      page.style.zIndex = '4';
      page.style.background = 'var(--surface)';
      page.style.minHeight = `${viewH}px`;
      page.style.boxShadow = '0 -32px 0 36px var(--surface)';
      gsap.set(page, { opacity: 0, y: 0 });
    } else {
      gsap.set(page, { opacity: 1, y: 0 });
    }
    currentPage = page;
    updateTabs();
    viewport.scrollTop = 0;
    return { page, ghost, changed };
  }

  function buildTimeline(result: SwapResult, scrollTop?: number, scrollDuration = 0.72): gsap.core.Timeline {
    const tl = gsap.timeline({ paused: true });
    const cleanup = (): void => {
      result.ghost?.remove();
      clearPageTransitionStyles(result.page);
    };
    if (result.changed) {
      tl.fromTo(
        result.page,
        { opacity: 0 },
        { opacity: 1, duration: 0.28, ease: 'power2.out', immediateRender: false },
        0,
      );
      tl.call(cleanup, undefined, 0.29);
    } else if (result.ghost) {
      tl.call(cleanup, undefined, 0);
    }
    if (scrollTop !== undefined) {
      tl.to(
        viewport,
        { scrollTop, duration: scrollDuration, ease: 'power1.inOut' },
        result.changed ? 0.22 : 0,
      );
    }
    return tl;
  }

  function switchCategory(next: NoteCategory): gsap.core.Timeline {
    if (next === category) {
      const tl = gsap.timeline({ paused: true });
      const button = tabButtons.get(next);
      if (button) {
        tl.fromTo(
          button,
          { backgroundColor: 'rgba(211, 227, 253, 0.7)' },
          { backgroundColor: 'rgba(211, 227, 253, 0)', duration: 0.5, ease: 'power2.out' },
        );
      }
      return tl;
    }
    const result = applyState(next, true);
    return buildTimeline(result);
  }

  function settleCategory(next: NoteCategory): void {
    applyState(next, false);
    stage.querySelector<HTMLElement>('.nt-doc-ghost')?.remove();
  }

  function noopTimeline(): gsap.core.Timeline {
    return gsap.timeline({ paused: true });
  }

  /** 概要 / 详细已移至真实应用右栏「生成」面板；旧调用保留为空操作。 */
  function switchMode(_next: NoteMode): gsap.core.Timeline {
    return noopTimeline();
  }

  function settleMode(_next: NoteMode): void {
    // 兼容旧调用：不再切换页面或改动 DOM。
  }

  function setMode(_next: NoteMode): gsap.core.Timeline {
    return noopTimeline();
  }

  function setLeadVisible(_visible: boolean): void {
    // 顶部 lead 栏已移除，保留空操作兼容旧调用
  }

  /** #stage 被 CSS transform:scale(s) 缩放时，把 getBoundingClientRect 的屏幕像素换算回逻辑像素。 */
  function viewportScale(): number {
    const rect = viewport.getBoundingClientRect();
    if (viewport.clientWidth > 0 && rect.width > 0) {
      return rect.width / viewport.clientWidth;
    }
    const stageEl = document.getElementById('stage');
    if (stageEl) {
      const s = parseFloat(stageEl.style.getPropertyValue('--stage-scale'));
      if (Number.isFinite(s) && s > 0) return s;
    }
    return 1;
  }

  function maxScroll(): number {
    return Math.max(0, viewport.scrollHeight - viewport.clientHeight);
  }

  function targetScrollTop(target: HTMLElement): number {
    const scale = viewportScale();
    const rect = target.getBoundingClientRect();
    const viewRect = viewport.getBoundingClientRect();
    const raw = viewport.scrollTop + (rect.top - viewRect.top) / scale - 28;
    return Math.max(0, Math.min(raw, maxScroll()));
  }

  function centeredScrollTop(target: HTMLElement): number {
    const scale = viewportScale();
    const rect = target.getBoundingClientRect();
    const viewRect = viewport.getBoundingClientRect();
    const logicalH = rect.height / scale;
    const offset =
      logicalH < viewport.clientHeight
        ? Math.max(24, (viewport.clientHeight - logicalH) / 2)
        : 28;
    const raw = viewport.scrollTop + (rect.top - viewRect.top) / scale - offset;
    return Math.max(0, Math.min(raw, maxScroll()));
  }

  /**
   * 把 ask-sel-start ~ ask-sel-end 目标句子滚到阅读视口垂直偏中下（约 68% 处），
   * 既处于视觉焦点，又在标出文字的右上方留出充裕空间让提问框紧贴显示。
   */
  function selectionScrollTop(): number | null {
    const start = findAnchor('ask-sel-start');
    const end = findAnchor('ask-sel-end');
    if (!start || !end) return null;
    const measure = (): number => {
      const scale = viewportScale();
      const viewRect = viewport.getBoundingClientRect();
      const sr = start.getBoundingClientRect();
      const er = end.getBoundingClientRect();
      const top = Math.min(sr.top, er.top);
      const bottom = Math.max(sr.bottom, er.bottom);
      const centerLogical = viewport.scrollTop + ((top + bottom) / 2 - viewRect.top) / scale;
      // 放在视口 68% 高度处，让右上方紧贴的提问框不会顶出上沿
      return centerLogical - viewport.clientHeight * 0.68;
    };
    let raw = measure();
    /* 句子靠近文首时 scrollTop 无法为负：幂等补足顶部留白（绝不重复累加） */
    if (raw < 0) {
      const need = Math.ceil(stagePadExtra - raw + 2);
      setStagePadExtra(need);
      raw = measure();
    }
    return Math.max(0, Math.min(raw, maxScroll()));
  }

  function isSelectionAnchor(name: string): boolean {
    return name === 'ask-sel-start' || name === 'ask-sel-end';
  }

  function findAnchor(name: string): HTMLElement | null {
    return stage.querySelector<HTMLElement>(`[data-anchor="${name}"]`);
  }

  /** 真正的补充卡片：第一张蓝边「补充 · 更易理解的方法 / 反方向三角不等式」。 */
  function findSupplementTarget(): HTMLElement | null {
    return (
      stage.querySelector<HTMLElement>('.nt-supp-card') ??
      stage.querySelector<HTMLElement>('.nt-supp-item') ??
      findAnchor('supplement')
    );
  }

  function scrollToAnchor(name: string, duration = 0.8): gsap.core.Timeline {
    stopAmbientScroll();
    const tl = gsap.timeline({ paused: true });
    let top: number | null = null;
    if (isSelectionAnchor(name)) top = selectionScrollTop();
    if (top === null) {
      const target = findAnchor(name);
      if (!target) return tl;
      top = targetScrollTop(target);
    }
    tl.to(viewport, { scrollTop: top, duration, ease: 'power3.inOut' });
    return tl;
  }

  function settleScrollToAnchor(name: string): void {
    stopAmbientScroll();
    if (isSelectionAnchor(name)) {
      const top = selectionScrollTop();
      if (top !== null) {
        viewport.scrollTop = top;
        return;
      }
    }
    const target = findAnchor(name);
    if (!target) return;
    viewport.scrollTop = targetScrollTop(target);
  }

  /** 平滑慢滚：target ≤ 1 视为滚动进度比例，> 1 视为像素位置。 */
  function scrollSlowly(target: number, duration = 2.4): gsap.core.Timeline {
    stopAmbientScroll();
    const tl = gsap.timeline({ paused: true });
    const max = maxScroll();
    const dest = target >= 0 && target <= 1 ? target * max : target;
    tl.to(viewport, {
      scrollTop: Math.max(0, Math.min(dest, max)),
      duration,
      ease: 'power1.inOut',
    });
    return tl;
  }

  function scrollToSupplement(duration = 0.2): gsap.core.Timeline {
    stopAmbientScroll();
    if (category !== 'knowledge') {
      const result = applyState('knowledge');
      const target = findSupplementTarget();
      const top = target ? centeredScrollTop(target) : 0;
      return buildTimeline(result, top, duration);
    }
    const target = findSupplementTarget();
    const tl = gsap.timeline({ paused: true });
    if (!target) return tl;
    const top = centeredScrollTop(target);
    tl.to(viewport, { scrollTop: top, duration, ease: 'power2.out' });
    return tl;
  }

  function settleScrollToSupplement(): void {
    stopAmbientScroll();
    if (category !== 'knowledge') applyState('knowledge', false);
    else setStagePadExtra(0);
    stage.querySelector<HTMLElement>('.nt-doc-ghost')?.remove();
    const target = findSupplementTarget();
    if (target) viewport.scrollTop = centeredScrollTop(target);
  }

  function settle(nextCategory?: NoteCategory, _nextMode?: NoteMode): void {
    stopAmbientScroll();
    const cat = nextCategory ?? category;
    applyState(cat);
    stage.querySelector<HTMLElement>('.nt-doc-ghost')?.remove();
  }

  // 预先构建三个分类页面，保证点击「通知 / 闲话 / 知识」切换时零同步 Markdown 解析开销、零首帧卡顿。
  pageFor('knowledge', 'detail');
  pageFor('notice', 'detail');
  pageFor('gossip', 'detail');
  applyState(category);

  return {
    el,
    scroller: viewport,
    stageEl: stage,
    switchCategory,
    settleCategory,
    switchMode,
    settleMode,
    setMode,
    setLeadVisible,
    scrollToAnchor,
    settleScrollToAnchor,
    scrollSlowly,
    startAmbientScroll,
    stopAmbientScroll,
    scrollToSupplement,
    settleScrollToSupplement,
    settle,
    activeCategory: () => category,
    activeMode: () => mode,
  };
}
