/**
 * createSpace.ts — the final beat: Earth from space, data cards drifting in.
 *
 * Owns the space group (globe + atmosphere + stars), camera presets and the
 * pull-out animation. Camera ownership stays with the caller: pass a camera in
 * the options and the space module will drive it during `flyIn()`; outside a
 * flight it never touches the camera.
 */

import * as THREE from "three";
import { createEarth } from "./earth";
import type { EarthHandle } from "./earth";
import { createStarfield } from "./starfield";
import type { Starfield } from "./starfield";
import { createSpaceLabel } from "./spaceLabel";
import type { SpaceLabel, SpaceLabelOptions } from "./spaceLabel";

export interface SpacePreset {
  position: THREE.Vector3;
  target: THREE.Vector3;
  quaternion: THREE.Quaternion;
  fov: number;
}

export interface SpaceOptions {
  /** camera driven by flyIn()/applyPreset(); required for flights */
  camera?: THREE.PerspectiveCamera;
  /** globe radius (world units, default 1) */
  radius?: number;
  /** land dot count (default 60000) */
  landDots?: number;
  /** star count (default 3200) */
  stars?: number;
  /** globe spin in rad/s (default 0 — static keeps label anchors calm) */
  earthRotation?: number;
  landmaskUrl?: string;
  /** DOM container for labels (default document.body) */
  container?: HTMLElement;
  seed?: number;
  /** direction from Earth center to the wide camera (before composition offsets) */
  viewDir?: [number, number, number];
  /** wide-shot camera distance in earth radii (default 5.0) */
  wideDistance?: number;
  /** wide-shot fov (default 40) */
  wideFov?: number;
  /** where the globe center sits in the wide frame, NDC (-0.36, -0.2 = left, lower) */
  wideNdc?: { x: number; y: number };
  /** close-up fov (default 42) */
  closeFov?: number;
  /** aspect assumed when composing presets (default 16/9) */
  aspect?: number;
}

export interface Space {
  object3D: THREE.Group;
  earth: EarthHandle;
  stars: Starfield;
  readonly cameraPresets: { wide: SpacePreset; close: SpacePreset };
  /** animate from `fromPosition` (default: the Shanghai close-up) to the wide shot */
  flyIn(fromPosition?: THREE.Vector3, duration?: number): Promise<void>;
  /** jump to a preset (no animation) */
  applyPreset(name: "wide" | "close"): void;
  /** register a label to be updated and auto-revealed at the end of flyIn */
  addLabel(label: SpaceLabel): void;
  /** create + register a label anchored on Shanghai by default */
  createLabel(main: string | number, sub: string, opts?: SpaceLabelOptions): SpaceLabel;
  update(dt: number, t: number, camera?: THREE.PerspectiveCamera): void;
  dispose(): void;
  readonly ready: Promise<void>;
  readonly flying: boolean;
}

const UP = new THREE.Vector3(0, 1, 0);

function geoNormal(latDeg: number, lonDeg: number): THREE.Vector3 {
  const lat = (latDeg * Math.PI) / 180;
  const lon = (lonDeg * Math.PI) / 180;
  const c = Math.cos(lat);
  return new THREE.Vector3(c * Math.cos(lon), Math.sin(lat), c * Math.sin(lon));
}

/**
 * Build a camera pose where the globe center projects to the requested NDC
 * point. Iterates because the look-at target feeds back into the camera basis.
 */
function composePreset(
  dir: THREE.Vector3,
  distance: number,
  ndcX: number,
  ndcY: number,
  fov: number,
  aspect: number,
): SpacePreset {
  const position = dir.clone().normalize().multiplyScalar(distance);
  const target = new THREE.Vector3();
  const camera = new THREE.PerspectiveCamera(fov, aspect, 0.01, 5000);
  const halfH = distance * Math.tan((fov * Math.PI) / 360);
  const halfW = halfH * aspect;
  for (let i = 0; i < 3; i++) {
    camera.position.copy(position);
    camera.lookAt(target);
    camera.updateMatrixWorld(true);
    const e = camera.matrixWorld.elements;
    const right = new THREE.Vector3(e[0]!, e[1]!, e[2]!);
    const up = new THREE.Vector3(e[4]!, e[5]!, e[6]!);
    target.set(0, 0, 0).addScaledVector(right, -ndcX * halfW).addScaledVector(up, -ndcY * halfH);
  }
  camera.position.copy(position);
  camera.lookAt(target);
  camera.updateMatrixWorld(true);
  return {
    position: position.clone(),
    target: target.clone(),
    quaternion: camera.quaternion.clone(),
    fov,
  };
}

