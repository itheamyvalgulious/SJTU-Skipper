import { gsap } from 'gsap';

import { buildLead } from './lead';
import { renderMarkdown } from './markdown';
import {
  clock,
  clockRange,
  h,
  icon,
  stripFirstHeading,
  type IconName,
} from './dom';
import { CLASS_META, segmentByNo, segments, type SegmentSpec } from './data';
import './notes.css';

export interface SegNotesOptions {
  initialOpen?: number;
}

type SegmentStatus = SegmentSpec['status'];

const STATUS_TEXT: Record<SegmentStatus, string> = {
  published: '已发布',
  generating: '生成中',
  queued: '待生成',
};

const STATUS_CLASS: Record<SegmentStatus, string> = {
  published: 'sk-status sk-status--done',
  generating: 'sk-status sk-status--running',
  queued: 'sk-status sk-status--idle',
};

export interface SegNotesView {
  el: HTMLElement;
  listEl: HTMLElement;
  readerEl: HTMLElement;
  openSegment(no: number): gsap.core.Timeline;
  settleOpenSegment(no: number): void;
  closeSegment(): gsap.core.Timeline;
  settleCloseSegment(): void;
  publishSegment(no: number): gsap.core.Timeline;
  settlePublishSegment(no: number): void;
  listEnter(): gsap.core.Timeline;
  prepareListEnter(): void;
  settleListEnter(): void;
  currentOpen(): number | null;
}

