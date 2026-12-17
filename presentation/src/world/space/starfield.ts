/**
 * starfield.ts — sparse cold star background.
 *
 * Two point layers (faint field + a few brighter anchors), soft sprite texture,
 * tiny slow rotation for life and a faint parallax when a camera is supplied.
 */

import * as THREE from "three";
import { mulberry32 } from "../fx-particles/textMask";

export interface StarfieldOptions {
  /** faint field stars (default 3200) */
  count?: number;
  /** brighter anchor stars (default 90) */
  brightCount?: number;
  radiusMin?: number;
  radiusMax?: number;
  seed?: number;
}

export interface Starfield {
  object3D: THREE.Object3D;
  /** camera is optional; when passed, the sky drifts slightly to fake parallax */
  update(dt: number, t: number, camera?: THREE.Camera): void;
  dispose(): void;
}

function makeSpriteTexture(): THREE.Texture {
  const size = 64;
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext("2d")!;
  const g = ctx.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
  g.addColorStop(0, "rgba(255,255,255,1)");
  g.addColorStop(0.22, "rgba(255,255,255,0.92)");
  g.addColorStop(0.5, "rgba(255,255,255,0.28)");
  g.addColorStop(1, "rgba(255,255,255,0)");
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, size, size);
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

export function createStarfield(opts: StarfieldOptions = {}): Starfield {
  const count = Math.max(0, Math.floor(opts.count ?? 3200));
  const brightCount = Math.max(0, Math.floor(opts.brightCount ?? 90));
  const rMin = opts.radiusMin ?? 55;
  const rMax = opts.radiusMax ?? 130;
  const rng = mulberry32(opts.seed ?? 424242);

  const group = new THREE.Group();
  group.name = "starfield";

  const texture = makeSpriteTexture();
  const disposables: Array<{ dispose(): void }> = [texture];

  // cold palette: blue-white, ice, a rare pale accent
  const palette = [new THREE.Color("#dfe7f5"), new THREE.Color("#c3d2ea"), new THREE.Color("#9fb6d9"), new THREE.Color("#8fb3ff")];

  function buildLayer(n: number, size: number, opacity: number, brightness: number, jitter: number): THREE.Points | null {
    if (n <= 0) return null;
    const positions = new Float32Array(n * 3);
    const colors = new Float32Array(n * 3);
    const color = new THREE.Color();
    for (let i = 0; i < n; i++) {
      // even-ish distribution on a spherical shell
      const u = rng() * 2 - 1;
      const phi = rng() * Math.PI * 2;
      const s = Math.sqrt(Math.max(0, 1 - u * u));
      const r = rMin + Math.pow(rng(), 0.7) * (rMax - rMin);
      positions[i * 3] = Math.cos(phi) * s * r;
      positions[i * 3 + 1] = u * r;
      positions[i * 3 + 2] = Math.sin(phi) * s * r;

      color.copy(palette[Math.floor(rng() * palette.length)]!);
      color.multiplyScalar(brightness * (1 - jitter + rng() * jitter * 2));
      colors[i * 3] = color.r;
      colors[i * 3 + 1] = color.g;
      colors[i * 3 + 2] = color.b;
    }
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute("position", new THREE.BufferAttribute(positions, 3));
    geometry.setAttribute("color", new THREE.BufferAttribute(colors, 3));
    const material = new THREE.PointsMaterial({
      size,
      sizeAttenuation: false,
      map: texture,
      transparent: true,
      opacity,
      depthWrite: false,
      vertexColors: true,
      blending: THREE.AdditiveBlending,
    });
    disposables.push(geometry, material);
    const points = new THREE.Points(geometry, material);
    points.frustumCulled = false;
    points.renderOrder = -10;
    return points;
  }

  const faint = buildLayer(count, 2.0, 0.5, 0.72, 0.5);
  if (faint) group.add(faint);
  const bright = buildLayer(brightCount, 3.2, 0.8, 1.0, 0.35);
  if (bright) group.add(bright);

  const basePosition = new THREE.Vector3();
  let spin = 0;

  return {
    object3D: group,
    update(dt: number, _t: number, camera?: THREE.Camera) {
      spin += dt * 0.0016;
      group.rotation.y = spin;
      if (camera) {
        // 1.5% of the camera translation leaks into the sky: barely-there parallax
        basePosition.copy(camera.position).multiplyScalar(0.985);
        group.position.copy(basePosition);
      }
    },
    dispose() {
      for (const d of disposables) d.dispose();
      group.clear();
    },
  };
}
