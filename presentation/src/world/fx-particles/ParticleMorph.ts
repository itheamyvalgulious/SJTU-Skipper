/**
 * ParticleMorph.ts
 * ---------------------------------------------------------------------------
 * "The classroom dissolves into information particles, which then assemble
 * into a glowing holographic title floating in deep space."
 *
 * Everything lives in ONE module and renders without any post-processing:
 *
 *  - the title is a single instanced draw call whose particles morph through
 *    three phases: (p 0–0.22) emerge in place as pale-blue glowing stardust
 *    from the classroom surface while the room turns into a translucent blue
 *    wireframe, (p 0.22–0.58) peel off in a coherent vortex into deep space,
 *    (p 0.58–1) condense into the camera-space 3D ice-blue title target;
 *  - the title has real Z thickness (`textDepth`, default 0.42 m): an ice-blue
 *    core layer plus a deeper, larger, dimmer backlight layer, and the whole
 *    block slowly sways in 3D — the camera (and the sway) makes it read as a
 *    volume instead of a flat decal;
 *  - each particle is a gaussian core + wide pale-blue halo, additively
 *    blended, so the glyph interior fills in and the outline gets an optical
 *    glow (no bloom pass);
 *  - a restrained sci-fi set sits behind it: a deep-navy radial backdrop,
 *    three parallax layers of star dust / drifting motes / defocused bokeh,
 *    a faint perspective grid horizon and two thin energy rings — all fading
 *    in as the particles converge.
 */

import * as THREE from "three";
import { DEFAULT_FONT_STACK, DEFAULT_TITLE_WEIGHT, mulberry32, prepareTitleFont, sampleTextPoints } from "./textMask";

export interface ParticleMorphSpaceOptions {
  /** deep-space backdrop (default true) */
  backdrop?: boolean;
  /** far star motes (default 1800 — sparse & refined) */
  stars?: number;
  /** mid-ground drifting dust (default 500) */
  dust?: number;
  /** near defocused bokeh sprites (default 48) */
  bokeh?: number;
  /** faint perspective grid horizon (default true) */
  grid?: boolean;
  /** thin concentric energy rings behind the title (default true) */
  rings?: boolean;
}

export interface ParticleMorphOptions {
  /** particle budget (default 28000 — sparse, distinct sci-fi grains; hard-capped by maxParticles) */
  count?: number;
  /** world-space source samples (from sampleObject3D or the classroom module) */
  source: { positions: Float32Array; colors?: Float32Array };
  /** title text */
  text: string;
  /** CSS font stack ("bold" is applied automatically) */
  font?: string;
  /** font weight for the glyph raster (default 900 — Noto Sans CJK Black) */
  fontWeight?: number | string;
  /** camera the title should face */
  camera: THREE.PerspectiveCamera;
  /** title plane distance from the camera (m). Default: derived from source size. */
  distance?: number;
  /** title width as a fraction of the viewport width (default 0.6) */
  textWidthFraction?: number;
  /** fraction of particles allocated to glyphs; the rest becomes star dust (default 0.8) */
  textFraction?: number;
  /** chaos cloud radius relative to source bounding radius (default 1.05) */
  chaosSpread?: number;
  /** base particle diameter in NDC-height units per meter at 1 m (default 0.088, tuned for 28k) */
  size?: number;
  /** minimum particle diameter in NDC units (default 0.0032) */
  minSize?: number;
  /** maximum particle diameter in NDC units (default 0.020) */
  maxSize?: number;
  /**
   * Glyph CORE tint pair [body, outline] (default #E2F3FF / #B8E0FF).
   * The halo colour comes from `glow` — passing a near-white tint only cools
   * the core, the glow stays pale blue.
   */
  tint?: [THREE.ColorRepresentation, THREE.ColorRepresentation];
  /**
   * Halo / glow palette [inner, outer] (default #66B8FF / #2E8BFF).
   * The backlight layer uses the outer colour, the rim glow uses the inner.
   */
  glow?: [THREE.ColorRepresentation, THREE.ColorRepresentation];
  /** physical depth of the title volume in metres (default 0.42) */
  textDepth?: number;
  /** sci-fi space layers behind the particles (default true) */
  space?: boolean | ParticleMorphSpaceOptions;
  seed?: number;
  /** hard budget cap, default 120000 */
  maxParticles?: number;
  /** speed (in screen units) above which particles get a short motion streak */
  trailGate?: number;
  /** near-camera fade start distance in metres (default 0.25) */
  nearStart?: number;
  /** near-camera fade end distance in metres (default 0.85) */
  nearEnd?: number;
}

export interface ParticleMorph {
  object3D: THREE.Object3D;
  /**
   * 0 = source shape (pale-blue particles emerge in place over 0–0.22),
   * 0.22–0.58 = vortex dispersal, 0.58–1 = condense into the 3D title.
   */
  setProgress(p: number): void;
  /** global alpha multiplier for the hand-off fade (default 1) */
  setOpacity(v: number): void;
  update(dt: number, t: number): void;
  dispose(): void;
  readonly particleCount: number;
  readonly textParticleCount: number;
  readonly progress: number;
}

/* ================================================================ shaders */

