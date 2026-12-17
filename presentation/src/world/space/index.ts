/**
 * world/space — the final Earth-from-space beat.
 *
 * ```ts
 * const space = createSpace({ camera, container: uiEl });
 * scene.add(space.object3D);
 * const tokens = space.createLabel(3.9, "累计 Token（约）", { unit: "亿", decimals: 1 });
 * await space.flyIn();              // close-up over Shanghai → wide shot
 * // per frame
 * space.update(dt, t);
 * ```
 */

export { createSpace } from "./createSpace";
export type { Space, SpaceOptions, SpacePreset } from "./createSpace";
export { createEarth } from "./earth";
export type { EarthHandle, EarthOptions } from "./earth";
export { createStarfield } from "./starfield";
export type { Starfield, StarfieldOptions } from "./starfield";
export { createSpaceLabel } from "./spaceLabel";
export type { SpaceLabel, SpaceLabelOptions } from "./spaceLabel";
export { geoToVector3, loadLandDots } from "./landDots";
export type { LandDots, LandDotsOptions } from "./landDots";
