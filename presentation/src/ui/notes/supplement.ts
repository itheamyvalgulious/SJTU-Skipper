import { h, icon, type IconName } from './dom';
import { renderInlineMarkdown, renderMarkdown } from './markdown';
import type { SupplementSpec, SupplementKind } from './data';
import './notes.css';

const KIND_ICON: Record<SupplementKind, IconName> = {
  method: 'spark',
  counterexample: 'search',
  connection: 'layers',
};

export interface SupplementSection {
  el: HTMLElement;
  itemsEl: HTMLElement;
  itemEls: HTMLElement[];
}

/**
 * “课堂补充笔记”区块：放在完整笔记底部，与正文明显区分。
 * 左侧蓝色细竖线 + 浅蓝底 + “补充”徽章 + 类型标签。
 */
export function createSupplementSection(items: SupplementSpec[]): SupplementSection {
  const section = h('section', 'nt-supp-section');
  section.dataset.anchor = 'supplement-section';

  const lead = h('div', 'nt-supp-lead');
  const kicker = h('div', 'nt-supp-kicker');
  const kickerIcon = h('span', 'nt-supp-kicker-icon');
  kickerIcon.append(icon('plus', 20));
  const kickerText = h('span');
  kickerText.textContent = '课堂补充笔记 · 主动延伸';
  kicker.append(kickerIcon, kickerText);

  const title = h('h2', 'nt-supp-title');
  title.textContent = '主动补充：比课上再多一点';
  const sub = h('p', 'nt-supp-sub');
  sub.innerHTML =
    '不是复述板书，而是补上听懂所需的那一步——把老师跳过的推导、容易写反的条件、与前序课的联系整理在一起。';

  const points = h('div', 'nt-supp-points');
  const pointDefs: { kind: SupplementKind; text: string }[] = [
    { kind: 'method', text: '更易理解的方法' },
    { kind: 'counterexample', text: '反例 / 正例' },
    { kind: 'connection', text: '与前序课的联系' },
  ];
  for (const point of pointDefs) {
    const chip = h('span', `nt-supp-point nt-supp-point--${point.kind}`);
    chip.append(icon(KIND_ICON[point.kind], 20));
    const text = h('span');
    text.textContent = point.text;
    chip.append(text);
    points.append(chip);
  }
  lead.append(kicker, title, sub, points);

  const itemsEl = h('div', 'nt-supp-items');
  const itemEls: HTMLElement[] = [];

  for (const [index, item] of items.entries()) {
    const article = h('article', `nt-supp-item nt-supp-card nt-supp-item--${item.kind}`);
    /* 第一张「补充 · 更易理解的方法」蓝边卡片即完整笔记 supplement 步骤的精准锚点 */
    article.dataset.anchor = index === 0 ? 'supplement' : `supp-${index + 1}`;

    const head = h('div', 'nt-supp-item-head');
    const badge = h('span', 'nt-supp-badge');
    badge.textContent = '补充';
    const type = h('span', `nt-supp-type nt-supp-type--${item.kind}`);
    type.append(icon(KIND_ICON[item.kind], 18));
    const typeText = h('span');
    typeText.textContent = item.kindLabel;
    type.append(typeText);
    const source = h('span', 'nt-supp-source sk-mono');
    source.textContent = `${String(index + 1).padStart(2, '0')} · ${item.sourceBlock.toUpperCase()}`;
    head.append(badge, type, source);

    const titleEl = h('h3', 'nt-supp-item-title');
    titleEl.textContent = item.title;
    const intro = h('p', 'nt-supp-item-intro');
    intro.innerHTML = renderInlineMarkdown(item.intro);

    const body = h('div', 'nt-supp-item-body md-body');
    body.innerHTML = renderMarkdown(item.markdown);

    article.append(head, titleEl, intro, body);
    itemsEl.append(article);
    itemEls.push(article);
  }

  const foot = h('div', 'nt-supp-foot');
  const footIcon = h('span', 'nt-supp-foot-icon');
  footIcon.append(icon('spark', 20));
  const footText = h('span');
  footText.textContent =
    '补充来自独立写作阶段：先找“听懂的门槛”，再对照本课与前序课次的转写和板书。';
  foot.append(footIcon, footText);

  section.append(lead, itemsEl, foot);
  return { el: section, itemsEl, itemEls };
}
