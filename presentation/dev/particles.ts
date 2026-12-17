/**
 * Dev page: fx-particles (classroom → title morph).
 *
 * Standalone (own renderer + OrbitControls). The classroom here is a simple
 * stand-in for world/classroom: a stage, a board, tiered desk rows and a few
 * very light "students" so the sampled source has a recognisable silhouette.
 */

import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import {
  createParticleMorph,
  prepareTitleFont,
  renderTextMask,
  sampleObject3D,
} from "../src/world/fx-particles";

const canvas = document.getElementById("gl") as HTMLCanvasElement;
const hud = document.getElementById("hud")!;
const progressInput = document.getElementById("progress") as HTMLInputElement;
const pval = document.getElementById("pval")!;
const playButton = document.getElementById("play") as HTMLButtonElement;
const classroomToggle = document.getElementById("show-classroom") as HTMLInputElement;
const realClassroomToggle = document.getElementById("real-classroom") as HTMLInputElement;
const orbitToggle = document.getElementById("orbit") as HTMLInputElement;

const PARTICLE_COUNT = 28_000;
const DURATION = 3.5;

// --- renderer / scene ------------------------------------------------------
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, powerPreference: "high-performance" });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.5));
renderer.setSize(window.innerWidth, window.innerHeight, false);
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.0;
renderer.setClearColor(new THREE.Color("#07090c"), 1);

const scene = new THREE.Scene();
scene.fog = new THREE.FogExp2(0x0a0e14, 0.028);

const camera = new THREE.PerspectiveCamera(50, window.innerWidth / window.innerHeight, 0.05, 200);
camera.position.set(0.4, 2.5, 8.6);
const lookTarget = new THREE.Vector3(0, 1.5, -1.2);
camera.lookAt(lookTarget);

const controls = new OrbitControls(camera, canvas);
controls.target.copy(lookTarget);
controls.enableDamping = true;
controls.dampingFactor = 0.08;
controls.minDistance = 1.5;
controls.maxDistance = 18;

// lights (cool, controlled)
const hemi = new THREE.HemisphereLight(0xdfe8f5, 0x14171c, 1.35);
scene.add(hemi);
const key = new THREE.DirectionalLight(0xf4f7ff, 1.9);
key.position.set(5.5, 7.5, 6);
scene.add(key);
const fill = new THREE.DirectionalLight(0x8fb3ff, 0.55);
fill.position.set(-6, 3, -4);
scene.add(fill);

// --- fake classroom --------------------------------------------------------
const classroom = new THREE.Group();
classroom.name = "classroom-fake";
scene.add(classroom);

const materials: THREE.MeshStandardMaterial[] = [];
function mat(color: number, roughness = 0.85, metalness = 0.05): THREE.MeshStandardMaterial {
  const m = new THREE.MeshStandardMaterial({ color, roughness, metalness });
  materials.push(m);
  return m;
}

function box(w: number, h: number, d: number, color: number, x: number, y: number, z: number, parent: THREE.Object3D = classroom): THREE.Mesh {
  const mesh = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), mat(color));
  mesh.position.set(x, y, z);
  parent.add(mesh);
  return mesh;
}

