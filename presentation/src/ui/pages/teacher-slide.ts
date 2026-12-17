/* ==========================================================================
   老师的 PPT（完整 1920×1080）：SJTU-Skipper 不是什么
   --------------------------------------------------------------------------
   - DOM 版：镜头推到 3D 幕布铺满后交叉切换上来；
   - Canvas 版：drawTeacherSlideToCanvas(canvas, revealProgress) 画同一张，
     用于 3D 幕布远距离贴图（远景看不出与 DOM 的差别，近景切 DOM）。
   ========================================================================== */
import { gsap } from 'gsap';
import { EASE, pageTimeline } from './anim';
import { TEACHER_SLIDE } from './content';
import { add, h } from './dom';
import './teacher-slide.css';

export interface TeacherSlideView {
  el: HTMLElement;
  enter(): gsap.core.Timeline;
  settle(): void;
  exit(): gsap.core.Timeline;
  settleExit(): void;
}

/* --- 画布版本用到的设计常量（与 teacher-slide.css 逐像素一致） ---------- */
const CANVAS_DESIGN = {
  w: 1920,
  h: 1080,
  barH: 12,
  barColor: '#0b2a5b',
  barAccent: '#2f6fd0',
  paper: '#fdfdfb',
  ink: '#10233f',
  muted: '#5f6b7c',
  titleSize: 84,
  kickerSize: 26,
  itemNoSize: 46,
  itemTitleSize: 42,
  itemTitleLH: 42 * 1.3,
  itemBodySize: 27,
  itemBodyLH: 27 * 1.6,
  colX: [112, 720, 1328],
  colW: 496,
  itemTop: 440,
} as const;

const SERIF = '"Noto Serif CJK SC", "Source Han Serif SC", "Songti SC", SimSun, Georgia, serif';
const SANS = '"Noto Sans CJK SC", "PingFang SC", "Microsoft YaHei", Roboto, Helvetica, Arial, sans-serif';

function easeOut(t: number): number {
  const c = Math.min(1, Math.max(0, t));
  return 1 - Math.pow(1 - c, 3);
}

/** 阶段进度：把 [start, end] 映射成 0..1 并缓动。 */
function phase(p: number, start: number, end: number): number {
  if (end <= start) return p >= end ? 1 : 0;
  return easeOut((p - start) / (end - start));
}

const NO_LINE_START = '，。、；：？！）】》”’…—';

function wrapLines(
  ctx: CanvasRenderingContext2D,
  text: string,
  maxWidth: number,
): string[] {
  const lines: string[] = [];
  let current = '';
  for (const ch of text) {
    const next = current + ch;
    if (ctx.measureText(next).width > maxWidth && current) {
      /* 中文避头点：行首不放标点，直接把它留在上一行 */
      if (NO_LINE_START.includes(ch) && current.length > 1) {
        lines.push(next);
        current = '';
        continue;
      }
      lines.push(current);
      current = ch;
    } else {
      current = next;
    }
  }
  if (current) lines.push(current);
  return lines;
}

/**
 * 把老师的 PPT 画到 canvas 上（Canvas2D，坐标系统一为 1920×1080）。
 * @param revealProgress 0..1，驱动逐级揭示（0 只有纸面+顶条，1 全部出现）
 */