const PARTICLE_VERT = /* glsl */ `
precision highp float;

attribute vec3 iSrc;
attribute vec3 iSrcColor;
attribute vec3 iChaos;
attribute vec3 iTargetCam;
attribute vec3 iTint;
attribute vec3 iHalo;
attribute vec4 iSeed;
attribute float iDelay;
attribute float iKind;   // 0 = title particle, 1 = surrounding dust
attribute float iShape;  // 0 = dot, 1 = small square mote, 2 = short dash
attribute float iScale;
attribute float iGlow;   // 1 = glyph outline sample
attribute float iAlpha;

uniform mat4 uCamWorld;
uniform float uTextScale;
uniform float uProgress;
uniform float uTime;
uniform float uSize;
uniform float uMinSize;
uniform float uMaxSize;
uniform float uNearStart;
uniform float uNearEnd;
uniform float uNoiseAmp;
uniform float uNoiseFreq;
uniform float uSwirl;
uniform float uStretch;
uniform float uTrailGate;
uniform float uOpacity;
uniform vec3 uCenter;
uniform vec3 uTitleCenter;   // camera-space pivot of the title plane
uniform float uTitleYaw;
uniform float uTitlePitch;
uniform float uTitlePhase;

varying vec3 vColor;
varying vec3 vHalo;
varying float vAlpha;
varying vec2 vQuad;
varying float vShape;

vec3 flowField(vec3 p, float t) {
  return vec3(
    sin(p.y + t * 1.30) * cos(p.z * 0.73 - t * 0.90),
    sin(p.z + t * 1.10) * cos(p.x * 0.91 + t * 0.70),
    sin(p.x + t * 0.80) * cos(p.y * 0.83 - t * 1.20)
  );
}

vec2 rotate2(vec2 v, float a) {
  float c = cos(a);
  float s = sin(a);
  return vec2(c * v.x - s * v.y, s * v.x + c * v.y);
}

vec3 rotateY3(vec3 v, float a) {
  float c = cos(a);
  float s = sin(a);
  return vec3(c * v.x + s * v.z, v.y, -s * v.x + c * v.z);
}

vec3 rotateX3(vec3 v, float a) {
  float c = cos(a);
  float s = sin(a);
  return vec3(v.x, c * v.y - s * v.z, s * v.y + c * v.z);
}

void main() {
  float p = clamp(uProgress, 0.0, 1.0);
  // spatial wave delay (0 = near the front screen, 1 = rear rows / far side)
  float d = iDelay;

  // --- concise, direct two-stage timing -----------------------------------
  //   p 0.00 – 0.24 : emerge in place on the translucent blue wireframe surface
  //   p 0.18 – 1.00 : fly directly along a clean, smooth arc into the 3D title
  float emergeStart = d * 0.14;
  float emerge = smoothstep(emergeStart, emergeStart + 0.045, p);
  float detach = smoothstep(emergeStart + 0.01, emergeStart + 0.08, p);
  // smooth per-particle direct flight into the target glyph (no chaotic middle swirl)
  float flight = smoothstep(0.16 + d * 0.14, 0.86 + d * 0.13, p);
  float g2 = flight;

  // title target: camera-space 3D volume with gentle, continuous holographic sway
  vec3 tgt = vec3(0.0);
  if (flight > 0.001) {
    vec3 tcam = vec3(iTargetCam.xy * uTextScale, iTargetCam.z);
    vec3 rel = tcam - uTitleCenter;
    rel = rotateY3(rel, uTitleYaw);
    rel = rotateX3(rel, uTitlePitch);
    tcam = rel + uTitleCenter;
    tcam.y += sin(uTime * 0.42 + uTitlePhase) * 0.022 * smoothstep(0.5, 1.0, flight);
    tgt = (uCamWorld * vec4(tcam, 1.0)).xyz;
  }

  // subtle surface lift before direct flight
  vec3 srcRel = iSrc - uCenter;
  vec3 srcDir = normalize(srcRel + vec3(1e-4, 1e-4, 1e-4));
  vec3 pop = (iSeed.xyz - 0.5) * 0.024 + srcDir * 0.014 + vec3(0.0, 0.036, 0.0);
  vec3 srcPos = iSrc + pop * detach * (1.0 - flight);

  // clean direct quadratic Bezier arc from classroom surface straight to glyph target
  vec3 mid = mix(srcPos, tgt, 0.5);
  vec3 arcLift = vec3(
    (iSeed.x - 0.5) * 0.55,
    0.35 + iSeed.y * 0.45,
    (iSeed.z - 0.5) * 0.45
  );
  vec3 ctrl = mid + arcLift;
  float inv = 1.0 - flight;
  vec3 pos = inv * inv * srcPos + 2.0 * inv * flight * ctrl + flight * flight * tgt;

  // organic continuous slow random drift & breathing once formed (smooth, never twitches)
  float formed = smoothstep(0.65, 1.0, flight);
  if (formed > 0.001) {
    float f1 = 0.48 + iSeed.w * 0.42;
    float f2 = 0.39 + iSeed.x * 0.36;
    float f3 = 0.44 + iSeed.y * 0.38;
    vec3 drift = vec3(
      sin(uTime * f1 + iSeed.x * 6.2831) + 0.45 * cos(uTime * f2 * 0.7 + iSeed.z * 6.2831),
      cos(uTime * f2 + iSeed.y * 6.2831) + 0.45 * sin(uTime * f3 * 0.8 + iSeed.x * 6.2831),
      sin(uTime * f3 + iSeed.z * 6.2831)
    );
    // title grains gently breathe in place (~1.8 cm); ambient star dust wanders further
    float breathAmp = mix(0.017, 0.075, iKind);
    pos += drift * breathAmp * formed;
  }

  // velocity tangent along the direct Bezier curve (for crisp subtle motion streak)
  vec3 velW = 2.0 * inv * (ctrl - srcPos) + 2.0 * flight * (tgt - ctrl);
  velW *= flight * (1.0 - flight) * 2.2;
  vec3 velV = (viewMatrix * vec4(velW, 0.0)).xyz;
  float speed = length(velV);

  vec4 mv = viewMatrix * vec4(pos, 1.0);
  vec4 clip = projectionMatrix * mv;

  float aspect = projectionMatrix[1][1] / max(projectionMatrix[0][0], 1e-5);
  float viewZ = max(-mv.z, 0.05);
  float glowSize = mix(1.0, 1.12, iGlow);
  // depth-of-field style size cap: the max diameter only applies at the title
  // distance; particles swinging close to the lens stay small (and then fade)
  // instead of flooding the screen with giant blobs
  float capTaper = mix(0.26, 1.0, smoothstep(1.6, 9.5, -mv.z));
  // full size when formed into the title; crisp small grains while emerging
  // on the wireframe surface; a touch finer while streaming through the vortex
  float flightFade = smoothstep(0.18, 0.34, p) * (1.0 - smoothstep(0.58, 0.92, p));
  float surfaceFade = 1.0 - smoothstep(0.16, 0.44, p);
  float phaseScale = mix(1.0, 0.78, flightFade) * mix(1.0, 0.46, surfaceFade);
  float size = clamp(uSize * iScale * glowSize / viewZ, uMinSize, uMaxSize * capTaper) * phaseScale;
  // near-camera particles fade away instead of turning into giant blobs
  // (default 0.25–0.85 m so foreground desks / students stay visible)
  float nearFade = smoothstep(uNearStart, uNearEnd, -mv.z);

  vec2 q = position.xy;
  vec2 offset = q * size;
  // only fast particles need a streak (atan + rotation skipped otherwise —
  // round gaussian dots are rotation-invariant and most frames stay below gate)
  if (speed > uTrailGate) {
    float trail = smoothstep(uTrailGate, uTrailGate * 2.4, speed);
    float stretch = 1.0 + trail * min(speed * uStretch, 2.2);
    float angle = atan(velV.y, velV.x + 1e-4);
    offset = rotate2(vec2(q.x * stretch, q.y), angle) * size;
  }
  clip.xy += vec2(offset.x / aspect, offset.y) * clip.w;
  gl_Position = clip;

  // colour: clear pale-blue holographic stardust from birth (only a hint of
  // the sampled classroom hue) → ice-blue core once condensed into the title.
  // The early energy factor keeps overlapping grains from clipping to white.
  float colorMix = smoothstep(0.16, 0.56, p);
  vec3 coolSource = mix(iSrcColor, vec3(0.60, 0.84, 1.0), 0.72);
  coolSource = mix(coolSource, vec3(0.80, 0.93, 1.0), 0.35 * iGlow);
  float sourceLift = mix(0.86, 1.0, smoothstep(0.06, 0.34, p));
  vec3 sourceColor = coolSource * sourceLift + vec3(0.025, 0.05, 0.075);
  vec3 core = mix(sourceColor, iTint, colorMix);
  core *= mix(1.0, 0.5, iKind);
  // terminal luminosity lift so 28k particles still read plump & bright
  core *= mix(1.0, 1.18, g2);
  // travelling shimmer across the formed title
  float shimmer = 1.0 + 0.10 * sin(uTime * 0.9 - iTargetCam.x * 0.9 + iSeed.x * 6.28) * g2;

  vColor = core * shimmer;
  // pale-blue halo from the start, handing over to the ice-blue title halo
  vec3 sourceHalo = vec3(0.42, 0.68, 1.0) * (0.75 + 0.15 * iGlow);
  vHalo = mix(sourceHalo, iHalo, colorMix) * mix(1.0, 0.5, iKind);
  float flick = 0.88 + 0.12 * sin(uTime * (1.1 + iSeed.z * 2.4) + iSeed.x * 31.0);
  float sourceEnergy = mix(0.62, 1.0, smoothstep(0.06, 0.42, p));
  vAlpha = uOpacity * flick * iAlpha * nearFade * emerge * sourceEnergy;
  vShape = iShape;
  vQuad = q;
}
`;