// shell
const fakeShellMeshes: THREE.Mesh[] = [];
fakeShellMeshes.push(
  box(14, 0.16, 10.4, 0x8e959d, 0, -0.08, -0.2), // floor
  box(14, 4.5, 0.18, 0xc9ced4, 0, 2.25, -5.2), // back wall
  box(0.18, 4.5, 10.4, 0xc2c8cf, -7, 2.25, -0.2), // left wall
  box(0.18, 4.5, 10.4, 0xbfc5cc, 7, 2.25, -0.2), // right wall
  box(14, 0.16, 10.4, 0xd6dade, 0, 4.55, -0.2), // ceiling
);
box(6.6, 2.7, 0.1, 0x0d131b, 0, 2.35, -5.06); // projector screen
box(6.9, 2.95, 0.06, 0x3f454c, 0, 2.35, -5.12); // screen frame
// stage
box(12, 0.28, 1.9, 0x7d848c, 0, 0.14, -4.0);
// tiers + desks + chairs
const rows = 4;
for (let r = 0; r < rows; r++) {
  const z = -1.4 + r * 1.55;
  const stepY = r * 0.16;
  box(12, 0.16, 1.55, 0x878e96, 0, stepY / 2 + 0.08, z);
  for (let c = 0; c < 5; c++) {
    const x = -4.6 + c * 2.3;
    box(1.7, 0.07, 0.62, 0x6f767e, x, stepY + 0.78, z); // desktop
    box(0.08, 0.72, 0.5, 0x565d65, x - 0.72, stepY + 0.4, z); // legs
    box(0.08, 0.72, 0.5, 0x565d65, x + 0.72, stepY + 0.4, z);
    box(1.1, 0.55, 0.07, 0x5c636b, x, stepY + 0.42, z + 0.62); // chair back
    box(1.0, 0.06, 0.5, 0x5c636b, x, stepY + 0.16, z + 0.42); // seat
    if ((r + c) % 2 === 0) {
      // very light "student": body + head
      const body = new THREE.Mesh(new THREE.CapsuleGeometry(0.17, 0.42, 3, 8), mat(0xe6e9ed, 0.95));
      body.position.set(x, stepY + 0.72, z + 0.32);
      body.userData.wireTier = "accent";
      classroom.add(body);
      const head = new THREE.Mesh(new THREE.SphereGeometry(0.12, 12, 10), mat(0xeceef1, 0.9));
      head.position.set(x, stepY + 1.1, z + 0.32);
      head.userData.wireTier = "accent";
      classroom.add(head);
      // laptop screen glow on a few desks
      if (c % 2 === 0) {
        const screen = new THREE.Mesh(
          new THREE.BoxGeometry(0.42, 0.26, 0.02),
          new THREE.MeshBasicMaterial({ color: 0x2563eb }),
        );
        screen.position.set(x + 0.2, stepY + 0.94, z - 0.05);
        screen.rotation.x = -0.35;
        screen.userData.wireTier = "accent";
        classroom.add(screen);
      }
    }
  }
}
// teacher at the stage
{
  const body = new THREE.Mesh(new THREE.CapsuleGeometry(0.19, 0.6, 3, 8), mat(0xdfe3e8, 0.9));
  body.position.set(-2.2, 0.78, -4.1);
  body.userData.wireTier = "accent";
  classroom.add(body);
  const head = new THREE.Mesh(new THREE.SphereGeometry(0.13, 12, 10), mat(0xe8ebee, 0.9));
  head.position.set(-2.2, 1.28, -4.1);
  head.userData.wireTier = "accent";
  classroom.add(head);
}

// fake classroom wireframe materials (mirrors world/classroom tiers)
for (const m of fakeShellMeshes) m.userData.wireTier = "structure";
const fakeWireMats = {
  structure: new THREE.MeshBasicMaterial({ color: 0x6ec0ff, wireframe: true, transparent: true, opacity: 0, depthWrite: false, side: THREE.DoubleSide, toneMapped: false, fog: false }),
  furniture: new THREE.MeshBasicMaterial({ color: 0x78c8ff, wireframe: true, transparent: true, opacity: 0, depthWrite: false, side: THREE.DoubleSide, toneMapped: false, fog: false }),
  accent: new THREE.MeshBasicMaterial({ color: 0x90d4ff, wireframe: true, transparent: true, opacity: 0, depthWrite: false, side: THREE.DoubleSide, toneMapped: false, fog: false }),
};
const fakeBindings: Array<{ mesh: THREE.Mesh; normal: THREE.Material | THREE.Material[]; wire: THREE.Material }> = [];
classroom.traverse((o) => {
  const mesh = o as THREE.Mesh;
  if (!mesh.isMesh) return;
  const tier = (mesh.userData.wireTier as "structure" | "furniture" | "accent" | undefined) ?? "furniture";
  fakeBindings.push({ mesh, normal: mesh.material, wire: fakeWireMats[tier] });
});
let fakeWireframeActive = false;
function applyFakeWireframe(progress: number): void {
  const p = THREE.MathUtils.clamp(progress, 0, 1);
  const active = p > 0.001;
  if (active !== fakeWireframeActive) {
    fakeWireframeActive = active;
    for (const b of fakeBindings) b.mesh.material = active ? b.wire : b.normal;
  }
  let base = 0;
  if (p <= 0.25) base = 0.38 * Math.pow(p / 0.25, 0.6);
  else if (p < 0.85) {
    const t = (p - 0.25) / 0.6;
    base = 0.38 * (1 - t * t * (3 - 2 * t));
  }
  const show = base > 0.0005;
  fakeWireMats.structure.visible = show;
  fakeWireMats.furniture.visible = show;
  fakeWireMats.accent.visible = show;
  fakeWireMats.structure.opacity = base * 0.55;
  fakeWireMats.furniture.opacity = base * 0.86;
  fakeWireMats.accent.opacity = Math.min(1, base * 1.16);
}

