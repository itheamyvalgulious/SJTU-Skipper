/**
 * sampleObject3D.ts — sample surface points (world space) from a scene graph.
 *
 * Supports Mesh / InstancedMesh / SkinnedMesh, material arrays + geometry groups,
 * per-vertex colors and instance colors.
 *
 * The default ("subject") weighting mode deliberately does NOT allocate points
 * purely by surface area: a classroom's floor/ceiling/walls would swallow most
 * of the budget while the desks, laptops, students, lectern and screen (the
 * silhouettes the eye actually reads) would get a few hundred points. Instead:
 *   - additive/multiply/transparent effect helpers (god rays, light pools,
 *     contact shadows, screen spills, sky/corridor backdrops, window glass) are
 *     skipped;
 *   - world-space area is damped with an exponent (default 0.62) so large
 *     meshes do not dominate;
 *   - classroom subjects get explicit multipliers (figures, hero laptop,
 *     desk/laptop rows, lectern, screen, whiteboards), room shell is damped.
 * Set `weighting: "area"` (and `skipEffects: false` if wanted) for the legacy
 * pure-area allocation, or supply `weights` / `weightFor` to override.
 */

import * as THREE from "three";
import { mulberry32 } from "./textMask";

export interface SurfaceSampleWeightInfo {
  /** mesh.name ("" when unnamed) */
  name: string;
  /** world-space surface area of the mesh, including instances */
  area: number;
  /** triangle count of the mesh (before stride) */
  triangles: number;
  /** instance count (1 for a plain Mesh) */
  instances: number;
  isInstanced: boolean;
  isSkinned: boolean;
}

export interface SurfaceSampleOptions {
  /** fallback color for materials without a `color` (default cool gray) */
  color?: THREE.ColorRepresentation;
  /** deterministic RNG seed */
  seed?: number;
  /** multiply material/vertex color by material.opacity (default true) */
  respectOpacity?: boolean;
  /** hard cap of triangles inspected for the area histogram (per mesh) */
  maxTrianglesPerMesh?: number;
  /**
   * "subject" (default): damp huge shell surfaces + boost classroom subjects so
   * the sparse particle cloud clearly outlines desks / students / laptops /
   * lectern / screen (the surfaces that turn into the blue wireframe world).
   * "area": legacy pure world-area allocation.
   */
  weighting?: "subject" | "area";
  /**
   * Exponent applied to each mesh's world area before allocation.
   * Default: 0.62 in subject mode, 1 (= legacy area) in area mode.
   */
  areaExponent?: number;
  /** Per-mesh-name weight overrides (exact `mesh.name` match), e.g. `{ frontScreen: 2 }`. 0 skips. */
  weights?: Record<string, number>;
  /** Custom per-mesh weight callback; overrides built-in name/fallback weights (0 skips). */
  weightFor?: (mesh: THREE.Mesh, info: SurfaceSampleWeightInfo) => number;
  /** Skip additive / multiply / transparent helper meshes (default true). */
  skipEffects?: boolean;
}

export interface SurfaceSamples {
  positions: Float32Array;
  colors: Float32Array;
}

interface MeshPlan {
  mesh: THREE.Mesh;
  /** triangle index list stayed below maxTrianglesPerMesh via stride */
  stride: number;
  triCount: number;
  area: number;
  count: number;
  /** sampling mass = area^exponent * keyWeight */
  mass: number;
  /** pre-computed skinned vertex positions (SkinnedMesh only) */
  skinned?: Float32Array;
}

const DEFAULT_COLOR = new THREE.Color("#8b93a5");
const _a = new THREE.Vector3();
const _b = new THREE.Vector3();
const _c = new THREE.Vector3();
const _ab = new THREE.Vector3();
const _ac = new THREE.Vector3();
const _v = new THREE.Vector3();
const _m4 = new THREE.Matrix4();