const PARTICLE_FRAG = /* glsl */ `
precision highp float;

uniform float uGlowGain;

varying vec3 vColor;
varying vec3 vHalo;
varying float vAlpha;
varying vec2 vQuad;
varying float vShape;

void main() {
  vec2 q = vQuad;
  float r = length(q) * 2.0;

  float core;
  float halo;
  if (vShape < 0.5) {
    // gaussian light-dust dot: hot core + wide pale-blue halo (skip the halo
    // exp entirely while uGlowGain = 0 during the surface-shatter phase)
    core = exp(-r * r * 4.6);
    halo = uGlowGain > 0.001 ? exp(-r * r * 1.30) * 0.42 : 0.0;
  } else if (vShape < 1.5) {
    // tiny square mote
    vec2 d = abs(q) * 2.0;
    core = smoothstep(1.0, 0.60, max(d.x, d.y));
    halo = uGlowGain > 0.001 ? smoothstep(1.15, 0.30, max(d.x, d.y)) * 0.30 : 0.0;
  } else {
    // short dash across the motion direction
    vec2 d = abs(q) * 2.0;
    core = smoothstep(1.0, 0.55, d.y) * smoothstep(1.05, 0.85, d.x);
    halo = uGlowGain > 0.001 ? smoothstep(1.0, 0.4, d.y) * 0.26 : 0.0;
  }

  vec3 col = mix(vHalo, vColor, smoothstep(0.75, 0.05, r));
  float a = core * 0.92 + halo * uGlowGain;
  gl_FragColor = vec4(col, a * vAlpha);
  #include <colorspace_fragment>
}
`;

const BACKDROP_VERT = /* glsl */ `
precision highp float;
varying vec2 vUv;
void main() {
  vUv = uv;
  gl_Position = vec4(position.xy, 1.0, 1.0);
}
`;

const BACKDROP_FRAG = /* glsl */ `
precision highp float;
uniform vec3 uEdge;
uniform vec3 uCore;
uniform float uReveal;
uniform float uOpacity;
uniform float uTime;
uniform float uAspect;
varying vec2 vUv;

float hash(vec2 p) {
  return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453);
}

void main() {
  vec2 c = (vUv - 0.5) * vec2(uAspect, 1.0);
  float r = length(c);
  float glow = pow(clamp(1.0 - r / 0.85, 0.0, 1.0), 2.4);
  vec3 col = mix(uEdge, uCore, glow * 0.92);

  // extremely faint nebula drift (single cheap hash, no multi-tap noise)
  vec2 np = vUv * vec2(3.4, 1.9) * uAspect + vec2(uTime * 0.005, -uTime * 0.0035);
  float n = hash(floor(np)) * 0.6 + hash(floor(np * 2.3) + 7.1) * 0.4;
  col += uCore * (n - 0.5) * 0.10;
  col *= 1.0 - smoothstep(0.55, 1.15, r) * 0.35;

  // 8-bit dithering so the dark gradient never bands on projectors
  col += (hash(gl_FragCoord.xy) - 0.5) * (1.2 / 255.0);

  gl_FragColor = vec4(col, uReveal * uOpacity);
  #include <colorspace_fragment>
}
`;

const MOTE_VERT = /* glsl */ `
precision highp float;
attribute vec3 iPos;
attribute vec3 iColor;
attribute vec3 iDrift;
attribute vec2 iMeta; // x = size (NDC), y = phase

uniform float uTime;
uniform float uOpacity;
uniform float uReveal;
uniform float uSizeMul;

varying vec3 vColor;
varying float vAlpha;
varying vec2 vQuad;

void main() {
  vec3 p = iPos + iDrift * vec3(
    sin(uTime * 0.07 + iMeta.y * 6.2831),
    0.6 * cos(uTime * 0.05 + iMeta.y * 5.1),
    cos(uTime * 0.06 + iMeta.y * 4.3)
  );
  vec4 mv = viewMatrix * modelMatrix * vec4(p, 1.0);
  vec4 clip = projectionMatrix * mv;
  float aspect = projectionMatrix[1][1] / max(projectionMatrix[0][0], 1e-5);
  float size = uSizeMul * iMeta.x;
  vec2 q = position.xy;
  clip.xy += vec2(q.x * size / aspect, q.y * size) * clip.w;
  gl_Position = clip;

  float flick = 0.72 + 0.28 * sin(uTime * (0.4 + iMeta.y * 1.2) + iMeta.y * 37.0);
  vColor = iColor;
  vAlpha = uOpacity * uReveal * flick;
  vQuad = q;
}
`;