export function drawTeacherSlideToCanvas(
  canvas: HTMLCanvasElement,
  revealProgress: number,
): void {
  const width = canvas.width || CANVAS_DESIGN.w;
  const height = canvas.height || CANVAS_DESIGN.h;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  const p = Math.min(1, Math.max(0, revealProgress));

  ctx.save();
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.clearRect(0, 0, width, height);
  ctx.fillStyle = CANVAS_DESIGN.paper;
  ctx.fillRect(0, 0, width, height);
  ctx.scale(width / CANVAS_DESIGN.w, height / CANVAS_DESIGN.h);
  // 统一使用 textBaseline = 'top'，与 teacher-slide.css 的 top 像素坐标严丝合缝对齐
  ctx.textBaseline = 'top';

  /* 顶部深蓝细条（随进度生长） */
  ctx.fillStyle = CANVAS_DESIGN.barColor;
  ctx.fillRect(0, 0, CANVAS_DESIGN.w * Math.min(1, p * 4.2), CANVAS_DESIGN.barH);
  ctx.fillStyle = CANVAS_DESIGN.barAccent;
  ctx.fillRect(0, CANVAS_DESIGN.barH, CANVAS_DESIGN.w * phase(p, 0.02, 0.24), 4);

  /* 眉标（CSS: top: 118px, font-size: 26px） */
  const kicker = phase(p, 0.06, 0.3);
  if (kicker > 0) {
    ctx.globalAlpha = kicker;
    ctx.fillStyle = '#1c3f7a';
    ctx.font = `600 ${CANVAS_DESIGN.kickerSize}px ${SANS}`;
    ctx.fillText(TEACHER_SLIDE.kicker, 112, 118);
    ctx.fillStyle = CANVAS_DESIGN.muted;
    ctx.font = `500 ${CANVAS_DESIGN.kickerSize}px ${SANS}`;
    ctx.textAlign = 'right';
    ctx.fillText(`${TEACHER_SLIDE.pageNo} / ${TEACHER_SLIDE.pageTotal}`, 1808, 118);
    ctx.textAlign = 'left';
    ctx.globalAlpha = 1;
  }

  /* 标题（CSS: left: 110px, top: 180px, font-size: 84px, line-height: 1） */
  const title = phase(p, 0.12, 0.44);
  if (title > 0) {
    ctx.globalAlpha = title;
    ctx.save();
    ctx.translate(0, (1 - title) * 26);
    ctx.fillStyle = CANVAS_DESIGN.ink;
    ctx.font = `700 ${CANVAS_DESIGN.titleSize}px ${SERIF}`;
    ctx.fillText(TEACHER_SLIDE.title, 110, 180);
    ctx.restore();
    ctx.globalAlpha = 1;
  }

  /* 标题下细线 + 短深蓝段（CSS: top: 322px, height: 4px, mark width: 168px） */
  const rule = phase(p, 0.18, 0.5);
  if (rule > 0) {
    ctx.fillStyle = 'rgb(16 35 63 / 14%)';
    ctx.fillRect(112, 322, 1808 - 112, 4);
    ctx.fillStyle = CANVAS_DESIGN.barColor;
    ctx.fillRect(112, 322, 168 * rule, 4);
  }

  /* 三栏内容（CSS: top: 440px, width: 480px） */
  TEACHER_SLIDE.items.forEach((item, index) => {
    const start = 0.34 + index * 0.11;
    const appear = phase(p, start, start + 0.22);
    if (appear <= 0) return;
    const x = CANVAS_DESIGN.colX[index];
    const top = CANVAS_DESIGN.itemTop;
    ctx.globalAlpha = appear;
    ctx.save();
    ctx.translate(0, (1 - appear) * 30);

    /* 列间竖线（CSS: left: -60px, top: 24px, height: 320px） */
    if (index > 0) {
      ctx.fillStyle = 'rgb(16 35 63 / 10%)';
      ctx.fillRect(x - 60, top + 24, 1, 320);
    }

    /* 编号（CSS: font-size: 46px, line-height: 1） */
    ctx.fillStyle = CANVAS_DESIGN.barAccent;
    ctx.font = `700 ${CANVAS_DESIGN.itemNoSize}px ${SERIF}`;
    ctx.fillText(item.no, x, top);

    /* 编号下的短线（CSS: margin-top: 6px, width: 56px, height: 3px） */
    ctx.fillStyle = 'rgb(47 111 208 / 55%)';
    ctx.fillRect(x, top + CANVAS_DESIGN.itemNoSize + 6, 56, 3);

    /* 小标题（CSS: margin-top: 26px → top + 46 + 6 + 3 + 26 = top + 81） */
    const titleTop = top + CANVAS_DESIGN.itemNoSize + 6 + 3 + 26;
    ctx.fillStyle = CANVAS_DESIGN.ink;
    ctx.font = `700 ${CANVAS_DESIGN.itemTitleSize}px ${SERIF}`;
    const titleLines = wrapLines(ctx, item.title, CANVAS_DESIGN.colW);
    titleLines.forEach((line, lineIndex) => {
      ctx.fillText(line, x, titleTop + lineIndex * CANVAS_DESIGN.itemTitleLH);
    });

    /* 正文（CSS: margin-top: 20px, font-size: 27px, line-height: 1.6） */
    const bodyTop = titleTop + titleLines.length * CANVAS_DESIGN.itemTitleLH + 20;
    ctx.fillStyle = CANVAS_DESIGN.muted;
    ctx.font = `400 ${CANVAS_DESIGN.itemBodySize}px ${SANS}`;
    const bodyLines = wrapLines(ctx, item.body, CANVAS_DESIGN.colW);
    bodyLines.forEach((line, lineIndex) => {
      ctx.fillText(line, x, bodyTop + lineIndex * CANVAS_DESIGN.itemBodyLH);
    });

    ctx.restore();
    ctx.globalAlpha = 1;
  });

  /* 页脚（CSS: bottom: 92px, padding-top: 22px, border-top: 1px, foot-no 34px） */
  const footer = phase(p, 0.72, 1);
  if (footer > 0) {
    ctx.globalAlpha = footer;
    const footTextTop = 1080 - 92 - 34;
    const footLineY = footTextTop - 22;
    ctx.fillStyle = 'rgb(16 35 63 / 12%)';
    ctx.fillRect(112, footLineY, 1808 - 112, 1);
    ctx.fillStyle = CANVAS_DESIGN.muted;
    ctx.font = `400 24px ${SANS}`;
    ctx.fillText(TEACHER_SLIDE.footer, 112, footTextTop + 8);
    ctx.fillStyle = CANVAS_DESIGN.ink;
    ctx.font = `600 34px ${SERIF}`;
    ctx.textAlign = 'right';
    ctx.fillText(TEACHER_SLIDE.pageNo, 1808, footTextTop);
    ctx.textAlign = 'left';
    ctx.globalAlpha = 1;
  }

  ctx.restore();
}

