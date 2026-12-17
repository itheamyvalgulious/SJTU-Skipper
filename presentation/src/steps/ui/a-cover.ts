/* ==========================================================================
   步骤 1 · cover：全屏封面（静态入场动画）
   ========================================================================== */
import { gsap } from 'gsap';
import type { Step, StepCtx } from '../../core/director';
import { getApp, getCover, resetCover } from '../shared/app';
import { clearForeignOverlays, setLayerMode } from '../shared/layers';
import { hideCursor } from './flow';
import { normalizeShell } from './scenes';

export function makeCoverStep(): Step {
  return {
    id: 'cover',
    title: '封面',
    enter(ctx: StepCtx): Promise<void> {
      const app = getApp(ctx);
      clearForeignOverlays(ctx);
      setLayerMode(ctx, 'ui');
      normalizeShell(app);
      gsap.set(app.veil, { opacity: 0, visibility: 'hidden' });
      gsap.set(app.wrap, { opacity: 0, visibility: 'hidden' });
      hideCursor(ctx);

      const cover = resetCover(ctx);
      gsap.set(cover.el, { opacity: 1, visibility: 'visible' });
      gsap.set(app.coverWrap, { opacity: 1, visibility: 'visible' });
      ctx.tl.raw.add(cover.intro());
      return ctx.tl.play();
    },
    settle(ctx: StepCtx): void {
      const app = getApp(ctx);
      clearForeignOverlays(ctx);
      setLayerMode(ctx, 'ui');
      normalizeShell(app);
      gsap.set(app.veil, { opacity: 0, visibility: 'hidden' });
      gsap.set(app.wrap, { opacity: 0, visibility: 'hidden' });
      hideCursor(ctx);
      const cover = getCover(ctx);
      gsap.set(cover.el, { opacity: 1, visibility: 'visible' });
      cover.settleIntro();
      gsap.set(app.coverWrap, { opacity: 1, visibility: 'visible' });
      ctx.overlay.replaceChildren();
    },
    exit(): void {
      // 下一步（ui-intro）负责退场与清理。
    },
  };
}
