/* ==========================================================================
   封面（1920×1080，全屏）：冷调浅色 + 品牌渐变 wordmark + 极细网格/航线
   --------------------------------------------------------------------------
   reveal 分段：intro() 一次进场；exit() 文字上浮淡出（衔接浏览器界面）。
   ========================================================================== */
import { gsap } from 'gsap';
import { brandLogo } from '../shell/icons';
import { EASE, hide, pageTimeline, show } from './anim';
import { BRAND, COVER } from './content';
import { add, h } from './dom';
import './cover.css';

export interface CoverView {
  el: HTMLElement;
  /** 进场（paused，由编排方 add 进 ctx.tl） */
  intro(): gsap.core.Timeline;
  settleIntro(): void;
  /** 退场：文字上浮淡出 */
  exit(): gsap.core.Timeline;
  settleExit(): void;
}

/* 航线从文字下方（y≈990）横穿空档，再沿右侧空档上行，避免压住标题/副标题 */
const ROUTE_PATH =
  'M-40 986 C 320 952, 640 906, 1000 878 S 1440 830, 1620 700 S 1760 420, 1880 236';

export function createCover(): CoverView {
  const el = h('section', 'pg-cover');

  /* --- 背景：网格 + 光晕 ------------------------------------------------- */
  const grid = h('div', 'pg-cover__grid');
  const glowA = h('div', 'pg-cover__glow pg-cover__glow--a');
  const glowB = h('div', 'pg-cover__glow pg-cover__glow--b');
  const halo = h('div', 'pg-cover__halo');

  const route = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  route.setAttribute('class', 'pg-cover__route');
  route.setAttribute('viewBox', '0 0 1920 1080');
  route.setAttribute('fill', 'none');
  route.setAttribute('aria-hidden', 'true');
  route.innerHTML = `
    <defs>
      <linearGradient id="pg-cover-route" x1="0" y1="1010" x2="1900" y2="220"
        gradientUnits="userSpaceOnUse">
        <stop offset="0" stop-color="#0b57d0" stop-opacity="0.03"/>
        <stop offset="0.5" stop-color="#1a73e8" stop-opacity="0.22"/>
        <stop offset="1" stop-color="#4285f4" stop-opacity="0.6"/>
      </linearGradient>
    </defs>
    <path class="pg-cover__route-line" d="${ROUTE_PATH}" stroke="url(#pg-cover-route)"
      stroke-width="2" stroke-dasharray="12 16" stroke-linecap="round"/>
    <circle class="pg-cover__route-dot" cx="320" cy="952" r="7" fill="#0b57d0" opacity="0.3"/>
    <circle class="pg-cover__route-dot" cx="1000" cy="878" r="7" fill="#1a73e8" opacity="0.45"/>
    <circle class="pg-cover__route-dot" cx="1620" cy="700" r="8" fill="#1a73e8" opacity="0.6"/>
    <circle class="pg-cover__route-dot" cx="1880" cy="236" r="9" fill="#4285f4" opacity="0.8"/>
  `;

  /* --- 顶部 -------------------------------------------------------------- */
  const logo = h('span', 'pg-cover__logo');
  logo.innerHTML = brandLogo('pg-cover__logo-svg');
  const top = add(
    h('header', 'pg-cover__top'),
    add(h('div', 'pg-cover__orgline'), logo, h('span', 'pg-cover__org', `${COVER.eyebrow}`)),
    h('span', 'pg-cover__year', '2026'),
  );

  /* --- 中心 ------------------------------------------------------------- */
  const mark = h('div', 'pg-cover__mark');
  mark.innerHTML = brandLogo('pg-cover__mark-svg');

  const title = h('h1', 'pg-cover__title', COVER.title);
  const sub = h('p', 'pg-cover__sub', COVER.subtitle);
  const hair = h('div', 'pg-cover__hair');
  const members = add(
    h('div', 'pg-cover__members'),
    h('span', 'pg-cover__members-label', COVER.membersLabel),
    h('span', 'pg-cover__members-list', BRAND.members.join(' · ')),
  );

  const center = add(h('main', 'pg-cover__center'), mark, title, sub, hair, members);

  /* --- 底部 ------------------------------------------------------------- */
  const bottom = add(h('footer', 'pg-cover__bottom'), h('span', 'pg-cover__hint', COVER.hint));

  add(el, grid, glowA, glowB, halo, route, top, center, bottom);

  /* --- 初始状态 ---------------------------------------------------------- */
  hide(mark, 18);
  hide(sub, 22);
  hide(members, 18);
  hide([top, bottom], 14);
  hide(hair, 0);
  /* 标题：品牌渐变文字用 clip-path 擦除式进场（逐字分会破坏 background-clip） */
  gsap.set(title, { clipPath: 'inset(0% 100% 0% 0%)', opacity: 0, y: 16 });
  gsap.set(hair, { scaleX: 0, opacity: 0, visibility: 'hidden', transformOrigin: '50% 50%' });
  gsap.set(grid, { opacity: 0 });
  gsap.set([glowA, glowB, halo], { opacity: 0, scale: 1.08 });

  const routeLine = route.querySelector<SVGPathElement>('.pg-cover__route-line');
  const routeDots = Array.from(route.querySelectorAll<SVGCircleElement>('.pg-cover__route-dot'));
  const lineLength = routeLine ? routeLine.getTotalLength() : 0;
  if (routeLine) {
    gsap.set(routeLine, { strokeDasharray: `${lineLength}`, strokeDashoffset: lineLength, opacity: 0.9 });
  }
  gsap.set(routeDots, { opacity: 0, scale: 0.4, transformOrigin: '50% 50%' });

  /* --- 进场 -------------------------------------------------------------- */
  function intro(): gsap.core.Timeline {
    const tl = pageTimeline();
    tl.to(grid, { opacity: 1, duration: 1.2, ease: EASE.enter }, 0);
    tl.to(glowA, { opacity: 1, scale: 1, duration: 1.6, ease: 'sine.out' }, 0.05);
    tl.to(glowB, { opacity: 1, scale: 1, duration: 1.8, ease: 'sine.out' }, 0.15);
    tl.to(halo, { opacity: 1, scale: 1, duration: 1.8, ease: 'sine.out' }, 0.1);
    if (routeLine) {
      tl.to(routeLine, { strokeDashoffset: 0, duration: 2.1, ease: 'power2.inOut' }, 0.15);
    }
    tl.to(routeDots, { opacity: 1, scale: 1, duration: 0.6, ease: EASE.enter, stagger: 0.24 }, 0.9);
    tl.to(top, { opacity: 1, y: 0, visibility: 'visible', duration: 0.7, ease: EASE.enter }, 0.1);
    tl.to(mark, { opacity: 1, y: 0, visibility: 'visible', duration: 0.7, ease: EASE.enter }, 0.05);
    tl.fromTo(
      title,
      { clipPath: 'inset(0% 100% 0% 0%)', opacity: 0, y: 16 },
      { clipPath: 'inset(0% 0% 0% 0%)', opacity: 1, y: 0, duration: 1.15, ease: 'power3.inOut' },
      0.28,
    );
    tl.to(sub, { opacity: 1, y: 0, visibility: 'visible', duration: 0.8, ease: EASE.enter }, 0.7);
    tl.to(hair, { opacity: 1, scaleX: 1, visibility: 'visible', duration: 0.9, ease: EASE.move }, 0.85);
    tl.to(members, { opacity: 1, y: 0, visibility: 'visible', duration: 0.8, ease: EASE.enter }, 0.95);
    tl.to(bottom, { opacity: 1, y: 0, visibility: 'visible', duration: 0.8, ease: EASE.enter }, 1.05);
    return tl;
  }

  function settleIntro(): void {
    show([grid, top, mark, sub, members, bottom, hair, glowA, glowB, halo, routeDots]);
    gsap.set(title, { clipPath: 'inset(0% 0% 0% 0%)', opacity: 1, y: 0 });
    gsap.set(hair, { scaleX: 1 });
    gsap.set(grid, { opacity: 1 });
    gsap.set([glowA, glowB, halo], { opacity: 1, scale: 1 });
    gsap.set(routeDots, { opacity: 1, scale: 1 });
    if (routeLine) gsap.set(routeLine, { strokeDashoffset: 0 });
  }

  /* --- 退场 -------------------------------------------------------------- */
  function exit(): gsap.core.Timeline {
    const tl = pageTimeline();
    tl.to([top, bottom], { opacity: 0, y: -18, duration: 0.5, ease: EASE.exit }, 0);
    tl.to(mark, { opacity: 0, y: -26, duration: 0.5, ease: EASE.exit }, 0.04);
    tl.to(
      title,
      { opacity: 0, y: -42, clipPath: 'inset(0% 0% 100% 0%)', duration: 0.62, ease: EASE.exit },
      0.02,
    );
    tl.to(sub, { opacity: 0, y: -30, duration: 0.5, ease: EASE.exit }, 0.12);
    tl.to(hair, { opacity: 0, scaleX: 0.4, duration: 0.5, ease: EASE.exit }, 0.1);
    tl.to(members, { opacity: 0, y: -22, duration: 0.5, ease: EASE.exit }, 0.18);
    tl.to([grid, glowA, glowB, halo, routeDots], { opacity: 0, duration: 0.66, ease: EASE.exit }, 0.3);
    if (routeLine) {
      tl.to(routeLine, { opacity: 0, duration: 0.5, ease: EASE.exit }, 0.3);
    }
    tl.to(el, { opacity: 0, duration: 0.5, ease: 'none' }, 0.55);
    tl.set(el, { visibility: 'hidden' });
    return tl;
  }

  function settleExit(): void {
    gsap.set(el, { opacity: 0, visibility: 'hidden' });
  }

  return { el, intro, settleIntro, exit, settleExit };
}