// --- sample + morph --------------------------------------------------------
// make sure the heavy CJK weight is decoded before rasterizing the title
const tFont0 = performance.now();
await prepareTitleFont(undefined, 900, "核心功能");
const fontMs = performance.now() - tFont0;
const maskProbe = renderTextMask("核心功能", { fontWeight: 900 });
console.log(
  `[particles-dev] font ready ${fontMs.toFixed(1)} ms · mask ${maskProbe?.metrics.canvasWidth}x${maskProbe?.metrics.canvasHeight}` +
    ` ink ${maskProbe?.metrics.inkWidth.toFixed(0)}x${maskProbe?.metrics.inkHeight.toFixed(0)} px (${maskProbe?.pixelCount} on, ${maskProbe?.edgeCount} edge)`,
);

const tSample0 = performance.now();
const samples = sampleObject3D(classroom, PARTICLE_COUNT, { seed: 7 });
const tSample1 = performance.now();

/** steps-3d 粒子化参数（截图默认按它来，等于实机效果；28k 稀疏颗粒 + 放大点径/光晕保持饱满） */
const DECK_PARAMS = {
  textFraction: 0.9,
  size: 0.088,
  minSize: 0.0032,
  maxSize: 0.020,
};
let useDeckParams = true;

function morphOptions(source: SampleSourceLike): Parameters<typeof createParticleMorph>[0] {
  return {
    count: PARTICLE_COUNT,
    source,
    text: "核心功能",
    camera,
    seed: 20251217,
    ...(useDeckParams ? DECK_PARAMS : {}),
  };
}

let morph = createParticleMorph(morphOptions(samples));
scene.add(morph.object3D);
const tMorph1 = performance.now();
console.log(
  `[particles-dev] sampleObject3D(${PARTICLE_COUNT}) ${(tSample1 - tSample0).toFixed(1)} ms · ` +
    `createParticleMorph ${(tMorph1 - tSample1).toFixed(1)} ms`,
);

// --- optional: the real classroom module as the particle source ------------
// (dev-only integration check; the deck gets the source from the step code)
type SampleSourceLike = { positions: Float32Array; colors?: Float32Array };
type CameraPoseLike = {
  position: THREE.Vector3;
  quaternion: THREE.Quaternion;
  target: THREE.Vector3;
  fov: number;
};
type RealClassroom = {
  object3D: THREE.Object3D;
  materials: { all: THREE.Material[] };
  populate?(factory: unknown, opts?: { occupancy?: number; seed?: number }): void;
  setWireframeTransition?(progress: number): void;
  setDissolve?(progress: number): void;
  getCameraPreset?(name: string, fovDeg?: number, aspect?: number): CameraPoseLike;
  update?(dt: number, t: number): void;
  dispose?(): void;
};
let realClassroom: RealClassroom | null = null;
let realState: SampleSourceLike | null = null;
let sourceKind: "fake" | "real" = "fake";

function rebuildMorph(source: SampleSourceLike): void {
  scene.remove(morph.object3D);
  morph.dispose();
  morph = createParticleMorph(morphOptions(source));
  scene.add(morph.object3D);
  setProgress(progress);
}

/** stepped camera nudge for parallax screenshots (yaw/pitch in degrees) */
function nudgeCamera(yawDeg: number, pitchDeg: number, dolly = 0): void {
  const offset = camera.position.clone().sub(controls.target);
  const spherical = new THREE.Spherical().setFromVector3(offset);
  spherical.theta += THREE.MathUtils.degToRad(yawDeg);
  spherical.phi = THREE.MathUtils.clamp(spherical.phi - THREE.MathUtils.degToRad(pitchDeg), 0.05, Math.PI - 0.05);
  spherical.radius = Math.max(0.5, spherical.radius + dolly);
  camera.position.copy(controls.target).add(new THREE.Vector3().setFromSpherical(spherical));
  camera.lookAt(controls.target);
  controls.update();
}

