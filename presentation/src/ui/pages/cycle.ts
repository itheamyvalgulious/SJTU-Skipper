/* ==========================================================================
   循环页（笔记 tab 内）：一个良性循环的学习方式
   --------------------------------------------------------------------------
   版式：左 zone = 三条主张 + 50% 关键数字 + 脚注；右 zone = 循环图（直径 560）
   循环图：四段弧 + 四个节点卡（标题 28px / 副标 21px）+ 沿环流动的 4 个光点
           光点整体旋转：先加速（越转越快），随后持续匀速转动
   reveal 分段：
     reveal(0) 头部 + 三条主张 + 50% + 循环图底盘
     reveal(1) 节点卡 + 弧光 + 光点流动
   ========================================================================== */
import { gsap } from 'gsap';
import { EASE, hide, pageTimeline, show, staggerUp } from './anim';
import { CYCLE } from './content';
import { add, h } from './dom';
import { createNotePage } from './note-page';

export interface CycleView {
  el: HTMLElement;
  reveal(i: number): gsap.core.Timeline;
  settleReveal(i: number): void;
  reset(): void;
  readonly revealCount: number;
}

const SVG_NS = 'http://www.w3.org/2000/svg';

function svgEl<K extends keyof SVGElementTagNameMap>(
  tag: K,
  attrs: Record<string, string | number> = {},
): SVGElementTagNameMap[K] {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, String(value));
  return node;
}

const CX = 280;
const CY = 280;
const R = 150;
const CARD_W = 220;
const CARD_H = 74;

function polar(angleDeg: number, radius = R): { x: number; y: number } {
  const rad = (angleDeg * Math.PI) / 180;
  return { x: CX + radius * Math.cos(rad), y: CY + radius * Math.sin(rad) };
}

function arcPath(from: number, to: number, radius = R): string {
  const a = polar(from, radius);
  const b = polar(to, radius);
  return `M ${a.x.toFixed(2)} ${a.y.toFixed(2)} A ${radius} ${radius} 0 0 1 ${b.x.toFixed(2)} ${b.y.toFixed(2)}`;
}