const MOTE_FRAG = /* glsl */ `
precision highp float;
uniform float uShape; // 0 = point star, 1 = defocused bokeh disc
varying vec3 vColor;
varying float vAlpha;
varying vec2 vQuad;

void main() {
  float rr = length(vQuad) * 2.0;
  float a;
  if (uShape < 0.5) {
    a = exp(-rr * rr * 3.4) + exp(-rr * rr * 1.1) * 0.18;
  } else {
    a = smoothstep(1.0, 0.80, rr) * 0.5 + exp(-rr * rr * 2.0) * 0.5;
    a += smoothstep(0.035, 0.0, abs(rr - 0.86)) * 0.18;
  }
  gl_FragColor = vec4(vColor, a * vAlpha);
  #include <colorspace_fragment>
}
`;

const GRID_VERT = /* glsl */ `
precision highp float;
varying vec3 vWorld;
void main() {
  vec4 wp = modelMatrix * vec4(position, 1.0);
  vWorld = wp.xyz;
  gl_Position = projectionMatrix * viewMatrix * wp;
}
`;

const GRID_FRAG = /* glsl */ `
precision highp float;
uniform vec3 uColor;
uniform float uOpacity;
uniform float uReveal;
uniform vec3 uCamPos;
varying vec3 vWorld;

void main() {
  vec2 p = vWorld.xz;
  vec2 g = abs(fract(p) - 0.5);
  float minor = 1.0 - smoothstep(0.455, 0.5, max(g.x, g.y));
  vec2 g10 = abs(fract(p / 10.0) - 0.5);
  float major = 1.0 - smoothstep(0.47, 0.5, max(g10.x, g10.y));

  float dist = length(vWorld - uCamPos);
  float nearFade = smoothstep(0.9, 4.0, dist);
  float a = (minor * exp(-dist * 0.16) * 0.6 + major * exp(-dist * 0.105)) * nearFade;
  a *= uOpacity * uReveal * 0.16;
  gl_FragColor = vec4(uColor, a);
  #include <colorspace_fragment>
}
`;

const RING_VERT = /* glsl */ `
precision highp float;
varying vec2 vLocal;
void main() {
  vLocal = position.xy; // ring band lives in the mesh's local xy plane
  gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
}
`;

const RING_FRAG = /* glsl */ `
precision highp float;
uniform vec3 uColor;
uniform float uOpacity;
uniform float uReveal;
uniform float uTime;
uniform float uDashes;
uniform float uSpin;
uniform float uStrength;
uniform float uInner;
uniform float uOuter;
varying vec2 vLocal;

void main() {
  float rr = length(vLocal);
  // 0..1 across the thin ring band → soft core + faint halo, no full-quad fill
  float t = clamp((rr - uInner) / max(uOuter - uInner, 1e-4), 0.0, 1.0);
  float core = 1.0 - abs(t - 0.5) * 2.0;
  core *= core;
  float glowBand = exp(-pow((t - 0.5) / 0.34, 2.0)) * 0.28;

  float ang = atan(vLocal.y, vLocal.x);
  float dash = 0.78 + 0.22 * smoothstep(-0.3, 0.5, sin(ang * uDashes + uTime * uSpin));

  float a = (core + glowBand) * dash * uOpacity * uReveal * uStrength;
  gl_FragColor = vec4(uColor, a);
  #include <colorspace_fragment>
}
`;

const TITLE_WEIGHT_DEFAULT = DEFAULT_TITLE_WEIGHT;
const DEFAULT_TINTS: [THREE.ColorRepresentation, THREE.ColorRepresentation] = ["#E2F3FF", "#B8E0FF"];
const DEFAULT_GLOW: [THREE.ColorRepresentation, THREE.ColorRepresentation] = ["#66B8FF", "#2E8BFF"];
const CORE_COOL = new THREE.Color("#DDF0FF");

/* ================================================================ helpers */

interface InstancedLayerHandle {
  mesh: THREE.Mesh;
  geometry: THREE.InstancedBufferGeometry;
  material: THREE.ShaderMaterial;
  basePosition: THREE.Vector3;
  follow: number;
}

function finite(value: number, fallback: number): number {
  return Number.isFinite(value) ? value : fallback;
}

/* ================================================================ factory */

