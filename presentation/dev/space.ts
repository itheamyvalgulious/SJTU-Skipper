/**
 * Dev page: world/space (Earth + stars + data cards).
 *
 * Starts on the wide composition so screenshots are deterministic; the bar
 * offers flyIn / close-up / countUp replay. Real GPU or swiftshader both work.
 */

import * as THREE from "three";
import { createSpace } from "../src/world/space";

const canvas = document.getElementById("gl") as HTMLCanvasElement;
const hud = document.getElementById("hud")!;
const flyButton = document.getElementById("flyin") as HTMLButtonElement;
const wideButton = document.getElementById("wide") as HTMLButtonElement;
const closeButton = document.getElementById("close") as HTMLButtonElement;
const replayButton = document.getElementById("replay") as HTMLButtonElement;
const labelsToggle = document.getElementById("labels") as HTMLInputElement;
const spinToggle = document.getElementById("spin") as HTMLInputElement;

const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, powerPreference: "high-performance" });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.5));
renderer.setSize(window.innerWidth, window.innerHeight, false);
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.0;
renderer.setClearColor(new THREE.Color("#02040a"), 1);

const scene = new THREE.Scene();
const camera = new THREE.PerspectiveCamera(40, window.innerWidth / window.innerHeight, 0.01, 4000);

const tCreate0 = performance.now();
const space = createSpace({
  camera,
  container: document.body,
  landDots: 60000,
  stars: 3400,
  earthRotation: 0,
});
scene.add(space.object3D);

// four data cards (real numbers; the integration worker can swap them)
const CARD_X = 292;
const cards = [
  space.createLabel(24, "完整笔记", { unit: "节", scale: 0.86, screenOffset: { x: CARD_X, y: -288 }, duration: 1.6 }),
  space.createLabel(3.3, "累计 Token（约）", {
    decimals: 1,
    unit: "亿",
    scale: 0.86,
    screenOffset: { x: CARD_X, y: -96 },
    duration: 2.0,
  }),
  space.createLabel(119, "分段笔记", { unit: "段", scale: 0.86, screenOffset: { x: CARD_X, y: 96 }, duration: 1.8 }),
  space.createLabel(34.4, "课堂转写", {
    decimals: 1,
    unit: "小时",
    scale: 0.86,
    screenOffset: { x: CARD_X, y: 288 },
    duration: 2.2,
  }),
];
const [cardNotes, cardTokens, cardSegments, cardHours] = cards;

space.applyPreset("wide");

// --- UI --------------------------------------------------------------------
flyButton.addEventListener("click", () => {
  void space.flyIn().then(() => {
    hud.dataset.note = "flyin done";
  });
});
wideButton.addEventListener("click", () => space.applyPreset("wide"));
closeButton.addEventListener("click", () => space.applyPreset("close"));
replayButton.addEventListener("click", () => {
  cardNotes.setValue(0);
  cardNotes.countUp(24, 1.6);
  cardTokens.setValue(0);
  cardTokens.countUp(3.3, 2.0);
  cardSegments.setValue(0);
  cardSegments.countUp(119, 1.8);
  cardHours.setValue(0);
  cardHours.countUp(34.4, 2.2);
});
labelsToggle.addEventListener("change", () => {
  if (labelsToggle.checked) {
    cards.forEach((card, i) => card.show(i * 0.1));
  } else {
    for (const card of cards) card.hide();
  }
});
spinToggle.addEventListener("change", () => {
  space.earth.setRotationSpeed(spinToggle.checked ? 0.012 : 0);
});

// --- loop ------------------------------------------------------------------
let lastFrame = performance.now();
let elapsed = 0;
const frameTimes: number[] = [];
const updateTimes: number[] = [];
let fps = 0;
let ready = false;

function tick(now: number): void {
  const dt = Math.min(0.05, (now - lastFrame) / 1000);
  lastFrame = now;
  elapsed += dt;
  frameTimes.push(dt * 1000);
  if (frameTimes.length > 180) frameTimes.shift();
  const avg = frameTimes.reduce((a, b) => a + b, 0) / frameTimes.length;
  fps = 1000 / Math.max(avg, 0.01);

  const tUpdate0 = performance.now();
  space.update(dt, elapsed, camera);
  updateTimes.push(performance.now() - tUpdate0);
  if (updateTimes.length > 120) updateTimes.shift();
  renderer.render(scene, camera);

  const marker = space.earth.markerWorldPosition();
  const p = marker.clone().project(camera);
  const px = (p.x * 0.5 + 0.5) * window.innerWidth;
  const py = (0.5 - p.y * 0.5) * window.innerHeight;

  hud.textContent = [
    `space · ${space.earth.dotCount.toLocaleString()} land dots · ${ready ? "ready" : "loading"}`,
    `fps ${fps.toFixed(0)}   frame ${avg.toFixed(2)} ms   flying ${space.flying ? "yes" : "no"}`,
    `shanghai @ ${px.toFixed(0)}, ${py.toFixed(0)} px   fov ${camera.fov.toFixed(1)}`,
  ].join("\n");

  requestAnimationFrame(tick);
}

function resize(): void {
  camera.aspect = window.innerWidth / window.innerHeight;
  camera.updateProjectionMatrix();
  renderer.setSize(window.innerWidth, window.innerHeight, false);
}
window.addEventListener("resize", resize);

requestAnimationFrame(tick);

// debug hooks for screenshots / automation
declare global {
  interface Window {
    __ready?: boolean;
  }
}

const debugApi = {
  space,
  camera,
  renderer,
  cards,
  showCards(opts: { final?: boolean } = { final: true }) {
    labelsToggle.checked = true;
    if (opts.final !== false) {
      cardNotes.setValue(24);
      cardTokens.setValue(3.3);
      cardSegments.setValue(119);
      cardHours.setValue(34.4);
    }
    cards.forEach((card, i) => card.show(i * 0.07));
  },
  hideCards() {
    labelsToggle.checked = false;
    for (const card of cards) card.hide();
  },
  perf: () => ({
    avgMs: frameTimes.reduce((a, b) => a + b, 0) / Math.max(1, frameTimes.length),
    updateMs: updateTimes.reduce((a, b) => a + b, 0) / Math.max(1, updateTimes.length),
    fps,
    samples: frameTimes.length,
  }),
  markerPx() {
    const p = space.earth.markerWorldPosition().clone().project(camera);
    return { x: (p.x * 0.5 + 0.5) * window.innerWidth, y: (0.5 - p.y * 0.5) * window.innerHeight };
  },
};
(window as unknown as { __app: typeof debugApi }).__app = debugApi;

space.ready
  .then(() => {
    ready = true;
    console.log(
      `[space-dev] createSpace + land dots: ${(performance.now() - tCreate0).toFixed(1)} ms ` +
        `(${space.earth.dotCount.toLocaleString()} dots)`,
    );
    flyButton.disabled = false;
    window.__ready = true;
    console.log(`[space-dev] ready · land dots ${space.earth.dotCount}`);
  })
  .catch((err) => console.error("[space-dev] ready failed", err));