function collectMeshes(root: THREE.Object3D, out: THREE.Mesh[]): void {
  if (!root.visible) return;
  const mesh = root as THREE.Mesh;
  if ((mesh as { isMesh?: boolean }).isMesh) {
    const geo = mesh.geometry as THREE.BufferGeometry | undefined;
    if (geo && geo.getAttribute("position")) out.push(mesh);
  }
  for (const child of root.children) collectMeshes(child, out);
}

/** Triangle count of a geometry (index aware). */
function triangleCount(geometry: THREE.BufferGeometry): number {
  const index = geometry.getIndex();
  const pos = geometry.getAttribute("position");
  const verts = index ? index.count : pos.count;
  return Math.floor(verts / 3);
}

function readIndex(geometry: THREE.BufferGeometry, tri: number, stride: number): [number, number, number] {
  const index = geometry.getIndex();
  const t = tri * stride;
  if (index) return [index.getX(t * 3), index.getX(t * 3 + 1), index.getX(t * 3 + 2)];
  const base = t * 3;
  return [base, base + 1, base + 2];
}

/** World-space area of one triangle of a mesh (handles instances via count multiplier). */
function triangleWorldArea(
  mesh: THREE.Mesh,
  geometry: THREE.BufferGeometry,
  tri: number,
  stride: number,
  skinned: Float32Array | undefined,
): number {
  const [ia, ib, ic] = readIndex(geometry, tri, stride);
  const pos = geometry.getAttribute("position") as THREE.BufferAttribute;
  if (skinned) {
    _a.fromArray(skinned, ia * 3);
    _b.fromArray(skinned, ib * 3);
    _c.fromArray(skinned, ic * 3);
  } else {
    _a.fromBufferAttribute(pos, ia);
    _b.fromBufferAttribute(pos, ib);
    _c.fromBufferAttribute(pos, ic);
  }
  _ab.subVectors(_b, _a);
  _ac.subVectors(_c, _a);
  const local = _ab.cross(_ac).length() * 0.5;
  const s = mesh.matrixWorld.getMaxScaleOnAxis();
  return local * s * s;
}

function isInstanced(mesh: THREE.Mesh): mesh is THREE.InstancedMesh {
  return (mesh as { isInstancedMesh?: boolean }).isInstancedMesh === true;
}

function instanceCount(mesh: THREE.Mesh): number {
  return isInstanced(mesh) ? Math.max(1, mesh.count) : 1;
}

function materialColorForTriangle(mesh: THREE.Mesh, tri: number): THREE.Color | null {
  const material = mesh.material;
  if (!Array.isArray(material)) {
    const c = (material as { color?: THREE.Color }).color;
    return c ?? null;
  }
  const groups = mesh.geometry.groups;
  const start = tri * 3;
  let chosen = material[0];
  for (const group of groups) {
    if (start >= group.start && start < group.start + group.count) {
      chosen = material[group.materialIndex ?? 0] ?? chosen;
      break;
    }
  }
  return (chosen as { color?: THREE.Color }).color ?? null;
}

/** Helper meshes that should never consume solid-surface particles. */
const EFFECT_NAME = /godRay|lightPool|sunPatch|screenSpill|screenHalo|screenVignette|shadow|classroom_sky_|classroom_corridor_|windowGlass/i;

/** Built-in subject multipliers, tested in order (first match wins). */
const SUBJECT_WEIGHTS: Array<[RegExp, number]> = [
  // backdrop wall behind the projector screen — paired with the outer shell
  [/frontScreenWall/i, 0.12],
  // room shell: keep it present as context but stop it swallowing the budget
  [/classroom_walls|classroom_ceiling|classroom_floorBase/i, 0.08],
  // room shell trim
  [/classroom_windowFrames|classroom_doorFrames|classroom_acousticPanels|classroom_skirting/i, 0.35],
  [/classroom_tiers|classroom_tierNosing|classroom_stage/i, 0.45],
  // hero subjects: laptops / screens / figures / desks / lectern / whiteboards
  [/heroLaptop|heroScreen|lecternScreen|laptopBodies|laptopScreens/i, 2.8],
  [/frontScreen(?!Wall)|whiteboards|whiteboardFrames|lectern|microphone|stageEdgeLine/i, 2.0],
  [/figureBody|placeholderFigure|figure|^torso$|^head$|^legs$/i, 2.0],
  [/classroom_desks|classroom_deskPanels|classroom_chairs/i, 1.7],
  [/classroom_lightPanels|classroom_lightHousings|classroom_exitSign/i, 0.8],
];

