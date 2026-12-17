/* ==========================================================================
   “笔记页”共用外壳：三条需求大字页（intro / need / cycle）都用它
   --------------------------------------------------------------------------
   版式（大屏、填满应用壳内容区 ≈1772×624）：
     左 zone  = 徽章/路径 + 大标题(68px) + lead(30px) + 细线 + 正文 + 页脚页码
     右 zone  = 各页自己的视觉块（词典卡 / 心声卡列 / 循环图）
   窄容器（≤1320px，如 center+right 布局）下退化为单列（用容器查询）。
   ========================================================================== */
import { gsap } from 'gsap';
import { EASE, hide, show } from './anim';
import { add, h } from './dom';
import './note-pages.css';

export interface NotePageOptions {
  /** 左上角徽章，如“导言” */
  badge: string;
  /** 面包屑，如“笔记 · 总纲 / 第 1 页” */
  path: string;
  title: string;
  lead: string;
  /** 右下角页码，如“01 — 03” */
  page: string;
}

export interface NotePage {
  el: HTMLElement;
  /** 左 zone 根节点 */
  main: HTMLElement;
  /** 左 zone 正文容器 */
  body: HTMLElement;
  /** 右 zone 根节点（放视觉块） */
  aside: HTMLElement;
  head: HTMLElement;
  titleChars: HTMLElement[];
  titleEl: HTMLElement;
  leadEl: HTMLElement;
  ruleEl: HTMLElement;
  footEl: HTMLElement;
  /** 头部进场（挂到调用方的时间线） */
  headIn(tl: gsap.core.Timeline, at?: number): void;
  /** 头部恢复隐藏初态（倒退重进时避免先闪现完成态） */
  resetHead(): void;
  /** 头部完成态（settle） */
  settleHead(): void;
}

export function createNotePage(opts: NotePageOptions): NotePage {
  const el = h('section', 'pg-note');

  const badge = h('span', 'pg-note__badge', opts.badge);
  const path = h('span', 'pg-note__path', opts.path);
  const meta = add(h('div', 'pg-note__meta'), badge, path);

  const titleEl = h('h1', 'pg-note__title');
  const titleChars = [...opts.title].map((ch) => {
    const span = h('span', 'pg-note__char', ch);
    titleEl.appendChild(span);
    return span;
  });

  const leadEl = h('p', 'pg-note__lead', opts.lead);
  const head = add(h('header', 'pg-note__head'), meta, titleEl, leadEl);

  const ruleEl = add(h('div', 'pg-note__rule'), h('i', 'pg-note__rule-mark'));
  const body = h('div', 'pg-note__body');
  const pageno = h('span', 'pg-note__pageno', opts.page);
  const footEl = add(h('footer', 'pg-note__foot'), pageno);

  const main = add(h('div', 'pg-note__main'), head, ruleEl, body);
  const aside = h('div', 'pg-note__aside');
  add(el, main, aside, footEl);

  function resetHead(): void {
    gsap.killTweensOf([meta, ...titleChars, leadEl, ruleEl, footEl]);
    hide(meta, 16);
    hide(titleChars, 40);
    hide(leadEl, 20);
    gsap.set(ruleEl, { scaleX: 0, transformOrigin: 'left center' });
    hide(footEl, 12);
  }

  resetHead();

  function headIn(tl: gsap.core.Timeline, at = 0): void {
    tl.to(meta, { opacity: 1, y: 0, visibility: 'visible', duration: 0.6, ease: EASE.enter }, at);
    tl.to(
      titleChars,
      { opacity: 1, y: 0, visibility: 'visible', duration: 0.78, ease: EASE.enter, stagger: 0.03 },
      at + 0.06,
    );
    tl.to(leadEl, { opacity: 1, y: 0, visibility: 'visible', duration: 0.66, ease: EASE.enter }, at + 0.3);
    tl.to(ruleEl, { scaleX: 1, duration: 0.8, ease: EASE.move }, at + 0.38);
    tl.to(footEl, { opacity: 1, y: 0, visibility: 'visible', duration: 0.6, ease: EASE.enter }, at + 0.44);
  }

  function settleHead(): void {
    show([meta, titleChars, leadEl, footEl]);
    gsap.set(ruleEl, { scaleX: 1 });
  }

  return { el, main, body, aside, head, titleChars, titleEl, leadEl, ruleEl, footEl, headIn, resetHead, settleHead };
}
