/* ==========================================================================
   Thanks（Skipper 界面中央内容区）
   --------------------------------------------------------------------------
   enter() 进场；exit() 退场（可选）。
   ========================================================================== */
import { gsap } from 'gsap';
import { brandLogo } from '../shell/icons';
import { EASE, hide, pageTimeline, show } from './anim';
import { THANKS } from './content';
import { add, h } from './dom';
import './thanks.css';

export interface ThanksView {
  el: HTMLElement;
  enter(): gsap.core.Timeline;
  settleEnter(): void;
  reset(): void;
  exit(): gsap.core.Timeline;
  settleExit(): void;
}

export function createThanks(): ThanksView {
  const el = h('section', 'pg-thanks');

  const logo = h('div', 'pg-thanks__logo');
  logo.innerHTML = brandLogo('pg-thanks__logo-svg');

  const title = h('h1', 'pg-thanks__title', THANKS.title);
  const hair = h('div', 'pg-thanks__hair');
  const sub = h('p', 'pg-thanks__sub', THANKS.sub);
  const members = h('div', 'pg-thanks__members', THANKS.members.join(' · '));

  const inner = add(h('div', 'pg-thanks__inner'), logo, title, hair, sub, members);
  add(el, inner);

  function reset(): void {
    gsap.killTweensOf([el, logo, title, hair, sub, members]);
    gsap.set(el, { opacity: 1, visibility: 'visible' });
    hide([logo, sub, members], 20);
    gsap.set(title, { opacity: 0, scale: 0.94, transformOrigin: 'center center' });
    gsap.set(hair, { scaleX: 0, transformOrigin: 'center center' });
  }

  reset();

  function enter(): gsap.core.Timeline {
    reset();
    const tl = pageTimeline();
    tl.to(logo, { opacity: 1, y: 0, visibility: 'visible', duration: 0.7, ease: EASE.enter }, 0);
    tl.to(title, { opacity: 1, scale: 1, duration: 0.9, ease: 'power3.out' }, 0.12);
    tl.to(hair, { scaleX: 1, duration: 0.8, ease: EASE.move }, 0.46);
    tl.to(sub, { opacity: 1, y: 0, visibility: 'visible', duration: 0.7, ease: EASE.enter }, 0.56);
    tl.to(members, { opacity: 1, y: 0, visibility: 'visible', duration: 0.7, ease: EASE.enter }, 0.7);
    return tl;
  }

  function settleEnter(): void {
    show([logo, sub, members]);
    gsap.set(title, { opacity: 1, scale: 1 });
    gsap.set(hair, { scaleX: 1 });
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

  return { el, enter, settleEnter, reset, exit, settleExit };
}