function materialIsEffect(material: THREE.Material | THREE.Material[] | null | undefined): boolean {
  const list = Array.isArray(material) ? material : material ? [material] : [];
  if (list.length === 0) return false;
  let allEffects = true;
  for (const m of list) {
    const blending = (m as { blending?: number }).blending;
    const transparent = (m as { transparent?: boolean }).transparent === true;
    const opacity = (m as { opacity?: number }).opacity ?? 1;
    const isEffect =
      blending === THREE.AdditiveBlending ||
      blending === THREE.MultiplyBlending ||
      (transparent && opacity <= 0.02);
    if (!isEffect) {
      allEffects = false;
      break;
    }
  }
  return allEffects;
}

/** Built-in key weight (before area^exponent) for a mesh. */
function autoWeight(name: string, area: number, subjectMode: boolean): number {
  if (!subjectMode) return 1;
  for (const [pattern, weight] of SUBJECT_WEIGHTS) {
    if (pattern.test(name)) return weight;
  }
  // Unnamed / generic geometry (e.g. the lightweight dev classroom): huge
  // slabs are room shell, small/medium meshes are furniture, figures or props.
  if (area > 22) return 0.16;
  return 1.35;
}

function materialOpacityForTriangle(mesh: THREE.Mesh, tri: number): number {
  const material = mesh.material;
  if (!Array.isArray(material)) return material.opacity ?? 1;
  const groups = mesh.geometry.groups;
  const start = tri * 3;
  let chosen = material[0];
  for (const group of groups) {
    if (start >= group.start && start < group.start + group.count) {
      chosen = material[group.materialIndex ?? 0] ?? chosen;
      break;
    }
  }
  return chosen?.opacity ?? 1;
}