export function createSpace(opts: SpaceOptions = {}): Space {
  const radius = opts.radius ?? 1;
  const aspect = opts.aspect ?? 16 / 9;
  const group = new THREE.Group();
  group.name = "space";

  const earth = createEarth({
    radius,
    landmaskUrl: opts.landmaskUrl,
    dotCount: opts.landDots,
    rotationSpeed: opts.earthRotation,
    seed: opts.seed,
  });

  const stars = createStarfield({ count: opts.stars, seed: opts.seed });
  group.add(stars.object3D, earth.object3D);

  // --- presets ------------------------------------------------------------
  // Shanghai normal; the wide camera sits roughly above the Pacific so Shanghai
  // lands right-of-center on the visible face (east reads on the left).
  const shanghai = geoNormal(31.23, 121.47);
  const east = new THREE.Vector3(-Math.sin((121.47 * Math.PI) / 180), 0, Math.cos((121.47 * Math.PI) / 180)).normalize();

  const viewDir = opts.viewDir
    ? new THREE.Vector3(...opts.viewDir).normalize()
    : shanghai.clone().add(new THREE.Vector3(-0.145, 0.012, -0.122)).normalize(); // toward the Pacific, slightly above
  const wide = composePreset(
    viewDir,
    (opts.wideDistance ?? 5.0) * radius,
    opts.wideNdc?.x ?? -0.36,
    opts.wideNdc?.y ?? -0.2,
    opts.wideFov ?? 40,
    aspect,
  );

  // close-up: a regional shot over the East China Sea looking back at Shanghai
  // (a dotted-continent globe only reads at regional scale, not at 200 km)
  const north = new THREE.Vector3(
    -Math.sin((31.23 * Math.PI) / 180) * Math.cos((121.47 * Math.PI) / 180),
    Math.cos((31.23 * Math.PI) / 180),
    -Math.sin((31.23 * Math.PI) / 180) * Math.sin((121.47 * Math.PI) / 180),
  ).normalize();
  const closePos = shanghai
    .clone()
    .multiplyScalar(1 + 0.30)
    .addScaledVector(east, 0.46)
    .addScaledVector(north, -0.17)
    .multiplyScalar(radius);
  const closeTarget = shanghai
    .clone()
    .addScaledVector(north, 0.03)
    .addScaledVector(east, -0.05)
    .multiplyScalar(radius);
  const closeCamera = new THREE.PerspectiveCamera(opts.closeFov ?? 42, aspect, 0.01, 5000);
  closeCamera.position.copy(closePos);
  closeCamera.lookAt(closeTarget);
  closeCamera.updateMatrixWorld(true);
  const close: SpacePreset = {
    position: closePos.clone(),
    target: closeTarget.clone(),
    quaternion: closeCamera.quaternion.clone(),
    fov: opts.closeFov ?? 42,
  };

  // --- flight state -------------------------------------------------------
  interface Flight {
    elapsed: number;
    duration: number;
    fromPosition: THREE.Vector3;
    fromQuaternion: THREE.Quaternion;
    fromFov: number;
    toPosition: THREE.Vector3;
    toQuaternion: THREE.Quaternion;
    toFov: number;
    resolve: () => void;
    labelsShown: number;
  }
  let flight: Flight | null = null;

  const labels: SpaceLabel[] = [];
  const ownedLabels = new Set<SpaceLabel>();
  const tmpDir = new THREE.Vector3();
  const tmpA = new THREE.Vector3();
  const tmpB = new THREE.Vector3();
  void tmpB;

  function applyPose(camera: THREE.PerspectiveCamera, position: THREE.Vector3, quaternion: THREE.Quaternion, fov: number): void {
    camera.position.copy(position);
    camera.quaternion.copy(quaternion);
    if (Math.abs(camera.fov - fov) > 1e-4) {
      camera.fov = fov;
      camera.updateProjectionMatrix();
    }
    camera.updateMatrixWorld(true);
  }

  const space: Space = {
    object3D: group,
    earth,
    stars,
    cameraPresets: { wide, close },
    get ready() {
      return earth.ready;
    },
    get flying() {
      return flight !== null;
    },
    applyPreset(name: "wide" | "close") {
      const camera = opts.camera;
      if (!camera) {
        console.warn("[space] applyPreset: no camera configured");
        return;
      }
      const preset = name === "wide" ? wide : close;
      applyPose(camera, preset.position, preset.quaternion, preset.fov);
    },
    flyIn(fromPosition?: THREE.Vector3, duration = 2.6): Promise<void> {
      const camera = opts.camera;
      if (!camera) {
        console.warn("[space] flyIn: no camera configured");
        return Promise.resolve();
      }
      if (flight) {
        flight.resolve();
        flight = null;
      }
      const from = fromPosition ? fromPosition.clone() : close.position.clone();
      const fromCamera = new THREE.PerspectiveCamera(close.fov, aspect, 0.01, 5000);
      fromCamera.position.copy(from);
      // orientation: if the caller gives a custom start, look at the globe first
      if (fromPosition) fromCamera.lookAt(0, 0, 0);
      else fromCamera.quaternion.copy(close.quaternion);
      fromCamera.updateMatrixWorld(true);

      return new Promise<void>((resolve) => {
        flight = {
          elapsed: 0,
          duration: Math.max(0.05, duration),
          fromPosition: from,
          fromQuaternion: fromCamera.quaternion.clone(),
          fromFov: close.fov,
          toPosition: wide.position.clone(),
          toQuaternion: wide.quaternion.clone(),
          toFov: wide.fov,
          resolve,
          labelsShown: 0,
        };
      });
    },
    addLabel(label: SpaceLabel) {
      if (!labels.includes(label)) labels.push(label);
    },
    createLabel(main: string | number, sub: string, labelOpts: SpaceLabelOptions = {}) {
      const label = createSpaceLabel(main, sub, {
        container: opts.container,
        anchor: earth.marker,
        ...labelOpts,
      });
      ownedLabels.add(label);
      space.addLabel(label);
      return label;
    },
    update(dt: number, t: number, camera?: THREE.PerspectiveCamera) {
      const cam = camera ?? opts.camera;
      earth.update(dt, t);
      stars.update(dt, t, cam);

      if (flight && cam) {
        flight.elapsed += dt;
        const k = Math.min(1, flight.elapsed / flight.duration);
        const ease = 1 - Math.pow(1 - k, 4);

        // pull out along a direction arc, distance eases faster than rotation
        tmpDir.copy(flight.fromPosition).normalize();
        tmpA.copy(flight.toPosition).normalize();
        tmpDir.lerp(tmpA, ease).normalize();
        const distFrom = flight.fromPosition.length();
        const distTo = flight.toPosition.length();
        const dist = distFrom + (distTo - distFrom) * ease;
        tmpB.copy(tmpDir).multiplyScalar(dist);

        cam.position.copy(tmpB);
        cam.quaternion.slerpQuaternions(flight.fromQuaternion, flight.toQuaternion, ease);
        const fov = flight.fromFov + (flight.toFov - flight.fromFov) * ease;
        if (Math.abs(cam.fov - fov) > 1e-4) {
          cam.fov = fov;
          cam.updateProjectionMatrix();
        }
        cam.updateMatrixWorld(true);

        // cards surface once the globe has settled into its wide composition
        if (k > 0.72) {
          while (flight.labelsShown < labels.length) {
            const idx = flight.labelsShown++;
            labels[idx]?.show(0.05 + idx * 0.18);
          }
        }
        if (k >= 1) {
          const resolve = flight.resolve;
          flight = null;
          resolve();
        }
      }

      if (cam) {
        for (const label of labels) label.update(dt, t, cam);
      }
    },
    dispose() {
      for (const label of ownedLabels) label.dispose();
      ownedLabels.clear();
      labels.length = 0;
      earth.dispose();
      stars.dispose();
      group.clear();
    },
  };

  return space;
}
