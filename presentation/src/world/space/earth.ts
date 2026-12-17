/**
 * earth.ts — the cold, restrained globe.
 *
 * Layers (all procedural at runtime, no network):
 *  - ocean shell: custom shader with day/night, subtle 15° graticule and rim
 *  - land: instanced dot field sampled from `public/assets/space/landmask.png`
 *    (≈45k dots by default, coastlines slightly denser)
 *  - atmosphere: two fresnel shells (tight rim + wide halo)
 *  - Shanghai marker: screen-constant-size billboard (core + glow + 2 pulses)
 *
 * The globe group is unit-radius internally and scaled to `radius`; Shanghai's
 * anchor (`handle.marker`) is a child of the rotating group so labels can follow
 * it with `getWorldPosition`.
 */

import * as THREE from "three";
import { geoToVector3, loadLandDots } from "./landDots";

export interface EarthOptions {
  /** globe radius in world units (default 1) */
  radius?: number;
  /** land mask URL (default "/assets/space/landmask.png") */
  landmaskUrl?: string;
  /** land dot count (default 45000, clamped 0..90000) */
  dotCount?: number;
  /** dot diameter in NDC-height·m at 1 m (default 0.0185) */
  dotSize?: number;
  dotMinSize?: number;
  dotMaxSize?: number;
  /** sun direction in world space (default 0.55, 0.62, 0.55) */
  lightDir?: [number, number, number];
  /** radians per second around the polar axis (default 0 = static) */
  rotationSpeed?: number;
  shanghai?: { lat: number; lon: number };
  seed?: number;
}

export interface EarthHandle {
  object3D: THREE.Group;
  /** Shanghai anchor (child of the rotating globe) */
  marker: THREE.Object3D;
  markerWorldPosition(target?: THREE.Vector3): THREE.Vector3;
  /** resolves once the land mask is loaded and dots are built */
  ready: Promise<void>;
  /** dots actually built (0 while loading / on failure) */
  readonly dotCount: number;
  /** change the spin at runtime (rad/s, 0 = static) */
  setRotationSpeed(speed: number): void;
  update(dt: number, t: number): void;
  dispose(): void;
}

const OCEAN_VERT = /* glsl */ `
precision highp float;
varying vec3 vN;
varying vec3 vWorld;
void main() {
  vec4 wp = modelMatrix * vec4(position, 1.0);
  vWorld = wp.xyz;
  vN = normalize(mat3(modelMatrix) * normal);
  gl_Position = projectionMatrix * viewMatrix * wp;
}
`;

const OCEAN_FRAG = /* glsl */ `
precision highp float;
uniform vec3 uNight;
uniform vec3 uDay;
uniform vec3 uRim;
uniform vec3 uGrid;
uniform vec3 uLightDir;
varying vec3 vN;
varying vec3 vWorld;

void main() {
  vec3 N = normalize(vN);
  vec3 V = normalize(cameraPosition - vWorld);
  float day = smoothstep(-0.28, 0.42, dot(N, uLightDir));

  vec3 col = mix(uNight, uDay, day);

  float lat = asin(clamp(N.y, -1.0, 1.0));
  float lon = atan(N.z, N.x);
  float stepv = 0.523599; // 30 degrees
  float dlat = abs(mod(lat + stepv * 0.5, stepv) - stepv * 0.5);
  float dlon = abs(mod(lon + stepv * 0.5, stepv) - stepv * 0.5) * max(cos(lat), 0.04);
  float line = 1.0 - smoothstep(0.0005, 0.0017, min(dlat, dlon));
  float limbFade = smoothstep(0.0, 0.22, dot(N, V));
  // faint overall, a touch brighter towards the limb
  col += uGrid * line * (0.05 + 0.10 * day) * mix(1.9, 0.9, limbFade);

  float rim = pow(1.0 - clamp(dot(N, V), 0.0, 1.0), 3.0);
  col += uRim * rim * (0.32 + 0.78 * day);

  gl_FragColor = vec4(col, 1.0);
  #include <tonemapping_fragment>
  #include <colorspace_fragment>
}
`;

