import { h, icon, type IconName } from './dom';

export interface LeadBullet {
  tag: string;
  text: string;
  tone?: 'accent' | 'success' | 'warning' | 'muted';
}

export interface LeadSpec {
  kicker?: string;
  icon?: IconName;
  /** 允许少量静态 HTML（<em> 高亮） */
  title: string;
  subtitle?: string;
  bullets?: LeadBullet[];
  variant?: 'seg' | 'full' | 'bar';
}

/** 笔记样式的大字导语块（每个视图顶部）。 */
export function buildLead(spec: LeadSpec): HTMLElement {
  const lead = h('section', `nt-lead nt-lead--${spec.variant ?? 'seg'}`);
  if (spec.kicker) {
    const kicker = h('div', 'nt-lead-kicker');
    const mark = h('span', 'nt-lead-mark');
    mark.append(icon(spec.icon ?? 'note', 22));
    const kickerText = h('span', 'nt-lead-kicker-text');
    kickerText.textContent = spec.kicker;
    kicker.append(mark, kickerText);
    lead.append(kicker);
  }

  const title = h('h1', 'nt-lead-title', spec.title);
  lead.append(title);

  if (spec.subtitle) {
    const sub = h('p', 'nt-lead-sub');
    sub.innerHTML = spec.subtitle;
    lead.append(sub);
  }

  if (spec.bullets?.length) {
    const grid = h('div', 'nt-lead-points');
    for (const bullet of spec.bullets) {
      const item = h('div', 'nt-lead-point');
      const tag = h('span', `nt-lead-tag nt-lead-tag--${bullet.tone ?? 'accent'}`);
      tag.textContent = bullet.tag;
      const text = h('span', 'nt-lead-point-text');
      text.innerHTML = bullet.text;
      item.append(tag, text);
      grid.append(item);
    }
    lead.append(grid);
  }

  const rule = h('div', 'nt-lead-rule');
  lead.append(rule);
  return lead;
}
