/* ==========================================================================
   导言页（笔记 tab 内）：Skipper 词义解释
   --------------------------------------------------------------------------
   页面正中央只放词典释义卡 + 点睛句：居中大尺寸、极具呼吸感。
   reveal 分段：
     reveal(0) 直接完整呈现居中词义卡 + 点睛句
     reveal(1) 兼容旧调用（确保已呈现；不重播、不闪烁）
   ========================================================================== */
import { gsap } from 'gsap';
import { EASE, hide, pageTimeline, show } from './anim';
import { INTRO } from './content';
import { add, h } from './dom';

export interface IntroView {
  el: HTMLElement;
  reveal(i: number): gsap.core.Timeline;
  settleReveal(i: number): void;
  reset(): void;
  readonly revealCount: number;
}

export function createIntroPage(): IntroView {
  const el = h('section', 'pg-note pg-intro');
  const center = h('div', 'pg-intro__center');

  /* --- 词典释义卡（页面正中央） ------------------------------------------ */
  const word = add(
    h('div', 'pg-intro__word'),
    h('div', 'pg-intro__word-main pg-grad', INTRO.word),
    add(
      h('div', 'pg-intro__word-line'),
      h('span', 'pg-intro__phonetic', INTRO.phonetic),
      h('span', 'pg-intro__pos', INTRO.pos),
    ),
  );

  const senseItems = INTRO.senses.map((sense) =>
    add(
      h('li', 'pg-intro__sense'),
      h('span', 'pg-intro__sense-mark', sense.mark),
      h('span', 'pg-intro__sense-text', sense.text),
    ),
  );
  const senses = add(h('ul', 'pg-intro__senses'), ...senseItems);
  const card = add(h('div', 'pg-intro__card'), word, senses);

  const punch = add(
    h('div', 'pg-intro__punch'),
    h('div', 'pg-intro__punch-main', INTRO.punch),
  );

  center.append(card, punch);
  el.append(center);

  /* --- 初始状态 ---------------------------------------------------------- */
  function reset(): void {
    gsap.killTweensOf([card, ...senseItems, punch]);
    hide(card, 26);
    gsap.set(card, { scale: 0.985 });
    gsap.set(senseItems, { opacity: 0, y: 14, visibility: 'hidden' });
    hide(punch, 18);
  }

  reset();

  /* --- 动画 -------------------------------------------------------------- */
  function reveal(i: number): gsap.core.Timeline {
    const tl = pageTimeline();
    if (i <= 0) {
      reset();
      tl.fromTo(
        card,
        { opacity: 0, y: 26, scale: 0.985, visibility: 'visible' },
        { opacity: 1, y: 0, scale: 1, duration: 0.72, ease: EASE.enter, immediateRender: false },
        0,
      );
      tl.fromTo(
        senseItems,
        { opacity: 0, y: 14, visibility: 'visible' },
        {
          opacity: 1,
          y: 0,
          duration: 0.52,
          ease: EASE.enter,
          stagger: 0.1,
          immediateRender: false,
        },
        0.18,
      );
      tl.fromTo(
        punch,
        { opacity: 0, y: 18, visibility: 'visible' },
        { opacity: 1, y: 0, duration: 0.62, ease: EASE.enter, immediateRender: false },
        0.38,
      );
      return tl;
    }
    /* 兼容旧调用：不重置已经呈现的卡片，只把仍处于隐藏态的元素补齐 */
    if (card.style.visibility === 'hidden' || Number(gsap.getProperty(card, 'opacity')) < 0.5) {
      tl.to(
        card,
        { opacity: 1, y: 0, scale: 1, visibility: 'visible', duration: 0.6, ease: EASE.enter },
        0,
      );
      tl.to(
        senseItems,
        { opacity: 1, y: 0, visibility: 'visible', duration: 0.45, ease: EASE.enter, stagger: 0.08 },
        0.12,
      );
      tl.to(
        punch,
        { opacity: 1, y: 0, visibility: 'visible', duration: 0.55, ease: EASE.enter },
        0.28,
      );
    }
    return tl;
  }

  function settleReveal(_i: number): void {
    show(card);
    gsap.set(card, { opacity: 1, y: 0, scale: 1, visibility: 'visible' });
    show(senseItems);
    gsap.set(senseItems, { opacity: 1, y: 0, visibility: 'visible' });
    show(punch);
  }

  return { el, reveal, settleReveal, reset, revealCount: 2 };
}
