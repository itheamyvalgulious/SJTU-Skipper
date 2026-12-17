/* ==========================================================================
   需求页（笔记 tab 内）：世界需要一个 SJTU-Skipper
   --------------------------------------------------------------------------
   版式：左 zone = 120 分钟堆叠条（条内只放分钟，名称/占比在条外）+ 密度括号 + 结论行
         右 zone = 三张「学生心声」引语卡（竖排）
   reveal：
     reveal(0) / revealAll() 一次性紧凑错峰呈现：课堂构成条 + 三张心声卡 + 结论
     reveal(1) 兼容旧调用：只补播心声卡 + 结论
     settleReveal() 始终显示全部内容
   ========================================================================== */
import { gsap } from 'gsap';
import { EASE, hide, pageTimeline, show } from './anim';
import { CLASS_COMPOSITION, NEED } from './content';
import { add, h } from './dom';
import { createNotePage } from './note-page';

export interface NeedView {
  el: HTMLElement;
  reveal(i: number): gsap.core.Timeline;
  revealAll(): gsap.core.Timeline;
  settleReveal(i: number): void;
  reset(): void;
  readonly revealCount: number;
}

export function createNeedPage(): NeedView {
  const page = createNotePage({
    badge: NEED.badge,
    path: NEED.path,
    title: NEED.title,
    lead: NEED.lead,
    page: NEED.page,
  });

  /* --- 堆叠条（条内不放文字，标注全部在条外） ---------------------------- */
  const segments: HTMLElement[] = [];
  const bar = h('div', 'pg-need__bar');
  for (const seg of CLASS_COMPOSITION) {
    const node = h('div', `pg-need__seg pg-need__seg--${seg.density}`);
    node.dataset.seg = seg.id;
    segments.push(node);
    bar.appendChild(node);
  }

  /* 条外标注：名称 + 占比 · 分钟（列宽与分段等比例） */
  const labels = h('div', 'pg-need__labels');
  const labelItems = CLASS_COMPOSITION.map((seg) => {
    const item = add(
      h('div', `pg-need__label pg-need__label--${seg.density}`),
      h('span', 'pg-need__label-name', seg.label),
      h('span', 'pg-need__label-sub', `${Math.round(seg.share * 100)}% · ${seg.minutes} min`),
    );
    item.style.flex = `0 0 ${seg.share * 100}%`;
    labels.appendChild(item);
    return item;
  });

  /* 低密度括号（前 85%）+ 高密度括号（最后 15%）；标注单独一行、左右对齐容器边缘，
     不放在窄括号里（15% 宽度的括号会把“核心信息 · 18 min”挤到容器外） */
  const lowBracket = h('div', 'pg-need__bracket pg-need__bracket--low');
  lowBracket.style.left = '0%';
  lowBracket.style.width = '85%';
  const highBracket = h('div', 'pg-need__bracket pg-need__bracket--high');
  highBracket.style.left = '85%';
  highBracket.style.width = '15%';
  const bracketCaptions = add(
    h('div', 'pg-need__bracket-row'),
    h('span', 'pg-need__bracket-cap', NEED.bracketLow),
    h('span', 'pg-need__bracket-cap pg-need__bracket-cap--high', NEED.bracketHigh),
  );
  const brackets = add(h('div', 'pg-need__brackets'), lowBracket, highBracket, bracketCaptions);

  const chart = add(
    h('div', 'pg-need__chart'),
    add(
      h('div', 'pg-need__chart-head'),
      h('span', 'pg-need__chart-title', NEED.chartTitle),
      h('span', 'pg-need__chart-unit', NEED.chartUnit),
    ),
    bar,
    labels,
    brackets,
  );

  /* --- 结论 -------------------------------------------------------------- */
  const conclusion = add(
    h('div', 'pg-need__conclusion'),
    h('span', 'pg-need__conclusion-text', NEED.conclusion),
    h('span', 'pg-need__conclusion-src', NEED.conclusionSource),
  );

  add(page.body, chart, conclusion);

  /* --- 学生心声（右 zone） ------------------------------------------------ */
  const voiceCards = NEED.voices.map((voice) =>
    add(
      h('div', 'pg-need__voice'),
      h('span', 'pg-need__voice-tag', voice.tag),
      h('p', 'pg-need__voice-text', voice.text),
    ),
  );
  add(page.aside, add(h('div', 'pg-need__voices'), ...voiceCards));

  /* --- 初始状态 ---------------------------------------------------------- */
  function reset(): void {
    page.resetHead();
    gsap.killTweensOf([...segments, ...labelItems, lowBracket, highBracket, ...voiceCards, conclusion]);
    gsap.set(segments, { width: '0%' });
    hide(labelItems, 16);
    gsap.set([lowBracket, highBracket], { opacity: 0, scaleX: 0.6, transformOrigin: 'left center', visibility: 'hidden' });
    hide(voiceCards, 30);
    hide(conclusion, 20);
  }

  reset();

  /* --- 动画 -------------------------------------------------------------- */
  function revealAll(): gsap.core.Timeline {
    reset();
    const tl = pageTimeline();
    page.headIn(tl, 0);
    segments.forEach((seg, index) => {
      const share = CLASS_COMPOSITION[index].share;
      tl.to(seg, { width: `${share * 100}%`, duration: 0.62, ease: 'power2.out' }, 0.3 + index * 0.16);
    });
    tl.add(
      gsap.fromTo(
        labelItems,
        { opacity: 0, y: 16, visibility: 'visible' },
        { opacity: 1, y: 0, duration: 0.46, ease: EASE.enter, stagger: 0.07, immediateRender: false },
      ),
      0.46,
    );
    tl.to(
      [lowBracket, highBracket],
      { opacity: 1, scaleX: 1, visibility: 'visible', duration: 0.54, ease: EASE.enter, stagger: 0.12 },
      0.86,
    );
    tl.add(
      gsap.fromTo(
        voiceCards,
        { opacity: 0, y: 26, visibility: 'visible' },
        { opacity: 1, y: 0, duration: 0.52, ease: EASE.enter, stagger: 0.1, immediateRender: false },
      ),
      0.66,
    );
    tl.add(
      gsap.fromTo(
        conclusion,
        { opacity: 0, y: 18, visibility: 'visible' },
        { opacity: 1, y: 0, duration: 0.52, ease: EASE.enter, immediateRender: false },
      ),
      0.98,
    );
    return tl;
  }

  function reveal(i: number): gsap.core.Timeline {
    if (i <= 0) return revealAll();
    const tl = pageTimeline();
    tl.add(
      gsap.fromTo(
        voiceCards,
        { opacity: 0, y: 30, visibility: 'visible' },
        { opacity: 1, y: 0, duration: 0.62, ease: EASE.enter, stagger: 0.13, immediateRender: false },
      ),
      0,
    );
    tl.add(
      gsap.fromTo(
        conclusion,
        { opacity: 0, y: 20, visibility: 'visible' },
        { opacity: 1, y: 0, duration: 0.6, ease: EASE.enter, immediateRender: false },
      ),
      0.42,
    );
    return tl;
  }

  function settleReveal(_i: number): void {
    page.settleHead();
    segments.forEach((seg, index) => {
      gsap.set(seg, { width: `${CLASS_COMPOSITION[index].share * 100}%` });
    });
    show(labelItems);
    gsap.set([lowBracket, highBracket], { opacity: 1, scaleX: 1, visibility: 'visible' });
    show(voiceCards);
    show(conclusion);
  }

  return { el: page.el, reveal, revealAll, settleReveal, reset, revealCount: 1 };
}