export function createParticleMorph(o: ParticleMorphOptions): ParticleMorph {
  const srcCount = Math.floor(o.source.positions.length / 3);
  const requested = Math.round(o.count ?? 28_000);
  const budget = Math.min(o.maxParticles ?? 120_000, srcCount);
  const n = Math.max(1, Math.min(requested, budget));
  if (n < requested) {
    console.warn(`[particle-morph] particle count reduced ${requested} -> ${n} (source/budget limit)`);
  }

  const seed = o.seed ?? 20251217;
  const rng = mulberry32(seed);
  const camera = o.camera;
  const colorsIn = o.source.colors;
  const fontStack = o.font ?? DEFAULT_FONT_STACK;
  const fontWeight = o.fontWeight ?? TITLE_WEIGHT_DEFAULT;
  const textDepth = Math.max(0, o.textDepth ?? 0.42);

  // --- source stats -------------------------------------------------------
  const src = o.source.positions;
  let minX = Infinity;
  let minY = Infinity;
  let minZ = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  let maxZ = -Infinity;
  for (let i = 0; i < n; i++) {
    const x = src[i * 3]!;
    const y = src[i * 3 + 1]!;
    const z = src[i * 3 + 2]!;
    if (x < minX) minX = x;
    if (y < minY) minY = y;
    if (z < minZ) minZ = z;
    if (x > maxX) maxX = x;
    if (y > maxY) maxY = y;
    if (z > maxZ) maxZ = z;
  }
  const center = new THREE.Vector3(
    finite((minX + maxX) / 2, 0),
    finite((minY + maxY) / 2, 1.6),
    finite((minZ + maxZ) / 2, 0),
  );
  const radius = Math.max(1, 0.5 * Math.sqrt((maxX - minX) ** 2 + (maxY - minY) ** 2 + (maxZ - minZ) ** 2));

  // --- camera / title layout ---------------------------------------------
  const fov = THREE.MathUtils.degToRad(camera.fov);
  const distance = o.distance ?? THREE.MathUtils.clamp(radius * 1.15, 6, 24);
  const halfW = distance * Math.tan(fov / 2) * camera.aspect;
  const textWorldWidth = (o.textWidthFraction ?? 0.6) * 2 * halfW;

  const textBudget = Math.max(0, Math.floor(n * THREE.MathUtils.clamp(o.textFraction ?? 0.8, 0, 1)));
  const mask = sampleTextPoints(o.text, textBudget, { fontStack, fontWeight, rng });
  const textCount = Math.min(textBudget, Math.floor(mask.points.length / 2));
  const dustCount = n - textCount;

  // --- attributes ---------------------------------------------------------
  const iSrc = new Float32Array(n * 3);
  const iSrcColor = new Float32Array(n * 3);
  const iChaos = new Float32Array(n * 3);
  const iTargetCam = new Float32Array(n * 3);
  const iTint = new Float32Array(n * 3);
  const iHalo = new Float32Array(n * 3);
  const iSeed = new Float32Array(n * 4);
  const iDelay = new Float32Array(n);
  const iKind = new Float32Array(n);
  const iShape = new Float32Array(n);
  const iScale = new Float32Array(n);
  const iGlow = new Float32Array(n);
  const iAlpha = new Float32Array(n);

  const defaultColor = new THREE.Color("#8b93a5");
  const tints = o.tint ?? DEFAULT_TINTS;
  const glows = o.glow ?? DEFAULT_GLOW;
  const tintBody = new THREE.Color(tints[0]).lerp(CORE_COOL, 0.5);
  const tintEdge = new THREE.Color(tints[1]).lerp(CORE_COOL, 0.4);
  const haloInner = new THREE.Color(glows[0]);
  const haloOuter = new THREE.Color(glows[1]);
  const tintDust = new THREE.Color("#b8d4f1").multiplyScalar(0.85);
  const tintScratch = new THREE.Color();
  const chaosSpread = o.chaosSpread ?? 1.05;

  // Deterministic scatter-wave delay: each particle emerges inside its own
  // 14cm / 4.8cm voxel grain mixed with a gentle outward-in radial bias, so
  // grains speckle into view individually on the wireframe surface. Falls
  // back to generic bounds for non-classroom scenes.
  const spatialDelay = new Float32Array(srcCount);
  {
    const fieldCX = center.x;
    const fieldCY = center.y;
    const fieldCZ = center.z;
    const fieldRX = Math.max(1e-3, (maxX - minX) * 0.5 * 1.08);
    const fieldRY = Math.max(1e-3, (maxY - minY) * 0.5 * 1.28);
    const fieldRZ = Math.max(1e-3, (maxZ - minZ) * 0.5 * 1.045);
    const fract = (v: number) => v - Math.floor(v);
    const hash31 = (x: number, y: number, z: number): number => {
      let px = fract(x * 0.1031);
      let py = fract(y * 0.1031);
      let pz = fract(z * 0.1031);
      const dot = px * (pz + 31.32) + py * (py + 31.32) + pz * (px + 31.32);
      px += dot;
      py += dot;
      pz += dot;
      return fract((px + py) * pz);
    };
    const grain = (x: number, y: number, z: number): number => {
      const coarse = hash31(Math.floor(x * 7), Math.floor(y * 7), Math.floor(z * 7));
      const fine = hash31(Math.floor(x * 21) + 13, Math.floor(y * 21) + 13, Math.floor(z * 21) + 13);
      return coarse * 0.55 + fine * 0.45;
    };
    for (let i = 0; i < srcCount; i++) {
      const x = src[i * 3]!;
      const y = src[i * 3 + 1]!;
      const z = src[i * 3 + 2]!;
      const dx = (x - fieldCX) / fieldRX;
      const dy = (y - fieldCY) / fieldRY;
      const dz = (z - fieldCZ) / fieldRZ;
      const r = Math.min(1, Math.sqrt(dx * dx + dy * dy + dz * dz) / 1.35);
      const wave = 1 - r; // room edges first, centre later
      spatialDelay[i] = Math.min(1, Math.max(0, wave * 0.30 + grain(x, y, z) * 0.70));
    }
  }

  const putSource = (i: number, srcIndex: number) => {
    iSrc[i * 3] = src[srcIndex * 3]!;
    iSrc[i * 3 + 1] = src[srcIndex * 3 + 1]!;
    iSrc[i * 3 + 2] = src[srcIndex * 3 + 2]!;
    if (colorsIn) {
      iSrcColor[i * 3] = colorsIn[srcIndex * 3] ?? 1;
      iSrcColor[i * 3 + 1] = colorsIn[srcIndex * 3 + 1] ?? 1;
      iSrcColor[i * 3 + 2] = colorsIn[srcIndex * 3 + 2] ?? 1;
    } else {
      iSrcColor[i * 3] = defaultColor.r;
      iSrcColor[i * 3 + 1] = defaultColor.g;
      iSrcColor[i * 3 + 2] = defaultColor.b;
    }
  };

  // chaos cloud: a coherent vortex around the source centre. Each particle's
  // chaos point is derived from its source position (same twist chirality +
  // radial expansion), so neighbouring desk/student particles peel off in
  // streams together instead of scattering into a random blob.
  const putChaos = (i: number, srcIndex: number) => {
    const sx = src[srcIndex * 3]! - center.x;
    const sy = src[srcIndex * 3 + 1]! - center.y;
    const sz = src[srcIndex * 3 + 2]! - center.z;
    const radial = Math.hypot(sx, sz);
    const theta = Math.atan2(sz, sx) + 0.85 + (rng() - 0.5) * 0.55;
    const rr = radial * chaosSpread * (0.80 + rng() * 0.55) + radius * 0.08 * (0.4 + rng());
    // damp the source's vertical bias (desks/students sit low) so the vortex
    // fills the title plane's height instead of hugging the bottom of frame
    const yy = sy * 0.45 + (rng() - 0.5) * radius * 0.38 + radius * 0.04;
    iChaos[i * 3] = center.x + Math.cos(theta) * rr;
    iChaos[i * 3 + 1] = center.y + yy;
    iChaos[i * 3 + 2] = center.z + Math.sin(theta) * rr;
  };

  const putSeeds = (i: number) => {
    iSeed[i * 4] = rng();
    iSeed[i * 4 + 1] = rng();
    iSeed[i * 4 + 2] = rng();
    iSeed[i * 4 + 3] = rng();
  };

  const putDelay = (i: number, srcIndex: number) => {
    // deterministic scatter-wave delay: neighbouring grains on the wireframe
    // surface emerge together without depending on a mesh dissolve field
    iDelay[i] = spatialDelay[srcIndex]!;
  };

  let cursor = 0;
  for (; cursor < textCount; cursor++) {
    const srcIndex = cursor < srcCount ? cursor : Math.floor(rng() * srcCount);
    putSource(cursor, srcIndex);
    putChaos(cursor, srcIndex);
    putSeeds(cursor);
    putDelay(cursor, srcIndex);

    const isEdge = mask.edgeFlags[cursor] === 1;
    // 3D volume: ~72% ice-blue core near the plane, ~28% backlight layer behind it
    const backlight = rng() < 0.28;
    const depth = backlight
      ? -textDepth * (0.45 + rng() * 0.55) // -0.19 .. -0.42 m behind
      : textDepth * (rng() * 0.18 - 0.10); // -0.04 .. +0.075 m around the plane

    iTargetCam[cursor * 3] = mask.points[cursor * 2]! * textWorldWidth;
    iTargetCam[cursor * 3 + 1] = mask.points[cursor * 2 + 1]! * textWorldWidth;
    iTargetCam[cursor * 3 + 2] = -(distance - depth);

    tintScratch.copy(isEdge ? tintEdge : tintBody);
    const v = 0.88 + rng() * 0.24;
    iTint[cursor * 3] = tintScratch.r * v;
    iTint[cursor * 3 + 1] = tintScratch.g * v;
    iTint[cursor * 3 + 2] = tintScratch.b * v;

    const haloColor = backlight ? haloOuter : haloInner;
    iHalo[cursor * 3] = haloColor.r;
    iHalo[cursor * 3 + 1] = haloColor.g;
    iHalo[cursor * 3 + 2] = haloColor.b;

    iKind[cursor] = 0;
    iGlow[cursor] = isEdge ? 1 : 0;
    const r = rng();
    iShape[cursor] = r < 0.975 ? 0 : r < 0.995 ? 1 : 2;
    // core particles small & bright, backlight larger & dim (volume + glow envelope)
    iScale[cursor] = backlight ? 1.8 + rng() * 0.9 : (isEdge ? 1.10 : 0.94) + rng() * 0.24;
    iAlpha[cursor] = backlight ? 0.30 + rng() * 0.16 : 0.78 + rng() * 0.22;
  }

  for (; cursor < n; cursor++) {
    const srcIndex = Math.floor(rng() * srcCount);
    putSource(cursor, srcIndex);
    putChaos(cursor, srcIndex);
    putSeeds(cursor);
    putDelay(cursor, srcIndex);

    // sparse star dust / fine grid around the title, at various depths
    let x = (rng() * 2 - 1) * 0.62;
    let y = (rng() * 2 - 1) * 0.4;
    if (rng() < 0.28) {
      const g = 0.046;
      x = Math.round(x / g) * g + (rng() - 0.5) * 0.006;
      y = Math.round(y / g) * g + (rng() - 0.5) * 0.006;
    }
    const depthPick = rng();
    const dz =
      depthPick < 0.7
        ? (rng() - 0.5) * 0.12 * distance
        : depthPick < 0.9
          ? (0.3 + rng() * 0.6) * distance
          : -(0.05 + rng() * 0.2) * distance;
    iTargetCam[cursor * 3] = x * textWorldWidth;
    iTargetCam[cursor * 3 + 1] = y * textWorldWidth;
    iTargetCam[cursor * 3 + 2] = -(distance - dz);

    tintScratch.copy(tintDust);
    const v = 0.7 + rng() * 0.5;
    iTint[cursor * 3] = tintScratch.r * v;
    iTint[cursor * 3 + 1] = tintScratch.g * v;
    iTint[cursor * 3 + 2] = tintScratch.b * v;
    const halo = rng() < 0.5 ? haloInner : haloOuter;
    iHalo[cursor * 3] = halo.r;
    iHalo[cursor * 3 + 1] = halo.g;
    iHalo[cursor * 3 + 2] = halo.b;

    iKind[cursor] = 1;
    iGlow[cursor] = 0;
    const r = rng();
    iShape[cursor] = r < 0.88 ? 0 : r < 0.97 ? 1 : 2;
    iScale[cursor] = 0.44 + rng() * 0.5;
    iAlpha[cursor] = 0.55 + rng() * 0.35;
  }

  // --- particle geometry / material ---------------------------------------
  const quad = new THREE.PlaneGeometry(1, 1);
  const particleGeometry = new THREE.InstancedBufferGeometry();
  particleGeometry.index = quad.index;
  particleGeometry.setAttribute("position", quad.getAttribute("position"));
  particleGeometry.instanceCount = n;
  const attrTarget = new THREE.InstancedBufferAttribute(iTargetCam, 3);
  particleGeometry.setAttribute("iSrc", new THREE.InstancedBufferAttribute(iSrc, 3));
  particleGeometry.setAttribute("iSrcColor", new THREE.InstancedBufferAttribute(iSrcColor, 3));
  particleGeometry.setAttribute("iChaos", new THREE.InstancedBufferAttribute(iChaos, 3));
  particleGeometry.setAttribute("iTargetCam", attrTarget);
  particleGeometry.setAttribute("iTint", new THREE.InstancedBufferAttribute(iTint, 3));
  particleGeometry.setAttribute("iHalo", new THREE.InstancedBufferAttribute(iHalo, 3));
  particleGeometry.setAttribute("iSeed", new THREE.InstancedBufferAttribute(iSeed, 4));
  particleGeometry.setAttribute("iDelay", new THREE.InstancedBufferAttribute(iDelay, 1));
  particleGeometry.setAttribute("iKind", new THREE.InstancedBufferAttribute(iKind, 1));
  particleGeometry.setAttribute("iShape", new THREE.InstancedBufferAttribute(iShape, 1));
  particleGeometry.setAttribute("iScale", new THREE.InstancedBufferAttribute(iScale, 1));
  particleGeometry.setAttribute("iGlow", new THREE.InstancedBufferAttribute(iGlow, 1));
  particleGeometry.setAttribute("iAlpha", new THREE.InstancedBufferAttribute(iAlpha, 1));

  const particleUniforms = {
    uCamWorld: { value: new THREE.Matrix4() },
    uTextScale: { value: 1 },
    uProgress: { value: 0 },
    uTime: { value: 0 },
    uSize: { value: o.size ?? 0.088 },
    uMinSize: { value: o.minSize ?? 0.0032 },
    uMaxSize: { value: o.maxSize ?? 0.020 },
    uNearStart: { value: o.nearStart ?? 0.25 },
    uNearEnd: { value: o.nearEnd ?? 0.85 },
    uNoiseAmp: { value: 1.35 },
    uNoiseFreq: { value: 0.42 },
    uSwirl: { value: 0.075 },
    uStretch: { value: 0.3 },
    uTrailGate: { value: o.trailGate ?? 0.55 },
    uOpacity: { value: 1 },
    uGlowGain: { value: 0 },
    uCenter: { value: center.clone() },
    uTitleCenter: { value: new THREE.Vector3(0, 0, -distance) },
    uTitleYaw: { value: 0.1 },
    uTitlePitch: { value: 0 },
    uTitlePhase: { value: rng() * Math.PI * 2 },
  };

  const particleMaterial = new THREE.ShaderMaterial({
    uniforms: particleUniforms,
    vertexShader: PARTICLE_VERT,
    fragmentShader: PARTICLE_FRAG,
    transparent: true,
    depthWrite: false,
    depthTest: true,
    blending: THREE.AdditiveBlending,
    toneMapped: false,
  });

  const particleMesh = new THREE.Mesh(particleGeometry, particleMaterial);
  particleMesh.frustumCulled = false;
  particleMesh.renderOrder = 20;

  const root = new THREE.Group();
  root.name = "particle-morph";
  root.add(particleMesh);

  // --- sci-fi space set ---------------------------------------------------
  const spaceOpts: ParticleMorphSpaceOptions | null =
    o.space === false ? null : typeof o.space === "object" ? o.space : {};
  const skyLayers: InstancedLayerHandle[] = [];
  const disposeList: Array<{ dispose(): void }> = [particleGeometry, particleMaterial, quad];

  const reveal = { value: 0 };
  const opacityUniform = { value: 1 };
  let backdropUniforms: Record<string, THREE.IUniform> | null = null;

  if (spaceOpts) {
    // deep-navy radial backdrop (screen-space, zero banding)
    if (spaceOpts.backdrop !== false) {
      const geo = new THREE.PlaneGeometry(2, 2);
      const mat = new THREE.ShaderMaterial({
        uniforms: {
          uEdge: { value: new THREE.Color("#030814") },
          uCore: { value: new THREE.Color("#0a1d3a") },
          uReveal: reveal,
          uOpacity: opacityUniform,
          uTime: { value: 0 },
          uAspect: { value: camera.aspect },
        },
        vertexShader: BACKDROP_VERT,
        fragmentShader: BACKDROP_FRAG,
        transparent: true,
        depthWrite: false,
        depthTest: false,
        blending: THREE.NormalBlending,
        toneMapped: false,
      });
      const mesh = new THREE.Mesh(geo, mat);
      mesh.frustumCulled = false;
      mesh.renderOrder = -100;
      root.add(mesh);
      disposeList.push(geo, mat);
      backdropUniforms = mat.uniforms;
    }

    // three parallax layers of motes: far stars / drifting dust / bokeh
    const makeMoteLayer = (opts: {
      count: number;
      radiusMin: number;
      radiusMax: number;
      sizeMin: number;
      sizeMax: number;
      alphaMin: number;
      alphaMax: number;
      colorA: string;
      colorB: string;
      follow: number;
      shape: 0 | 1;
      drift: number;
      renderOrder: number;
    }): InstancedLayerHandle | null => {
      if (opts.count <= 0) return null;
      const positions = new Float32Array(opts.count * 3);
      const colors = new Float32Array(opts.count * 3);
      const drifts = new Float32Array(opts.count * 3);
      const meta = new Float32Array(opts.count * 2);
      const cA = new THREE.Color(opts.colorA);
      const cB = new THREE.Color(opts.colorB);
      const col = new THREE.Color();
      for (let i = 0; i < opts.count; i++) {
        const u = rng() * 2 - 1;
        const phi = rng() * Math.PI * 2;
        const s = Math.sqrt(Math.max(0, 1 - u * u));
        const r = opts.radiusMin + Math.pow(rng(), 0.7) * (opts.radiusMax - opts.radiusMin);
        positions[i * 3] = Math.cos(phi) * s * r;
        positions[i * 3 + 1] = u * r;
        positions[i * 3 + 2] = Math.sin(phi) * s * r;
        col.copy(cA).lerp(cB, rng());
        // bake the per-mote alpha into the colour (additive: colour × alpha)
        const a = opts.alphaMin + rng() * (opts.alphaMax - opts.alphaMin);
        colors[i * 3] = col.r * a;
        colors[i * 3 + 1] = col.g * a;
        colors[i * 3 + 2] = col.b * a;
        const d = opts.drift * (0.2 + rng());
        drifts[i * 3] = d * (rng() - 0.5) * 2;
        drifts[i * 3 + 1] = d * (rng() - 0.5) * 2;
        drifts[i * 3 + 2] = d * (rng() - 0.5) * 2;
        meta[i * 2] = THREE.MathUtils.lerp(opts.sizeMin, opts.sizeMax, Math.pow(rng(), 0.6));
        meta[i * 2 + 1] = rng();
      }
      const geo = new THREE.InstancedBufferGeometry();
      geo.index = quad.index;
      geo.setAttribute("position", quad.getAttribute("position"));
      geo.setAttribute("iPos", new THREE.InstancedBufferAttribute(positions, 3));
      geo.setAttribute("iColor", new THREE.InstancedBufferAttribute(colors, 3));
      geo.setAttribute("iDrift", new THREE.InstancedBufferAttribute(drifts, 3));
      geo.setAttribute("iMeta", new THREE.InstancedBufferAttribute(meta, 2));
      geo.instanceCount = opts.count;
      const mat = new THREE.ShaderMaterial({
        uniforms: {
          uTime: { value: 0 },
          uOpacity: opacityUniform,
          uSizeMul: { value: 1 },
          uShape: { value: opts.shape },
          uReveal: reveal,
        },
        vertexShader: MOTE_VERT,
        fragmentShader: MOTE_FRAG,
        transparent: true,
        depthWrite: false,
        depthTest: true,
        blending: THREE.AdditiveBlending,
        toneMapped: false,
      });
      const mesh = new THREE.Mesh(geo, mat);
      mesh.frustumCulled = false;
      mesh.renderOrder = opts.renderOrder;
      root.add(mesh);
      disposeList.push(geo, mat);
      return { mesh, geometry: geo, material: mat, basePosition: new THREE.Vector3(), follow: opts.follow };
    };

    const starLayer = makeMoteLayer({
      count: spaceOpts.stars ?? 1800,
      radiusMin: 42,
      radiusMax: 125,
      sizeMin: 0.0011,
      sizeMax: 0.0026,
      alphaMin: 0.5,
      alphaMax: 0.95,
      colorA: "#cfe2ff",
      colorB: "#8fb3ff",
      follow: 1.0,
      shape: 0,
      drift: 0.6,
      renderOrder: -90,
    });
    if (starLayer) skyLayers.push(starLayer);

    const dustLayer = makeMoteLayer({
      count: spaceOpts.dust ?? 500,
      radiusMin: 10,
      radiusMax: 38,
      sizeMin: 0.0018,
      sizeMax: 0.0052,
      alphaMin: 0.2,
      alphaMax: 0.55,
      colorA: "#9cc8ff",
      colorB: "#66b8ff",
      follow: 0.9,
      shape: 0,
      drift: 1.6,
      renderOrder: -85,
    });
    if (dustLayer) skyLayers.push(dustLayer);

    const bokehLayer = makeMoteLayer({
      count: spaceOpts.bokeh ?? 40,
      radiusMin: 2.6,
      radiusMax: 7.5,
      sizeMin: 0.014,
      sizeMax: 0.046,
      alphaMin: 0.04,
      alphaMax: 0.1,
      colorA: "#66b8ff",
      colorB: "#3b8bff",
      follow: 0.8,
      shape: 1,
      drift: 0.5,
      renderOrder: -80,
    });
    if (bokehLayer) skyLayers.push(bokehLayer);
  }

  // faint perspective grid horizon
  let gridMesh: THREE.Mesh | null = null;
  const gridUniforms = {
    uColor: { value: new THREE.Color("#3b8bff") },
    uOpacity: { value: 1 },
    uReveal: reveal,
    uCamPos: { value: new THREE.Vector3() },
  };
  if (spaceOpts && spaceOpts.grid !== false) {
    const geo = new THREE.PlaneGeometry(170, 170, 1, 1);
    geo.rotateX(-Math.PI / 2);
    const mat = new THREE.ShaderMaterial({
      uniforms: gridUniforms,
      vertexShader: GRID_VERT,
      fragmentShader: GRID_FRAG,
      transparent: true,
      depthWrite: false,
      depthTest: true,
      side: THREE.DoubleSide,
      blending: THREE.AdditiveBlending,
      toneMapped: false,
    });
    gridMesh = new THREE.Mesh(geo, mat);
    gridMesh.frustumCulled = false;
    gridMesh.renderOrder = -70;
    root.add(gridMesh);
    disposeList.push(geo, mat);
  }

  // camera-aligned anchor for the energy rings behind the title
  const viewAnchor = new THREE.Group();
  viewAnchor.name = "title-anchor";
  root.add(viewAnchor);
  const rings: Array<{ mesh: THREE.Mesh; uniforms: Record<string, THREE.IUniform> }> = [];
  if (spaceOpts && spaceOpts.rings !== false) {
    const makeRing = (ringRadius: number, strength: number, dashes: number, spin: number): void => {
      // thin band geometry: only the ring itself is rasterised (cheap fill)
      const band = Math.max(0.16, ringRadius * 0.05);
      const geo = new THREE.RingGeometry(ringRadius - band, ringRadius + band, 160, 1);
      const uniforms = {
        uColor: { value: new THREE.Color("#3b8bff") },
        uOpacity: opacityUniform,
        uReveal: reveal,
        uTime: { value: 0 },
        uDashes: { value: dashes },
        uSpin: { value: spin },
        uStrength: { value: strength },
        uInner: { value: ringRadius - band },
        uOuter: { value: ringRadius + band },
      };
      const mat = new THREE.ShaderMaterial({
        uniforms,
        vertexShader: RING_VERT,
        fragmentShader: RING_FRAG,
        transparent: true,
        depthWrite: false,
        depthTest: true,
        blending: THREE.AdditiveBlending,
        toneMapped: false,
      });
      const mesh = new THREE.Mesh(geo, mat);
      mesh.frustumCulled = false;
      mesh.renderOrder = -60;
      mesh.position.set(0, 0, -(distance + 0.9));
      viewAnchor.add(mesh);
      rings.push({ mesh, uniforms });
      disposeList.push(geo, mat);
    };
    makeRing(4.3, 0.14, 26, 0.05);
    makeRing(6.6, 0.09, 40, -0.03);
  }

  // 字体已在创建前由 prepareTitleFont 就绪；不再异步覆写 iTargetCam 以免成形后突然跳动

  // --- state / update -----------------------------------------------------
  let progress = 0;
  let disposed = false;
  const refHalfW = halfW;
  const tmpForward = new THREE.Vector3();
  const tmpCamPos = new THREE.Vector3();

  const morph: ParticleMorph = {
    object3D: root,
    particleCount: n,
    textParticleCount: textCount,
    get progress() {
      return progress;
    },
    setProgress(p: number) {
      progress = THREE.MathUtils.clamp(p, 0, 1);
      particleUniforms.uProgress.value = progress;
      // pale-blue glow from the very first grain; blooms further as the grains
      // cool to ice blue, then the full halo condenses on the title
      particleUniforms.uGlowGain.value =
        0.22 +
        0.34 * THREE.MathUtils.smoothstep(progress, 0.18, 0.56) +
        0.54 * THREE.MathUtils.smoothstep(progress, 0.58, 0.96);
      // deep-space backdrop / stars / grid / rings reveal through the swirl phase
      reveal.value = THREE.MathUtils.smoothstep(progress, 0.12, 0.56);
    },
    setOpacity(v: number) {
      const clamped = THREE.MathUtils.clamp(v, 0, 1);
      particleUniforms.uOpacity.value = clamped;
      opacityUniform.value = clamped;
    },
    update(_dt: number, t: number) {
      particleUniforms.uTime.value = t;
      camera.updateMatrixWorld();
      particleUniforms.uCamWorld.value.copy(camera.matrixWorld);
      const halfWNow = distance * Math.tan(THREE.MathUtils.degToRad(camera.fov) / 2) * camera.aspect;
      particleUniforms.uTextScale.value = halfWNow / refHalfW;

      // slow, continuous holographic breathing sway (pure function of t, never twitches on settle)
      particleUniforms.uTitleYaw.value = 0.065 + Math.sin(t * 0.24) * 0.045;
      particleUniforms.uTitlePitch.value = Math.sin(t * 0.18 + 1.1) * 0.018;

      camera.getWorldPosition(tmpCamPos);
      camera.getWorldDirection(tmpForward);

      if (backdropUniforms) {
        backdropUniforms.uTime!.value = t;
        (backdropUniforms.uAspect!).value = camera.aspect;
      }
      for (const layer of skyLayers) {
        // far layers follow the camera almost fully, near layers lag → parallax
        layer.mesh.position.copy(tmpCamPos).multiplyScalar(layer.follow);
        layer.mesh.rotation.y = t * (layer.follow > 0.95 ? 0.0016 : 0.0042);
        layer.material.uniforms.uTime!.value = t;
      }
      if (gridMesh) {
        // infinite-grid trick: snap to world metres so the lines stay put
        gridMesh.position.set(Math.round(tmpCamPos.x), tmpCamPos.y - 2.65, Math.round(tmpCamPos.z));
        gridUniforms.uCamPos.value.copy(tmpCamPos);
      }
      if (rings.length > 0) {
        viewAnchor.position.copy(tmpCamPos);
        viewAnchor.quaternion.copy(camera.quaternion);
        for (const ring of rings) ring.uniforms.uTime!.value = t;
      }
    },
    dispose() {
      disposed = true;
      for (const item of disposeList) item.dispose();
      root.clear();
    },
  };

  return morph;
}