async function useRealClassroom(): Promise<boolean> {
  if (realClassroom) {
    classroom.visible = false;
    sourceKind = "real";
    return true;
  }
  try {
    const mod = (await import("../src/world/classroom/index")) as unknown as {
      createClassroom(opts?: { shadows?: boolean }): RealClassroom;
    };
    const figMod = (await import("../src/world/figures/index")) as unknown as {
      createClassroomFigureFactory(): unknown;
    };
    const t0 = performance.now();
    realClassroom = mod.createClassroom({ shadows: false });
    scene.add(realClassroom.object3D);
    // populate students + teacher exactly like steps-3d does, so the weighted
    // sampleObject3D cloud includes the seated figures
    realClassroom.populate?.(figMod.createClassroomFigureFactory(), { occupancy: 0.82, seed: 7 });
    const t1 = performance.now();
    // use the same weighted sampleObject3D path as steps-3d (not classroom's own area sampler)
    const pts = sampleObject3D(realClassroom.object3D, PARTICLE_COUNT, { seed: 7 });
    realState = { positions: pts.positions, colors: pts.colors };
    const t2 = performance.now();
    console.log(
      `[particles-dev] real classroom: create+populate ${(t1 - t0).toFixed(1)} ms · sampleObject3D(${PARTICLE_COUNT}) ${(t2 - t1).toFixed(1)} ms`,
    );
    classroom.visible = false;
    sourceKind = "real";
    // camera space is up to the classroom module: adopt its hall-wide pose
    if (realClassroom.getCameraPreset) {
      try {
        const pose = realClassroom.getCameraPreset("hallWide", camera.fov, camera.aspect);
        camera.position.copy(pose.position);
        camera.quaternion.copy(pose.quaternion);
        camera.fov = pose.fov;
        camera.updateProjectionMatrix();
        controls.target.copy(pose.target);
        controls.update();
      } catch (err) {
        console.warn("[particles-dev] hallWide preset unavailable", err);
      }
    }
    rebuildMorph({ positions: pts.positions, colors: pts.colors });
    return true;
  } catch (err) {
    console.error("[particles-dev] real classroom unavailable", err);
    realClassroom = null;
    return false;
  }
}

function useFakeClassroom(): void {
  if (realClassroom) realClassroom.object3D.visible = false;
  classroom.visible = classroomToggle.checked;
  sourceKind = "fake";
  camera.position.set(0.4, 2.5, 8.6);
  controls.target.set(0, 1.5, -1.2);
  camera.lookAt(controls.target);
  controls.update();
  rebuildMorph(samples);
}

// --- UI / state ------------------------------------------------------------
let progress = 0;
let playing = false;
let playTime = 0;
let lastSliderWrite = -1;

/**
 * 教室线框进度 w 与粒子进度 p 的同步映射：
 *   0.00–0.06 : 世界本体原地转化为半透明淡蓝线框（w 0→0.25 达到峰值 ~0.38）
 *   0.06–0.30 : 粒子从线框本体逐点浮起，线框随粒子脱离优雅渐隐（w 0.25→0.85 → 0）
 *   >= 0.30   : 线框完全淡隐，可隐藏教室本体
 */
function classroomTransitionValue(p: number): number {
  if (p <= 0) return 0;
  if (p < 0.06) return 0.25 * (p / 0.06);
  if (p < 0.30) return 0.25 + 0.6 * ((p - 0.06) / 0.24);
  return 0.85;
}

function setProgress(p: number): void {
  progress = THREE.MathUtils.clamp(p, 0, 1);
  morph.setProgress(progress);
  // particles self-emerge on the surface via their spatial scatter delay, so the
  // global opacity stays 1; the classroom transforms into wireframe then fades
  morph.setOpacity(1);
  const w = classroomTransitionValue(progress);
  if (sourceKind === "real" && realClassroom) {
    if (realClassroom.setWireframeTransition) realClassroom.setWireframeTransition(w);
    else realClassroom.setDissolve?.(w);
    realClassroom.object3D.visible = w < 0.85;
  } else {
    applyFakeWireframe(w);
    classroom.visible = classroomToggle.checked && w < 0.85;
  }
  if (Math.abs(progress - lastSliderWrite) > 1e-3) {
    lastSliderWrite = progress;
    progressInput.value = String(Math.round(progress * 1000));
    pval.textContent = progress.toFixed(3);
  }
}

function progressCurve(u: number): number {
  // three phases of a 3.5s transition:
  //   0–0.30 : emerge in place from the blue wireframe world (p 0 → 0.22)
  //   0.30–0.62 : vortex dispersal (p 0.22 → 0.58)
  //   0.62–1 : condense into the title (p 0.58 → 1)
  if (u < 0.30) {
    const t = u / 0.30;
    return 0.22 * (1 - Math.pow(1 - t, 1.5));
  }
  if (u < 0.62) {
    const t = (u - 0.30) / 0.32;
    return 0.22 + 0.36 * (t * t * (3 - 2 * t));
  }
  const t = (u - 0.62) / 0.38;
  return 0.58 + 0.42 * (1 - Math.pow(1 - t, 2.1));
}