/** 分段笔记：每 10 分钟一段的列表 + 阅读面板。 */
export function createSegNotes(options: SegNotesOptions = {}): SegNotesView {
  let openNo: number | null = options.initialOpen ?? null;
  const statuses = new Map<number, SegmentStatus>(
    segments.map((segment) => [segment.no, segment.status]),
  );
  const items = new Map<number, HTMLElement>();

  const el = h('div', 'nt-view nt-seg');

  const lead = buildLead({
    title: '每 10 分钟，<em>catch</em> 一次老师的进度',
    variant: 'seg',
  });
  el.append(lead);

  const body = h('div', 'nt-seg-body');
  const listCard = h('section', 'nt-seg-list-card sk-card sk-card--flush');
  const listHead = h('header', 'nt-seg-list-head');
  const listTop = h('div', 'nt-seg-list-top');
  const listTitle = h('h2', 'nt-seg-list-heading');
  listTitle.textContent = '本课分段';
  const listCount = h('span', 'nt-seg-count');
  listTop.append(listTitle, listCount);
  const listSub = h('p', 'nt-seg-list-sub');
  listSub.textContent = `${CLASS_META.course} · ${CLASS_META.label}`;
  listHead.append(listTop, listSub);

  const list = h('ol', 'nt-seg-list');
  list.setAttribute('aria-label', '分段笔记列表');
  for (const segment of segments) {
    const item = h('li', 'nt-seg-item');
    item.dataset.seg = String(segment.no);
    item.dataset.anchor = `seg-${segment.no}`;

    const rail = h('span', 'nt-seg-rail');
    const main = h('div', 'nt-seg-item-main');
    const head = h('div', 'nt-seg-item-head');
    const time = h('span', 'nt-seg-time sk-mono');
    time.textContent = `${clock(segment.start)}–${clock(segment.end)}`;
    const title = h('span', 'nt-seg-item-title');
    title.textContent = segment.title;
    head.append(time, title);

    const meta = h('div', 'nt-seg-item-meta');
    const label = h('span', 'nt-seg-item-label');
    label.textContent = `第 ${segment.no} 段 · 10 分钟`;
    const status = h('span', 'nt-seg-status');
    meta.append(label, status);

    const bar = h('div', 'nt-seg-bar');
    const fill = h('span', 'nt-seg-bar-fill');
    bar.append(fill);

    main.append(head, meta, bar);
    const chevron = h('span', 'nt-seg-chevron');
    chevron.append(icon('chevron', 26));
    item.append(rail, main, chevron);
    list.append(item);
    items.set(segment.no, item);
  }

  const listFoot = h('footer', 'nt-seg-list-foot');
  const auto = h('span', 'nt-seg-auto');
  const autoDot = h('span', 'nt-seg-auto-dot');
  const autoText = h('span');
  autoText.textContent = '直播中 · 每 10 分钟自动更新';
  auto.append(autoDot, autoText);
  const total = h('span', 'nt-seg-total sk-mono');
  total.textContent = '5 段 / 全课 110 min';
  listFoot.append(auto, total);

  listCard.append(listHead, list, listFoot);

  const reader = h('section', 'nt-seg-reader sk-card sk-card--flush');
  const readerInner = h('div', 'nt-seg-reader-inner');
  reader.append(readerInner);

  body.append(listCard, reader);
  el.append(body);

  function refreshCounts(): void {
    const published = segments.filter((segment) => statuses.get(segment.no) === 'published').length;
    const generating = segments.find((segment) => statuses.get(segment.no) === 'generating');
    listCount.textContent = `已发布 ${published} / ${segments.length} 段`;
    listCount.dataset.state = generating ? 'running' : 'idle';
    listSub.textContent = `${CLASS_META.course} · ${CLASS_META.label}`;
  }

  function applyStatus(no: number, status: SegmentStatus): void {
    const item = items.get(no);
    if (!item) return;
    item.dataset.status = status;
    item.classList.toggle('is-generating', status === 'generating');
    item.classList.toggle('is-published', status === 'published');
    item.classList.toggle('is-queued', status === 'queued');
    const badge = item.querySelector<HTMLElement>('.nt-seg-status');
    if (badge) {
      badge.className = `nt-seg-status ${STATUS_CLASS[status]}`;
      badge.innerHTML = `<span class="sk-status__dot"></span>${STATUS_TEXT[status]}`;
    }
    const fill = item.querySelector<HTMLElement>('.nt-seg-bar-fill');
    if (fill) {
      fill.style.width = status === 'published' ? '100%' : status === 'generating' ? '58%' : '0%';
      fill.classList.toggle('is-running', status === 'generating');
    }
    const label = item.querySelector<HTMLElement>('.nt-seg-item-label');
    if (label) label.textContent = status === 'queued' ? '等待生成' : `第 ${no} 段 · 10 分钟`;
  }

  function applyAllStatuses(): void {
    for (const segment of segments) applyStatus(segment.no, statuses.get(segment.no) ?? 'queued');
    refreshCounts();
  }

  function setActive(no: number | null): void {
    for (const [itemNo, item] of items) {
      item.classList.toggle('is-active', itemNo === no);
    }
    openNo = no;
  }

  function renderEmpty(): void {
    readerInner.innerHTML = '';
    const empty = h('div', 'nt-seg-empty');
    const badge = h('div', 'nt-seg-empty-icon');
    badge.append(icon('layers', 44));
    const title = h('h3', 'nt-seg-empty-title');
    title.textContent = '选一段，回到那 10 分钟';
    const desc = h('p', 'nt-seg-empty-desc');
    desc.innerHTML =
      '左侧按时间列出这节课的分段笔记。<br>点开任意一段，就能看到那个时间窗口里的知识、通知与闲话。';
    const hint = h('div', 'nt-seg-empty-hint');
    const hintIcon = h('span', 'nt-seg-empty-hint-icon');
    hintIcon.append(icon('arrow', 20));
    const hintText = h('span');
    hintText.textContent = '正在跟听时，先扫一眼标题再决定要不要看正文';
    hint.append(hintIcon, hintText);
    empty.append(badge, title, desc, hint);
    readerInner.append(empty);
  }

  function renderReader(no: number): void {
    const segment = segmentByNo(no);
    if (!segment) {
      renderEmpty();
      return;
    }
    const status = statuses.get(segment.no) ?? 'queued';
    readerInner.innerHTML = '';

    const head = h('header', 'nt-seg-reader-head');
    const kickerRow = h('div', 'nt-seg-reader-kicker-row');
    const kicker = h('span', 'nt-seg-reader-kicker');
    kicker.textContent = `第 ${segment.no} 段 · ${clock(segment.start)}–${clock(segment.end)}`;
    const badge = h('span', `sk-status ${STATUS_CLASS[status]}`);
    badge.innerHTML = `<span class="sk-status__dot"></span>${STATUS_TEXT[status]}`;
    kickerRow.append(kicker, badge);
    const title = h('h2', 'nt-seg-reader-title');
    title.textContent = segment.title;
    const meta = h('p', 'nt-seg-reader-meta');
    meta.textContent = `${CLASS_META.course} · ${CLASS_META.label} · 知识`;
    head.append(kickerRow, title, meta);

    if (status === 'published' && segment.markdown) {
      const scroll = h('div', 'nt-seg-reader-scroll sk-scroll');
      const article = h('article', 'nt-seg-reader-md md-body');
      article.innerHTML = renderMarkdown(
        stripFirstHeading(segment.markdown),
        {},
      );
      scroll.append(article);
      readerInner.append(head, scroll);
    } else if (status === 'generating') {
      const pending = h('div', 'nt-seg-pending');
      const pulse = h('div', 'nt-seg-pending-bar');
      const pulseFill = h('span', 'nt-seg-pending-fill');
      pulse.append(pulseFill);
      const text = h('p', 'nt-seg-pending-text');
      text.textContent = '正在生成这一段：转写已就绪，正在整理知识、通知与闲话。';
      const skeleton = h('div', 'nt-seg-skeleton');
      for (let i = 0; i < 4; i += 1) {
        const line = h('span', 'nt-seg-skeleton-line');
        line.style.width = `${92 - i * 9}%`;
        skeleton.append(line);
      }
      pending.append(pulse, text, skeleton);
      readerInner.append(head, pending);
    } else {
      const queued = h('div', 'nt-seg-queued');
      const queuedIcon = h('div', 'nt-seg-queued-icon');
      queuedIcon.append(icon('clock', 40));
      const queuedTitle = h('h3', 'nt-seg-queued-title');
      queuedTitle.textContent = '排队中';
      const desc = h('p', 'nt-seg-queued-desc');
      desc.textContent = '前一段完成后，这一段会自动开始。';
      queued.append(queuedIcon, queuedTitle, desc);
      readerInner.append(head, queued);
    }
  }

  function pulseTimeline(target: HTMLElement): gsap.core.Timeline {
    const tl = gsap.timeline({ paused: true });
    tl.fromTo(
      target,
      { opacity: 0.55, y: 4 },
      { opacity: 1, y: 0, duration: 0.36, ease: 'power2.out' },
    );
    return tl;
  }

  function openSegment(no: number): gsap.core.Timeline {
    const segment = segmentByNo(no);
    if (!segment) return gsap.timeline({ paused: true });
    const already = openNo === no;
    setActive(no);
    renderReader(no);
    const tl = gsap.timeline({ paused: true });
    if (already) {
      tl.fromTo(readerInner, { opacity: 0.6 }, { opacity: 1, duration: 0.3, ease: 'power2.out' });
      return tl;
    }
    const article = readerInner.querySelector<HTMLElement>('.nt-seg-reader-md');
    const head = readerInner.querySelector<HTMLElement>('.nt-seg-reader-head');
    if (head) {
      tl.fromTo(head, { opacity: 0, y: 10 }, { opacity: 1, y: 0, duration: 0.36, ease: 'power3.out' });
    }
    if (article) {
      tl.fromTo(
        article,
        { opacity: 0, y: 16 },
        { opacity: 1, y: 0, duration: 0.46, ease: 'power3.out' },
        0.06,
      );
    }
    const scroll = readerInner.querySelector<HTMLElement>('.nt-seg-reader-scroll');
    if (scroll) tl.set(scroll, { scrollTop: 0 }, 0);
    return tl;
  }

  function settleOpenSegment(no: number): void {
    setActive(no);
    renderReader(no);
    const scroll = readerInner.querySelector<HTMLElement>('.nt-seg-reader-scroll');
    if (scroll) scroll.scrollTop = 0;
  }

  function closeSegment(): gsap.core.Timeline {
    setActive(null);
    renderEmpty();
    const tl = gsap.timeline({ paused: true });
    tl.fromTo(readerInner, { opacity: 0.5 }, { opacity: 1, duration: 0.24, ease: 'power2.out' });
    return tl;
  }

  function settleCloseSegment(): void {
    setActive(null);
    renderEmpty();
  }

  function publishSegment(no: number): gsap.core.Timeline {
    const tl = gsap.timeline({ paused: true });
    if (statuses.get(no) !== 'generating') {
      const item = items.get(no);
      return item ? pulseTimeline(item) : tl;
    }

    statuses.set(no, 'published');
    const next = segments.find((segment) => statuses.get(segment.no) === 'queued');
    if (next) statuses.set(next.no, 'generating');
    for (const segment of segments) applyStatus(segment.no, statuses.get(segment.no) ?? 'queued');
    refreshCounts();
    if (openNo === no) renderReader(no);

    const item = items.get(no);
    const fill = item?.querySelector<HTMLElement>('.nt-seg-bar-fill');
    if (fill) {
      tl.fromTo(fill, { width: '58%' }, { width: '100%', duration: 0.55, ease: 'power2.inOut' });
    }
    if (item) {
      tl.fromTo(
        item,
        { backgroundColor: 'rgba(211, 227, 253, 0.95)' },
        { backgroundColor: 'rgba(211, 227, 253, 0)', duration: 0.9, ease: 'power2.out' },
        0,
      );
      const badge = item.querySelector<HTMLElement>('.nt-seg-status');
      if (badge) {
        tl.fromTo(badge, { scale: 0.9, opacity: 0.4 }, { scale: 1, opacity: 1, duration: 0.4, ease: 'back.out(1.8)' }, 0.3);
      }
    }
    if (next) {
      const nextItem = items.get(next.no);
      if (nextItem) {
        tl.fromTo(
          nextItem,
          { opacity: 0.5, x: -8 },
          { opacity: 1, x: 0, duration: 0.45, ease: 'power3.out' },
          0.35,
        );
      }
    }
    return tl;
  }

  function settlePublishSegment(no: number): void {
    if (statuses.get(no) === 'generating') {
      statuses.set(no, 'published');
      const next = segments.find((segment) => statuses.get(segment.no) === 'queued');
      if (next) statuses.set(next.no, 'generating');
    }
    applyAllStatuses();
    if (openNo === no) renderReader(no);
  }

  function prepareListEnter(): void {
    const nodes = [...items.values()];
    gsap.killTweensOf([...nodes, listFoot]);
    gsap.set(nodes, { opacity: 0, x: -20 });
    gsap.set(listFoot, { opacity: 0, y: 8 });
  }

  function listEnter(): gsap.core.Timeline {
    prepareListEnter();
    const tl = gsap.timeline({ paused: true });
    const nodes = [...items.values()];
    tl.fromTo(
      nodes,
      { opacity: 0, x: -20 },
      { opacity: 1, x: 0, duration: 0.42, ease: 'power3.out', stagger: 0.06, immediateRender: false },
    );
    tl.fromTo(
      listFoot,
      { opacity: 0, y: 8 },
      { opacity: 1, y: 0, duration: 0.35, ease: 'power2.out', immediateRender: false },
      0.2,
    );
    return tl;
  }

  function settleListEnter(): void {
    const nodes = [...items.values()];
    gsap.killTweensOf([...nodes, listFoot]);
    gsap.set(nodes, { opacity: 1, x: 0 });
    gsap.set(listFoot, { opacity: 1, y: 0 });
  }

  applyAllStatuses();
  if (openNo !== null) {
    setActive(openNo);
    renderReader(openNo);
  } else {
    renderEmpty();
  }

  return {
    el,
    listEl: list,
    readerEl: readerInner,
    openSegment,
    settleOpenSegment,
    closeSegment,
    settleCloseSegment,
    publishSegment,
    settlePublishSegment,
    listEnter,
    prepareListEnter,
    settleListEnter,
    currentOpen: () => openNo,
  };
}

export function segmentRangeLabel(no: number): string {
  const segment = segmentByNo(no);
  return segment ? clockRange(`${segment.start}s-${segment.end}s`) : '';
}

export type { IconName };