const DOTS_VERT = /* glsl */ `
precision highp float;
attribute vec3 iPos;
attribute float iBright;
attribute float iScale;

uniform float uSize;
uniform float uMinSize;
uniform float uMaxSize;
uniform float uTime;
uniform float uOpacity;
uniform vec3 uLightDir;
uniform vec3 uColorA;
uniform vec3 uColorB;

varying vec3 vColor;
varying float vAlpha;
varying vec2 vQuad;

void main() {
  vec3 n = normalize(iPos);
  vec3 wn = normalize(mat3(modelMatrix) * n);
  float day = smoothstep(-0.32, 0.40, dot(wn, uLightDir));

  vec4 mv = viewMatrix * modelMatrix * vec4(iPos * 1.0016, 1.0);
  vec4 clip = projectionMatrix * mv;

  float aspect = projectionMatrix[1][1] / max(projectionMatrix[0][0], 1e-5);
  float size = clamp(uSize * iScale / max(-mv.z, 0.015), uMinSize, uMaxSize);
  vec2 q = position.xy;
  clip.xy += vec2(q.x * size / aspect, q.y * size) * clip.w;
  gl_Position = clip;

  float twinkle = 0.88 + 0.12 * sin(uTime * (0.5 + iScale * 1.6) + iBright * 37.0);
  float coast = smoothstep(0.88, 1.06, iBright);
  vColor = mix(uColorA, uColorB, coast * 0.85 + 0.08);
  vAlpha = (0.24 + 0.76 * day) * twinkle * uOpacity;
  vQuad = q;
}
`;

const DOTS_FRAG = /* glsl */ `
precision highp float;
varying vec3 vColor;
varying float vAlpha;
varying vec2 vQuad;

void main() {
  float r = length(vQuad * 2.0);
  float a = smoothstep(1.0, 0.25, r);
  a *= a * 0.65 + 0.35;
  float core = pow(max(0.0, 1.0 - r), 2.0);
  gl_FragColor = vec4(vColor * (0.9 + 0.45 * core), a * vAlpha);
  #include <colorspace_fragment>
}
`;

const ATMO_VERT = /* glsl */ `
precision highp float;
varying vec3 vN;
varying vec3 vWorld;
void main() {
  vec4 wp = modelMatrix * vec4(position, 1.0);
  vWorld = wp.xyz;
  vN = normalize(mat3(modelMatrix) * normal);
  gl_Position = projectionMatrix * viewMatrix * wp;
}
`;

const ATMO_FRAG = /* glsl */ `
precision highp float;
uniform vec3 uColor;
uniform vec3 uLightDir;
uniform float uPow;
uniform float uIntensity;
uniform float uWorldRadius;
varying vec3 vN;
varying vec3 vWorld;
void main() {
  vec3 N = normalize(vN);
  vec3 V = normalize(cameraPosition - vWorld);
  float f = pow(clamp(1.0 - dot(N, V), 0.0, 1.0), uPow);
  float day = smoothstep(-0.45, 0.55, dot(N, uLightDir));
  // the halo reads wrong from close range: fade it as the camera drops altitude
  float alt = max(0.0, length(cameraPosition) / max(uWorldRadius, 1e-4) - 1.0);
  float closeness = smoothstep(0.04, 0.55, alt);
  float a = f * uIntensity * (0.28 + 0.72 * day) * closeness;
  gl_FragColor = vec4(uColor * a, a);
  #include <colorspace_fragment>
}
`;

const MARKER_VERT = /* glsl */ `
precision highp float;
attribute float iShape;
attribute float iPhase;

uniform vec3 uAnchor;
uniform float uTime;
uniform float uOpacity;
uniform vec3 uColor;

varying vec2 vQ;
varying float vShape;
varying float vAlpha;

void main() {
  vec4 mv = viewMatrix * modelMatrix * vec4(uAnchor, 1.0);
  vec4 clip = projectionMatrix * mv;
  float aspect = projectionMatrix[1][1] / max(projectionMatrix[0][0], 1e-5);

  float phase = fract(uTime * 0.30 + iPhase);
  float size;
  float alpha;
  if (iShape < 0.5) {
    size = 0.0135 + 0.0015 * sin(uTime * 2.2);
    alpha = 1.0;
  } else if (iShape < 1.5) {
    size = 0.085;
    alpha = 0.45;
  } else {
    size = mix(0.016, 0.13, phase);
    alpha = pow(1.0 - phase, 2.2) * 0.95;
  }

  vec2 q = position.xy;
  clip.xy += vec2(q.x * size / aspect, q.y * size) * clip.w;
  gl_Position = clip;

  vQ = q;
  vShape = iShape;
  vAlpha = alpha * uOpacity;
}
`;