export function createCyclePage(): CycleView {
  const page = createNotePage({
    badge: CYCLE.badge,
    path: CYCLE.path,
    title: CYCLE.title,
    lead: CYCLE.lead,
    page: CYCLE.page,
  });

  /* --- 左侧三条主张 ------------------------------------------------------ */
  const pointCards = CYCLE.points.map((point, index) =>
    add(
      h('div', 'pg-cycle__point'),
      h('span', 'pg-cycle__point-idx', String(index + 1).padStart(2, '0')),
      add(
        h('div', 'pg-cycle__point-body'),
        h('div', 'pg-cycle__point-title', point.title),
        h('div', 'pg-cycle__point-text', point.text),
      ),
    ),
  );
  const points = add(h('div', 'pg-cycle__points'), ...pointCards);

  const key = add(
    h('div', 'pg-cycle__key'),
    h('span', 'pg-cycle__key-number pg-grad', CYCLE.keyNumber),
    h('span', 'pg-cycle__key-caption', CYCLE.keyNumberCaption),
  );
  const footnote = h('div', 'pg-cycle__footnote', CYCLE.footnote);

  /* --- 循环图 ------------------------------------------------------------ */
  const ring = svgEl('svg', { viewBox: '0 0 560 560', class: 'pg-cycle__ring' });
  ring.setAttribute('aria-hidden', 'true');

  ring.appendChild(
    svgEl('circle', {
      class: 'pg-cycle__spiral',
      cx: CX,
      cy: CY,
      r: R - 62,
      'stroke-dasharray': '6 12',
    }),
  );
  const outerSpiral = svgEl('circle', {
    class: 'pg-cycle__spiral',
    cx: CX,
    cy: CY,
    r: R + 52,
    'stroke-dasharray': '6 12',
  });
  ring.appendChild(outerSpiral);

  /* 四段弧 + 箭头 */
  const arcDefs: Array<{ from: number; to: number }> = [
    { from: 292, to: 338 },
    { from: 22, to: 68 },
    { from: 112, to: 158 },
    { from: 202, to: 248 },
  ];
  const arcPaths: SVGPathElement[] = [];
  const arcGlows: SVGPathElement[] = [];
  const arrowHeads: SVGGElement[] = [];
  for (const { from, to } of arcDefs) {
    const d = arcPath(from, to);
    const base = svgEl('path', { class: 'pg-cycle__arc', d });
    const glow = svgEl('path', {
      class: 'pg-cycle__arc-glow',
      d,
      'stroke-dasharray': '30 210',
      'stroke-dashoffset': 0,
    });
    const theta = to + 6;
    const tip = polar(theta);
    const head = svgEl('g', { class: 'pg-cycle__arrow' });
    head.setAttribute('transform', `translate(${tip.x} ${tip.y}) rotate(${theta + 90})`);
    head.appendChild(svgEl('path', { class: 'pg-cycle__flow', d: 'M 0 -10 L 16 0 L 0 10 Z' }));
    ring.appendChild(base);
    ring.appendChild(glow);
    ring.appendChild(head);
    arcPaths.push(base);
    arcGlows.push(glow);
    arrowHeads.push(head);
  }

  /* 沿环流动的光点：放在一个可整体旋转的 <g> 里 */
  const dotsGroup = svgEl('g', { class: 'pg-cycle__dots' });
  for (let index = 0; index < 4; index += 1) {
    const point = polar(-90 + index * 90 + 22);
    const dot = svgEl('circle', {
      class: 'pg-cycle__flow-dot',
      r: 9,
      cx: point.x,
      cy: point.y,
      fill: '#4285f4',
    });
    dotsGroup.appendChild(dot);
  }
  ring.appendChild(dotsGroup);

  /* 四个节点卡 */
  const nodeCards: SVGGElement[] = [];
  const nodeAngles = [-90, 0, 90, 180];
  CYCLE.nodes.forEach((node, index) => {
    const center = polar(nodeAngles[index]);
    const group = svgEl('g', { class: 'pg-cycle__node' });
    group.setAttribute(
      'transform',
      `translate(${(center.x - CARD_W / 2).toFixed(1)} ${(center.y - CARD_H / 2).toFixed(1)})`,
    );
    group.appendChild(
      svgEl('rect', {
        class: 'pg-cycle__node-card',
        x: 0,
        y: 0,
        width: CARD_W,
        height: CARD_H,
        rx: 20,
      }),
    );
    const title = svgEl('text', {
      class: 'pg-cycle__node-title',
      x: CARD_W / 2,
      y: CARD_H / 2 - 5,
      'text-anchor': 'middle',
    });
    title.textContent = node.title;
    const sub = svgEl('text', {
      class: 'pg-cycle__node-sub',
      x: CARD_W / 2,
      y: CARD_H / 2 + 25,
      'text-anchor': 'middle',
    });
    sub.textContent = node.sub;
    group.appendChild(title);
    group.appendChild(sub);
    ring.appendChild(group);
    nodeCards.push(group);
  });

  /* 圆心：循环箭头 + “越转越快” */
  const centerGroup = svgEl('g', { class: 'pg-cycle__center' });
  centerGroup.appendChild(svgEl('circle', { class: 'pg-cycle__center-disc', cx: CX, cy: CY, r: 38 }));
  const centerLoop = svgEl('g', { class: 'pg-cycle__center-spin' });
  centerLoop.appendChild(
    svgEl('path', { class: 'pg-cycle__center-loop', d: `M ${CX + 20} ${CY - 4} a 21 21 0 1 1 -7 -15` }),
  );
  centerLoop.appendChild(
    svgEl('path', { class: 'pg-cycle__center-loop', d: `M ${CX + 10} ${CY - 22} l 5 8 l -10 3 z` }),
  );
  centerGroup.appendChild(centerLoop);
  const centerCaption = svgEl('text', {
    class: 'pg-cycle__center-caption',
    x: CX,
    y: CY + 72,
    'text-anchor': 'middle',
  });
  centerCaption.textContent = CYCLE.ringCenterSub;
  centerGroup.appendChild(centerCaption);
  ring.appendChild(centerGroup);

  const ringWrap = add(h('div', 'pg-cycle__ringwrap'), ring);

  /* --- 版式 -------------------------------------------------------------- */
  add(page.body, points, key, footnote);
  add(page.aside, ringWrap);

  /* 光点永远平滑匀速旋转：独立于步骤时间线的常驻 tween，绝不被 capAmbient / settle 冻结 */
  let dotSpin: gsap.core.Tween | null = null;
  function ensureDotSpin(): void {
    if (!dotSpin) {
      dotSpin = gsap.to(dotsGroup, {
        rotation: '+=360',
        duration: 5,
        ease: 'none',
        repeat: -1,
        svgOrigin: `${CX} ${CY}`,
        paused: true,
      });
    }
    if (dotSpin.paused() || !dotSpin.isActive()) dotSpin.play();
  }

  /* --- 初始状态 ---------------------------------------------------------- */
  function reset(): void {
    page.resetHead();
    dotSpin?.kill();
    dotSpin = null;
    gsap.killTweensOf([
      ...pointCards,
      key,
      footnote,
      centerGroup,
      centerLoop,
      outerSpiral,
      ...nodeCards,
      ...arcPaths,
      ...arcGlows,
      ...arrowHeads,
      dotsGroup,
    ]);
    hide(pointCards, 26);
    hide([key, footnote], 20);
    gsap.set(centerGroup, { opacity: 0 });
    gsap.set(centerLoop, { rotation: 0, svgOrigin: `${CX} ${CY}` });
    gsap.set(outerSpiral, { opacity: 0, scale: 0.94, svgOrigin: `${CX} ${CY}` });
    gsap.set(nodeCards, { opacity: 0, scale: 0.86, svgOrigin: `${CX} ${CY}` });
    gsap.set(arcPaths, { opacity: 0 });
    gsap.set(arcGlows, { opacity: 0, strokeDashoffset: 0 });
    gsap.set(arrowHeads, { opacity: 0 });
    gsap.set(dotsGroup, { opacity: 0, rotation: 0, svgOrigin: `${CX} ${CY}` });
  }

  reset();

  /* --- 动画 -------------------------------------------------------------- */
  function reveal(i: number): gsap.core.Timeline {
    const tl = pageTimeline();
    if (i <= 0) {
      page.headIn(tl, 0);
      tl.add(staggerUp(pointCards, { y: 26, stagger: 0.13 }), 0.3);
      tl.fromTo(
        [key, footnote],
        { opacity: 0, y: 20, visibility: 'visible' },
        { opacity: 1, y: 0, duration: 0.6, ease: EASE.enter, stagger: 0.12, immediateRender: false },
        0.64,
      );
      tl.to(centerGroup, { opacity: 1, duration: 0.8, ease: EASE.enter }, 0.44);
      tl.to(centerLoop, { rotation: 300, svgOrigin: `${CX} ${CY}`, duration: 3.2, ease: EASE.move }, 0.54);
      return tl;
    }
    tl.to(arcPaths, { opacity: 1, duration: 0.6, ease: EASE.enter, stagger: 0.08 }, 0);
    tl.to(
      nodeCards,
      { opacity: 1, scale: 1, duration: 0.62, ease: 'back.out(1.5)', stagger: 0.11 },
      0.14,
    );
    tl.to(arrowHeads, { opacity: 1, duration: 0.4, ease: EASE.enter, stagger: 0.09 }, 0.46);
    tl.to(arcGlows, { opacity: 1, duration: 0.5, ease: EASE.enter, stagger: 0.07 }, 0.5);
    tl.to(
      arcGlows,
      { strokeDashoffset: -210, duration: 2.2, ease: 'none', repeat: 3, stagger: 0.18 },
      0.7,
    );
    /* 光点：出现即进入永不停歇的匀速旋转（常驻 tween 在播放到 0.5s 时启动） */
    tl.to(dotsGroup, { opacity: 1, duration: 0.5, ease: EASE.enter }, 0.5);
    tl.call(() => ensureDotSpin(), undefined, 0.5);
    tl.to(outerSpiral, { opacity: 1, duration: 0.8, ease: EASE.enter }, 1.8);
    tl.fromTo(
      outerSpiral,
      { scale: 0.94, svgOrigin: `${CX} ${CY}` },
      { scale: 1.06, duration: 4.6, ease: 'sine.inOut', svgOrigin: `${CX} ${CY}` },
      2.0,
    );
    return tl;
  }

  function settleReveal(i: number): void {
    page.settleHead();
    show(pointCards);
    show([key, footnote]);
    gsap.set(centerGroup, { opacity: 1 });
    gsap.set(centerLoop, { rotation: 300, svgOrigin: `${CX} ${CY}` });
    if (i <= 0) return;
    gsap.set([outerSpiral, dotsGroup], { opacity: 1 });
    gsap.set(nodeCards, { opacity: 1, scale: 1 });
    gsap.set(arcPaths, { opacity: 1 });
    gsap.set(arcGlows, { opacity: 1, strokeDashoffset: -210 });
    gsap.set(arrowHeads, { opacity: 1, scale: 1 });
    /* 深链 / 快进直达完成态也保持无限匀速旋转（不再冻结在固定角度） */
    ensureDotSpin();
  }

  return { el: page.el, reveal, settleReveal, reset, revealCount: 2 };
}