export function sampleObject3D(root: THREE.Object3D, n: number, opts: SurfaceSampleOptions = {}): SurfaceSamples {
  const total = Math.max(0, Math.floor(n));
  const out: SurfaceSamples = { positions: new Float32Array(total * 3), colors: new Float32Array(total * 3) };
  if (total === 0) return out;

  const rng = mulberry32(opts.seed ?? 1234);
  const fallback = new THREE.Color(opts.color ?? DEFAULT_COLOR);
  const maxTris = opts.maxTrianglesPerMesh ?? 200_000;
  const respectOpacity = opts.respectOpacity ?? true;
  const subjectMode = (opts.weighting ?? "subject") === "subject";
  const areaExponent = opts.areaExponent ?? (subjectMode ? 0.62 : 1);
  const skipEffects = opts.skipEffects ?? true;
  const nameOverrides = opts.weights;
  const weightFor = opts.weightFor;

  root.updateMatrixWorld(true);

  const meshes: THREE.Mesh[] = [];
  collectMeshes(root, meshes);
  if (meshes.length === 0) return out;

  // --- pass 1: plan -------------------------------------------------------
  const plans: MeshPlan[] = [];
  let totalMass = 0;
  for (const mesh of meshes) {
    const geometry = mesh.geometry as THREE.BufferGeometry;
    const triCount = triangleCount(geometry);
    if (triCount <= 0) continue;
    const name = mesh.name ?? "";
    if (skipEffects && (EFFECT_NAME.test(name) || materialIsEffect(mesh.material))) continue;
    const stride = Math.max(1, Math.ceil(triCount / maxTris));
    const sampledTris = Math.floor((triCount + stride - 1) / stride);

    let skinned: Float32Array | undefined;
    const asSkinned = mesh as THREE.SkinnedMesh;
    const isSkinned = (asSkinned as { isSkinnedMesh?: boolean }).isSkinnedMesh === true;
    if (isSkinned) {
      const pos = geometry.getAttribute("position") as THREE.BufferAttribute;
      skinned = new Float32Array(pos.count * 3);
      const getVertex = (asSkinned as { getVertexPosition?: (i: number, t: THREE.Vector3) => THREE.Vector3 })
        .getVertexPosition;
      if (typeof getVertex === "function") {
        for (let i = 0; i < pos.count; i++) {
          asSkinned.getVertexPosition(i, _v);
          skinned[i * 3] = _v.x;
          skinned[i * 3 + 1] = _v.y;
          skinned[i * 3 + 2] = _v.z;
        }
      } else {
        for (let i = 0; i < pos.count; i++) {
          _v.fromBufferAttribute(pos, i);
          skinned[i * 3] = _v.x;
          skinned[i * 3 + 1] = _v.y;
          skinned[i * 3 + 2] = _v.z;
        }
      }
    }

    let area = 0;
    for (let t = 0; t < sampledTris; t++) area += triangleWorldArea(mesh, geometry, t, stride, skinned);
    const instances = instanceCount(mesh);
    area *= instances;
    if (area <= 0) continue;

    let keyWeight: number;
    if (nameOverrides && Object.prototype.hasOwnProperty.call(nameOverrides, name)) {
      keyWeight = nameOverrides[name]!;
    } else if (weightFor) {
      keyWeight = weightFor(mesh, {
        name,
        area,
        triangles: triCount,
        instances,
        isInstanced: isInstanced(mesh),
        isSkinned,
      });
    } else {
      keyWeight = autoWeight(name, area, subjectMode);
    }
    if (!Number.isFinite(keyWeight) || keyWeight <= 0) continue;

    const mass = Math.pow(area, areaExponent) * keyWeight;
    if (!Number.isFinite(mass) || mass <= 0) continue;

    plans.push({ mesh, stride, triCount, area, count: 0, mass, skinned });
    totalMass += mass;
  }
  if (totalMass <= 0 || plans.length === 0) return out;

  // --- pass 2: allocate counts (largest remainder) ------------------------
  let assigned = 0;
  for (const plan of plans) {
    const exact = (plan.mass / totalMass) * total;
    plan.count = Math.floor(exact);
    assigned += plan.count;
  }
  const remainders = plans
    .map((plan, i) => ({ i, rem: (plan.mass / totalMass) * total - plan.count }))
    .sort((p, q) => q.rem - p.rem);
  let cursor = 0;
  while (assigned < total && remainders.length > 0) {
    plans[remainders[cursor % remainders.length]!.i]!.count++;
    assigned++;
    cursor++;
  }

  // --- pass 3: sample -----------------------------------------------------
  let outIndex = 0;
  for (const plan of plans) {
    const { mesh, stride, skinned } = plan;
    if (plan.count <= 0) continue;
    const geometry = mesh.geometry as THREE.BufferGeometry;
    const sampledTris = Math.floor((plan.triCount + stride - 1) / stride);

    // cumulative area for triangle picking
    const cum = new Float64Array(sampledTris);
    {
      let acc = 0;
      for (let t = 0; t < sampledTris; t++) {
        acc += triangleWorldArea(mesh, geometry, t, stride, skinned);
        cum[t] = acc;
      }
      if (acc <= 0) continue;
    }

    const pos = geometry.getAttribute("position") as THREE.BufferAttribute;
    const colorAttr = geometry.getAttribute("color") as THREE.BufferAttribute | null;
    const colorNormalized = colorAttr ? colorAttr.normalized : false;
    const instanced = isInstanced(mesh);
    const instanceColor = instanced ? mesh.instanceColor : null;
    const instanceMatrix = instanced ? mesh.instanceMatrix : null;

    for (let s = 0; s < plan.count; s++) {
      // pick triangle
      const r = rng() * cum[sampledTris - 1]!;
      let lo = 0;
      let hi = sampledTris - 1;
      while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (cum[mid]! < r) lo = mid + 1;
        else hi = mid;
      }
      const tri = lo;
      const [ia, ib, ic] = readIndex(geometry, tri, stride);

      // barycentric
      const u = rng();
      const v = rng();
      const su = Math.sqrt(u);
      const w0 = 1 - su;
      const w1 = su * (1 - v);
      const w2 = su * v;

      // local position from (possibly skinned) vertices
      let lx: number;
      let ly: number;
      let lz: number;
      if (skinned) {
        lx = skinned[ia * 3]! * w0 + skinned[ib * 3]! * w1 + skinned[ic * 3]! * w2;
        ly = skinned[ia * 3 + 1]! * w0 + skinned[ib * 3 + 1]! * w1 + skinned[ic * 3 + 1]! * w2;
        lz = skinned[ia * 3 + 2]! * w0 + skinned[ib * 3 + 2]! * w1 + skinned[ic * 3 + 2]! * w2;
      } else {
        lx = pos.getX(ia) * w0 + pos.getX(ib) * w1 + pos.getX(ic) * w2;
        ly = pos.getY(ia) * w0 + pos.getY(ib) * w1 + pos.getY(ic) * w2;
        lz = pos.getZ(ia) * w0 + pos.getZ(ib) * w1 + pos.getZ(ic) * w2;
      }
      _v.set(lx, ly, lz);

      // instance transform
      let instanceId = 0;
      if (instanced && instanceMatrix) {
        instanceId = Math.min(mesh.count - 1, Math.floor(rng() * mesh.count));
        _v.applyMatrix4(_m4.fromArray(instanceMatrix.array as Float32Array, instanceId * 16));
      }
      _v.applyMatrix4(mesh.matrixWorld);

      out.positions[outIndex * 3] = _v.x;
      out.positions[outIndex * 3 + 1] = _v.y;
      out.positions[outIndex * 3 + 2] = _v.z;

      // color: material × vertex color × instance color × opacity
      const matColor = materialColorForTriangle(mesh, tri) ?? fallback;
      let cr = matColor.r;
      let cg = matColor.g;
      let cb = matColor.b;
      if (colorAttr) {
        const read = (i: number) => (colorNormalized ? colorAttr.getX(i) / 255 : colorAttr.getX(i));
        const readY = (i: number) => (colorNormalized ? colorAttr.getY(i) / 255 : colorAttr.getY(i));
        const readZ = (i: number) => (colorNormalized ? colorAttr.getZ(i) / 255 : colorAttr.getZ(i));
        cr *= read(ia) * w0 + read(ib) * w1 + read(ic) * w2;
        cg *= readY(ia) * w0 + readY(ib) * w1 + readY(ic) * w2;
        cb *= readZ(ia) * w0 + readZ(ib) * w1 + readZ(ic) * w2;
      }
      if (instanceColor) {
        cr *= instanceColor.getX(instanceId);
        cg *= instanceColor.getY(instanceId);
        cb *= instanceColor.getZ(instanceId);
      }
      if (respectOpacity) {
        const o = materialOpacityForTriangle(mesh, tri);
        if (o < 1) {
          cr *= 0.35 + 0.65 * o;
          cg *= 0.35 + 0.65 * o;
          cb *= 0.35 + 0.65 * o;
        }
      }

      out.colors[outIndex * 3] = cr;
      out.colors[outIndex * 3 + 1] = cg;
      out.colors[outIndex * 3 + 2] = cb;
      outIndex++;
    }
  }

  // If some samples were skipped (degenerate meshes) trim to actual count.
  if (outIndex < total) {
    return {
      positions: out.positions.slice(0, outIndex * 3),
      colors: out.colors.slice(0, outIndex * 3),
    };
  }
  return out;
}