const MARKER_FRAG = /* glsl */ `
precision highp float;
uniform vec3 uColor;
varying vec2 vQ;
varying float vShape;
varying float vAlpha;

void main() {
  float d = length(vQ) * 2.0;
  vec3 col = uColor;
  float a;
  if (vShape < 0.5) {
    a = smoothstep(1.0, 0.30, d);
    col = mix(vec3(1.0), uColor, smoothstep(0.0, 0.85, d));
    a *= 0.55 + 0.45 * pow(max(0.0, 1.0 - d), 1.5);
  } else if (vShape < 1.5) {
    a = pow(max(0.0, 1.0 - d), 2.4) * 0.65;
    col = uColor;
  } else {
    float ring = smoothstep(0.11, 0.0, abs(d - 0.92));
    a = ring * 0.9;
    col = uColor;
  }
  gl_FragColor = vec4(col, a * vAlpha);
  #include <colorspace_fragment>
}
`;

export function createEarth(opts: EarthOptions = {}): EarthHandle {
  const radius = opts.radius ?? 1;
  const dotCount = THREE.MathUtils.clamp(Math.round(opts.dotCount ?? 60_000), 0, 110_000);
  const shanghai = opts.shanghai ?? { lat: 31.23, lon: 121.47 };
  const lightDir = new THREE.Vector3(...(opts.lightDir ?? [0.55, 0.62, 0.55])).normalize();

  const root = new THREE.Group();
  root.name = "earth";
  const globe = new THREE.Group();
  globe.name = "earth-globe";
  globe.scale.setScalar(radius);
  root.add(globe);

  const disposables: Array<{ dispose(): void }> = [];

  // --- ocean shell ---------------------------------------------------------
  const oceanGeometry = new THREE.SphereGeometry(1, 96, 64);
  const oceanMaterial = new THREE.ShaderMaterial({
    uniforms: {
      uNight: { value: new THREE.Color("#070b13") },
      uDay: { value: new THREE.Color("#111f35") },
      uRim: { value: new THREE.Color("#6f97d8") },
      uGrid: { value: new THREE.Color("#7d93ad") },
      uLightDir: { value: lightDir },
    },
    vertexShader: OCEAN_VERT,
    fragmentShader: OCEAN_FRAG,
  });
  const ocean = new THREE.Mesh(oceanGeometry, oceanMaterial);
  globe.add(ocean);
  disposables.push(oceanGeometry, oceanMaterial);

  // --- land dots (async) ---------------------------------------------------
  const dotPlane = new THREE.PlaneGeometry(1, 1);
  const dotsUniforms = {
    uSize: { value: opts.dotSize ?? 0.021 },
    uMinSize: { value: opts.dotMinSize ?? 0.0018 },
    uMaxSize: { value: opts.dotMaxSize ?? 0.010 },
    uTime: { value: 0 },
    uOpacity: { value: 1 },
    uLightDir: { value: lightDir },
    uColorA: { value: new THREE.Color("#dfe7f3") },
    uColorB: { value: new THREE.Color("#8fb3ff") },
  };
  let builtDots = 0;

  // --- atmosphere ----------------------------------------------------------
  function makeShell(shellRadius: number, color: string, powValue: number, intensity: number): THREE.Mesh {
    const geometry = new THREE.SphereGeometry(shellRadius, 64, 48);
    const material = new THREE.ShaderMaterial({
      uniforms: {
        uColor: { value: new THREE.Color(color) },
        uLightDir: { value: lightDir },
        uPow: { value: powValue },
        uIntensity: { value: intensity },
        uWorldRadius: { value: radius },
      },
      vertexShader: ATMO_VERT,
      fragmentShader: ATMO_FRAG,
      side: THREE.FrontSide,
      transparent: true,
      depthWrite: false,
      depthTest: true,
      blending: THREE.AdditiveBlending,
      toneMapped: false,
    });
    const mesh = new THREE.Mesh(geometry, material);
    mesh.renderOrder = 5;
    disposables.push(geometry, material);
    return mesh;
  }
  const innerGlow = makeShell(1.012, "#6e9bff", 4.5, 1.0);
  const outerGlow = makeShell(1.18, "#2e5bd6", 2.1, 0.24);
  globe.add(innerGlow, outerGlow);

  // --- Shanghai marker -----------------------------------------------------
  const markerLocal = geoToVector3(shanghai.lat, shanghai.lon);
  const marker = new THREE.Object3D();
  marker.name = "shanghai-marker";
  marker.position.set(markerLocal.x, markerLocal.y, markerLocal.z).multiplyScalar(1.002);
  globe.add(marker);

  const markerUniforms = {
    uAnchor: { value: new THREE.Vector3() },
    uTime: { value: 0 },
    uOpacity: { value: 1 },
    uColor: { value: new THREE.Color("#8fb3ff") },
  };
  const markerGeometry = new THREE.InstancedBufferGeometry();
  markerGeometry.index = dotPlane.index;
  markerGeometry.setAttribute("position", dotPlane.getAttribute("position"));
  markerGeometry.setAttribute("iShape", new THREE.InstancedBufferAttribute(new Float32Array([0, 1, 2, 2]), 1));
  markerGeometry.setAttribute("iPhase", new THREE.InstancedBufferAttribute(new Float32Array([0, 0, 0, 0.5]), 1));
  markerGeometry.instanceCount = 4;
  const markerMaterial = new THREE.ShaderMaterial({
    uniforms: markerUniforms,
    vertexShader: MARKER_VERT,
    fragmentShader: MARKER_FRAG,
    transparent: true,
    depthWrite: false,
    depthTest: true,
    blending: THREE.AdditiveBlending,
    toneMapped: false,
  });
  const markerMesh = new THREE.Mesh(markerGeometry, markerMaterial);
  markerMesh.frustumCulled = false;
  markerMesh.renderOrder = 6;
  root.add(markerMesh); // child of root: uAnchor is expressed in root-local space
  disposables.push(markerGeometry, markerMaterial);

  // --- async land dots -----------------------------------------------------
  let resolveReady: () => void = () => {};
  const ready = new Promise<void>((resolve) => {
    resolveReady = resolve;
  });

  loadLandDots(opts.landmaskUrl ?? `${import.meta.env.BASE_URL}assets/space/landmask.png`, {
    dotCount,
    seed: opts.seed ?? 99,
  })
    .then((dots) => {
      if (dots.count === 0) return;
      builtDots = dots.count;
      const geometry = new THREE.InstancedBufferGeometry();
      geometry.index = dotPlane.index;
      geometry.setAttribute("position", dotPlane.getAttribute("position"));
      geometry.setAttribute("iPos", new THREE.InstancedBufferAttribute(dots.positions, 3));
      geometry.setAttribute("iBright", new THREE.InstancedBufferAttribute(dots.brightness, 1));
      const scales = new Float32Array(dots.count);
      for (let i = 0; i < dots.count; i++) {
        // deterministic pseudo-random size variation × coastline hint
        const h = Math.sin(i * 127.1 + 311.7) * 43758.5453;
        scales[i] = (0.82 + (h - Math.floor(h)) * 0.42) * (dots.scales[i] ?? 1);
      }
      geometry.setAttribute("iScale", new THREE.InstancedBufferAttribute(scales, 1));
      geometry.instanceCount = dots.count;
      const material = new THREE.ShaderMaterial({
        uniforms: dotsUniforms,
        vertexShader: DOTS_VERT,
        fragmentShader: DOTS_FRAG,
        transparent: true,
        depthWrite: false,
        depthTest: true,
        blending: THREE.AdditiveBlending,
        toneMapped: false,
      });
      const mesh = new THREE.Mesh(geometry, material);
      mesh.frustumCulled = false;
      mesh.renderOrder = 4;
      globe.add(mesh);
      disposables.push(geometry, material);
    })
    .catch((err) => {
      console.warn("[space] land dots failed", err);
    })
    .finally(() => {
      resolveReady();
    });

  const anchorRoot = new THREE.Vector3();
  let rotationSpeed = opts.rotationSpeed ?? 0;

  const handle: EarthHandle = {
    object3D: root,
    marker,
    get dotCount() {
      return builtDots;
    },
    ready,
    markerWorldPosition(target?: THREE.Vector3): THREE.Vector3 {
      const out = target ?? new THREE.Vector3();
      marker.getWorldPosition(out);
      return out;
    },
    setRotationSpeed(speed: number) {
      rotationSpeed = speed;
    },
    update(_dt: number, t: number) {
      if (rotationSpeed) globe.rotation.y = t * rotationSpeed;
      globe.updateMatrix();
      root.updateMatrixWorld(true);

      // marker anchor in root-local space (markerMesh is a child of root)
      anchorRoot.copy(marker.position).applyMatrix4(globe.matrix);
      markerUniforms.uAnchor.value.copy(anchorRoot);
      markerUniforms.uTime.value = t;
      dotsUniforms.uTime.value = t;
    },
    dispose() {
      for (const d of disposables) d.dispose();
      dotPlane.dispose();
      root.clear();
    },
  };

  return handle;
}