function play(): void {
  playing = true;
  playTime = 0;
  playButton.textContent = "▶ 播放中…";
}

progressInput.addEventListener("input", () => {
  playing = false;
  playButton.textContent = "▶ 播放 3.5s";
  setProgress(Number(progressInput.value) / 1000);
});
playButton.addEventListener("click", play);
classroomToggle.addEventListener("change", () => setProgress(progress));
realClassroomToggle.addEventListener("change", async () => {
  if (realClassroomToggle.checked) {
    const ok = await useRealClassroom();
    if (!ok) {
      realClassroomToggle.checked = false;
      realClassroomToggle.disabled = true;
    }
  } else {
    useFakeClassroom();
  }
  setProgress(progress);
});
orbitToggle.addEventListener("change", () => {
  controls.enabled = orbitToggle.checked;
});

// --- loop ------------------------------------------------------------------
let lastFrame = performance.now();
let elapsed = 0;
const frameTimes: number[] = [];
const updateTimes: number[] = [];
let fps = 0;

function tick(now: number): void {
  const dt = Math.min(0.05, (now - lastFrame) / 1000);
  lastFrame = now;
  elapsed += dt;
  frameTimes.push(dt * 1000);
  if (frameTimes.length > 120) frameTimes.shift();
  const avg = frameTimes.reduce((a, b) => a + b, 0) / frameTimes.length;
  fps = 1000 / Math.max(avg, 0.01);

  if (playing) {
    playTime += dt;
    const u = Math.min(1, playTime / DURATION);
    setProgress(progressCurve(u));
    if (u >= 1) {
      playing = false;
      playButton.textContent = "▶ 播放 3.5s";
    }
  }

  if (controls.enabled) controls.update();
  if (sourceKind === "real" && realClassroom) realClassroom.update?.(dt, elapsed);
  const tUpdate0 = performance.now();
  morph.update(dt, elapsed);
  const updateMs = performance.now() - tUpdate0;
  updateTimes.push(updateMs);
  if (updateTimes.length > 120) updateTimes.shift();
  renderer.render(scene, camera);

  hud.textContent = [
    `fx-particles · ${PARTICLE_COUNT.toLocaleString()} particles (${morph.textParticleCount.toLocaleString()} on text)`,
    `progress ${progress.toFixed(3)}   fps ${fps.toFixed(0)}   frame ${avg.toFixed(2)} ms`,
    `camera fov ${camera.fov.toFixed(0)}   dpr ${renderer.getPixelRatio().toFixed(2)}`,
  ].join("\n");

  requestAnimationFrame(tick);
}

function resize(): void {
  camera.aspect = window.innerWidth / window.innerHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(window.innerWidth, window.innerHeight, false);
}
window.addEventListener("resize", resize);

setProgress(0);
requestAnimationFrame(tick);

// debug hooks for screenshots / automation
declare global {
  interface Window {
    __ready?: boolean;
  }
}

const debugApi = {
  setProgress,
  play,
  get morph() {
    return morph;
  },
  /** rasterized glyph mask (for the docs self-check: textmask.png) */
  dumpTextMask: () => {
    const mask = renderTextMask("核心功能", { fontWeight: 900 });
    if (!mask) return null;
    const out = document.createElement("canvas");
    out.width = mask.canvas.width;
    out.height = mask.canvas.height;
    const ctx = out.getContext("2d")!;
    // dark background so the white ink reads in a screenshot
    ctx.fillStyle = "#0a0d12";
    ctx.fillRect(0, 0, out.width, out.height);
    ctx.drawImage(mask.canvas, 0, 0);
    return { dataUrl: out.toDataURL("image/png"), metrics: mask.metrics, pixelCount: mask.pixelCount, edgeCount: mask.edgeCount };
  },
  useRealClassroom,
  useFakeClassroom,
  nudgeCamera,
  setDeckParams: (value: boolean) => {
    useDeckParams = value;
    rebuildMorph(sourceKind === "real" && realClassroom ? { positions: realState!.positions, colors: realState!.colors } : samples);
  },
  samples,
  camera,
  renderer,
  perf: () => ({
    avgMs: frameTimes.reduce((a, b) => a + b, 0) / Math.max(1, frameTimes.length),
    updateMs: updateTimes.reduce((a, b) => a + b, 0) / Math.max(1, updateTimes.length),
    fps,
    samples: frameTimes.length,
  }),
};
(window as unknown as { __app: typeof debugApi }).__app = debugApi;
window.__ready = true;
console.log(`[particles-dev] sampled ${samples.positions.length / 3} points, ${morph.textParticleCount} on text`);
