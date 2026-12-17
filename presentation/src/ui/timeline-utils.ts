/* ==========================================================================
   UI 时间线组合工具
   --------------------------------------------------------------------------
   各视图的动画工厂返回的是 **paused** gsap timeline（不会自动播放）。
   gsap 的嵌套 timeline 会保留自身的 paused 状态：直接 `parent.add(child)`
   后子时间线不会前进。需要组合时用 `attachTimeline(parent, child)`，
   它会先解除 child 的 paused 状态，再挂到 parent 上。

   也可以直接 `await view.someAnimation().play()` 单独播放。
   ========================================================================== */
import { gsap } from 'gsap';

export type SkTimeline = ReturnType<typeof gsap.timeline>;
export type TimelinePosition = number | string;

/** 把未播放的 UI timeline 挂到另一个 timeline（自动解除 paused）。 */
export function attachTimeline(
  parent: SkTimeline,
  child: SkTimeline,
  position?: TimelinePosition,
): SkTimeline {
  if (position === undefined) parent.add(child);
  else parent.add(child, position);
  child.paused(false);
  return parent;
}

/** 同时播放多个 UI timeline（用于并行的视图动画）。 */
export function playTimelines(...timelines: SkTimeline[]): Promise<unknown[]> {
  return Promise.all(timelines.map((timeline) => timeline.play()));
}