/* ==========================================================================
   DOM 版
   ========================================================================== */
export function createTeacherSlide(): TeacherSlideView {
  const el = h('section', 'pg-tsl');

  const barTop = h('div', 'pg-tsl__bar');
  const barAccent = h('div', 'pg-tsl__bar-accent');

  const kicker = h('span', 'pg-tsl__kicker', TEACHER_SLIDE.kicker);
  const pageno = h('span', 'pg-tsl__pageno', `${TEACHER_SLIDE.pageNo} / ${TEACHER_SLIDE.pageTotal}`);
  const head = add(h('header', 'pg-tsl__head'), kicker, pageno);

  const title = h('h1', 'pg-tsl__title', TEACHER_SLIDE.title);
  const rule = add(h('div', 'pg-tsl__rule'), h('i', 'pg-tsl__rule-mark'));
  const titleBlock = add(h('div', 'pg-tsl__titleblock'), title, rule);

  const itemEls = TEACHER_SLIDE.items.map((item) =>
    add(
      h('div', 'pg-tsl__item'),
      h('div', 'pg-tsl__item-no', item.no),
      h('div', 'pg-tsl__item-title', item.title),
      h('div', 'pg-tsl__item-body', item.body),
    ),
  );
  const items = add(h('div', 'pg-tsl__items'), ...itemEls);

  const foot = add(
    h('footer', 'pg-tsl__foot'),
    h('span', 'pg-tsl__foot-text', TEACHER_SLIDE.footer),
    h('span', 'pg-tsl__foot-no', TEACHER_SLIDE.pageNo),
  );

  add(el, barTop, barAccent, head, titleBlock, items, foot);

  /* --- 初始状态 ---------------------------------------------------------- */
  gsap.set(barTop, { scaleX: 0, transformOrigin: 'left center' });
  gsap.set(barAccent, { scaleX: 0, transformOrigin: 'left center' });
  gsap.set([kicker, pageno], { opacity: 0, y: 12 });
  gsap.set(title, { opacity: 0, y: 26 });
  gsap.set(rule, { scaleX: 0, transformOrigin: 'left center' });
  gsap.set(itemEls, { opacity: 0, y: 30 });
  gsap.set(foot, { opacity: 0, y: 14 });

  function enter(): gsap.core.Timeline {
    const tl = pageTimeline();
    tl.to(barTop, { scaleX: 1, duration: 0.52, ease: EASE.move }, 0);
    tl.to(barAccent, { scaleX: 1, duration: 0.62, ease: EASE.move }, 0.06);
    tl.to([kicker, pageno], { opacity: 1, y: 0, duration: 0.5, ease: EASE.enter, stagger: 0.06 }, 0.16);
    tl.to(title, { opacity: 1, y: 0, duration: 0.66, ease: EASE.enter }, 0.24);
    tl.to(rule, { scaleX: 1, duration: 0.6, ease: EASE.move }, 0.36);
    tl.to(
      itemEls,
      { opacity: 1, y: 0, duration: 0.62, ease: EASE.enter, stagger: 0.16 },
      0.6,
    );
    tl.to(foot, { opacity: 1, y: 0, duration: 0.5, ease: EASE.enter }, 1.1);
    return tl;
  }

  function settle(): void {
    gsap.set([barTop, barAccent, rule], { scaleX: 1 });
    gsap.set([kicker, pageno, title, foot], { opacity: 1, y: 0 });
    gsap.set(itemEls, { opacity: 1, y: 0 });
  }

  function exit(): gsap.core.Timeline {
    const tl = pageTimeline();
    tl.to(el, { opacity: 0, duration: 0.5, ease: EASE.exit }, 0);
    tl.set(el, { visibility: 'hidden' });
    return tl;
  }

  function settleExit(): void {
    gsap.set(el, { opacity: 0, visibility: 'hidden' });
  }

  return { el, enter, settle, exit, settleExit };
}
