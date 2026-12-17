/**
 * fx-particles — the classroom → title particle dissolve.
 *
 * Quick start (see README.md):
 *
 * ```ts
 * const samples = sampleObject3D(classroomGroup, 28000);
 * const morph = createParticleMorph({
 *   source: samples,
 *   text: "核心功能",
 *   camera,
 * });
 * scene.add(morph.object3D);
 *
 * // per frame while the transition runs
 * classroom.setWireframeTransition(w); // 0 = normal solid, 0.25 = full blue wireframe, 0.85 = faded out
 * morph.setProgress(p);                // 0 = classroom surface, 0.4 = vortex, 1 = title
 * morph.setOpacity(1);
 * morph.update(dt, elapsed);
 * ```
 */

export { createParticleMorph } from "./ParticleMorph";
export type { ParticleMorph, ParticleMorphOptions } from "./ParticleMorph";
export { sampleObject3D } from "./sampleObject3D";
export type { SurfaceSampleOptions, SurfaceSamples } from "./sampleObject3D";
export {
  DEFAULT_FONT_STACK,
  DEFAULT_TITLE_WEIGHT,
  prepareTitleFont,
  renderTextMask,
  sampleTextPoints,
} from "./textMask";
export type { TextMaskCanvas, TextMaskMetrics, TextSampleResult, TextSamplingOptions } from "./textMask";
