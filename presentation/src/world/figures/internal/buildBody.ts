// Full procedural body pipeline: SDF field -> isosurface -> decimation (2 LODs) ->
// floor alignment, smooth normals and skin weights. Pure (three-free) so it can be
// generated and verified headlessly; the three layer only wraps the typed arrays.

import { canonicalBody, BONE_NAMES, type BoneName } from './proportions';
import { makeGroupedSdf, rasterizeFieldGrouped } from './sdf';
import { isosurface } from './isosurface';
import { decimate } from './qem';
import { computeSkinWeights } from './weights';
import type { Vec3 } from './math';

export interface BodyLodData {
	positions: Float32Array;
	indices: Uint32Array;
	normals: Float32Array;
	skinIndex: Uint8Array;
	skinWeight: Float32Array;
	/** bone axis endpoints in the (floor-aligned) body space */
	boneA: Vec3[];
	boneB: Vec3[];
	boneParent: Array<number>;
	boneNames: readonly BoneName[];
	/** bind-pose height after floor alignment */
	height: number;
}

export interface BodyBuildStats {
	cell: number;
	fieldDims: [number, number, number];
	fieldMs: number;
	isosurfaceMs: number;
	baseTris: number;
	heroTris: number;
	crowdTris: number;
	decimateHeroMs: number;
	decimateCrowdMs: number;
	totalMs: number;
}

export interface BodyBuildOptions {
	/** isosurface grid cell size in metres, default 0.0078 */
	cell?: number;
	/** hero LOD triangle target, default 6000 (only the close-up subject/teacher use it) */
	heroTris?: number;
	/** crowd LOD triangle target, default 850 (stays ≤1.2k for the whole crowd) */
	crowdTris?: number;
}

export interface BodyLods {
	hero: BodyLodData;
	crowd: BodyLodData;
	stats: BodyBuildStats;
}

/** Area-weighted vertex normals (fallback for degenerate SDF gradients). */
function computeNormals(positions: Float32Array, indices: Uint32Array): Float32Array {
	const normals = new Float32Array(positions.length);
	for (let t = 0; t < indices.length / 3; t++) {
		const ia = indices[t * 3] * 3;
		const ib = indices[t * 3 + 1] * 3;
		const ic = indices[t * 3 + 2] * 3;
		const e1x = positions[ib] - positions[ia];
		const e1y = positions[ib + 1] - positions[ia + 1];
		const e1z = positions[ib + 2] - positions[ia + 2];
		const e2x = positions[ic] - positions[ia];
		const e2y = positions[ic + 1] - positions[ia + 1];
		const e2z = positions[ic + 2] - positions[ia + 2];
		const nx = e1y * e2z - e1z * e2y;
		const ny = e1z * e2x - e1x * e2z;
		const nz = e1x * e2y - e1y * e2x;
		normals[ia] += nx;
		normals[ia + 1] += ny;
		normals[ia + 2] += nz;
		normals[ib] += nx;
		normals[ib + 1] += ny;
		normals[ib + 2] += nz;
		normals[ic] += nx;
		normals[ic + 1] += ny;
		normals[ic + 2] += nz;
	}
	for (let i = 0; i < normals.length; i += 3) {
		const l = Math.hypot(normals[i], normals[i + 1], normals[i + 2]);
		if (l > 1e-12) {
			normals[i] /= l;
			normals[i + 1] /= l;
			normals[i + 2] /= l;
		} else {
			normals[i + 1] = 1;
		}
	}
	return normals;
}

/**
 * Normals from the analytic body SDF gradient: the shading follows the *ideal* smooth
 * surface rather than the decimated facets, so even the 850-triangle crowd LOD shades
 * smoothly (the silhouette stays low-poly). Area-weighted normals are the fallback.
 */
/**
 * Normals from the analytic body SDF gradient: shading follows the *ideal* smooth
 * surface instead of the decimated facets, so even the 850-triangle crowd LOD shades
 * smoothly (only its silhouette stays low-poly).
 */
function computeSdfNormals(
	positions: Float32Array,
	indices: Uint32Array,
	sdf: (x: number, y: number, z: number) => number,
	h: number,
): Float32Array {
	const nv = positions.length / 3;
	const normals = new Float32Array(positions.length);
	let degenerate = 0;
	for (let v = 0; v < nv; v++) {
		const x = positions[v * 3];
		const y = positions[v * 3 + 1];
		const z = positions[v * 3 + 2];
		const gx = sdf(x + h, y, z) - sdf(x - h, y, z);
		const gy = sdf(x, y + h, z) - sdf(x, y - h, z);
		const gz = sdf(x, y, z + h) - sdf(x, y, z - h);
		const l = Math.hypot(gx, gy, gz);
		if (l > 1e-9) {
			normals[v * 3] = gx / l;
			normals[v * 3 + 1] = gy / l;
			normals[v * 3 + 2] = gz / l;
		} else {
			degenerate++;
		}
	}
	if (degenerate > 0) {
		const fallback = computeNormals(positions, indices);
		for (let v = 0; v < nv; v++) {
			if (normals[v * 3] === 0 && normals[v * 3 + 1] === 0 && normals[v * 3 + 2] === 0) {
				normals[v * 3] = fallback[v * 3];
				normals[v * 3 + 1] = fallback[v * 3 + 1];
				normals[v * 3 + 2] = fallback[v * 3 + 2];
			}
		}
	}
	return normals;
}

function finishLod(
	positions: Float32Array,
	indices: Uint32Array,
	body: ReturnType<typeof canonicalBody>,
	floorY: number,
	sdf: (x: number, y: number, z: number) => number,
): BodyLodData {
	const nv = positions.length / 3;
	// floor align
	for (let i = 0; i < nv; i++) positions[i * 3 + 1] -= floorY;
	let maxY = -Infinity;
	for (let i = 0; i < nv; i++) if (positions[i * 3 + 1] > maxY) maxY = positions[i * 3 + 1];
	// SDF gradient normals: smooth shading independent of the triangle count
	const normals = computeSdfNormals(positions, indices, sdf, 0.0035);
	const boneA: Vec3[] = [];
	const boneB: Vec3[] = [];
	const boneParent: number[] = [];
	const nameToIdx = new Map<BoneName, number>();
	body.bones.forEach((b, i) => nameToIdx.set(b.name, i));
	for (const b of body.bones) {
		boneA.push([b.a[0], b.a[1] - floorY, b.a[2]]);
		boneB.push([b.b[0], b.b[1] - floorY, b.b[2]]);
		boneParent.push(b.parent === null ? -1 : (nameToIdx.get(b.parent) ?? -1));
	}
	const { skinIndex, skinWeight } = computeSkinWeights(
		positions,
		indices,
		body.bones.map((b) => ({ name: b.name, a: [b.a[0], b.a[1] - floorY, b.a[2]] as Vec3, b: [b.b[0], b.b[1] - floorY, b.b[2]] as Vec3 })),
		{ core: 0.011, smoothIterations: 6, smoothStrength: 0.62 },
	);
	return {
		positions,
		indices,
		normals,
		skinIndex,
		skinWeight,
		boneA,
		boneB,
		boneParent,
		boneNames: BONE_NAMES,
		height: maxY,
	};
}

export function buildBodyLods(opts: BodyBuildOptions = {}): BodyLods {
	const tStart = performance.now();
	const cell = opts.cell ?? 0.0078;
	const heroTris = opts.heroTris ?? 6000;
	const crowdTris = opts.crowdTris ?? 850;
	const body = canonicalBody();

	const t0 = performance.now();
	const field = rasterizeFieldGrouped(body.prims, body.blend, cell);
	const sdf = makeGroupedSdf(body.prims, body.blend);
	const t1 = performance.now();
	const base = isosurface(field);
	const t2 = performance.now();

	const heroDec = decimate(base.positions, base.indices, { targetTris: heroTris, maxDrift: 3.5, maxError: 6e-5 });
	const t3 = performance.now();
	const crowdDec = decimate(heroDec.positions, heroDec.indices, { targetTris: crowdTris, maxDrift: 3.5, maxError: 6e-5 });
	const t4 = performance.now();

	// floor alignment offset from the hero mesh
	let minY = Infinity;
	for (let i = 0; i < heroDec.positions.length; i += 3) {
		if (heroDec.positions[i + 1] < minY) minY = heroDec.positions[i + 1];
	}
	let crowdMinY = Infinity;
	for (let i = 0; i < crowdDec.positions.length; i += 3) {
		if (crowdDec.positions[i + 1] < crowdMinY) crowdMinY = crowdDec.positions[i + 1];
	}

	const hero = finishLod(heroDec.positions, heroDec.indices, body, minY, sdf);
	const crowd = finishLod(crowdDec.positions, crowdDec.indices, body, crowdMinY, sdf);

	return {
		hero,
		crowd,
		stats: {
			cell,
			fieldDims: [field.nx, field.ny, field.nz],
			fieldMs: t1 - t0,
			isosurfaceMs: t2 - t1,
			baseTris: base.indices.length / 3,
			heroTris: hero.indices.length / 3,
			crowdTris: crowd.indices.length / 3,
			decimateHeroMs: t3 - t2,
			decimateCrowdMs: t4 - t3,
			totalMs: performance.now() - tStart,
		},
	};
}

let cached: BodyLods | null = null;

/** Build (and cache) the shared body LODs. Generation is ~1s on a laptop CPU. */
export function getBodyLods(opts?: BodyBuildOptions): BodyLods {
	if (!cached) cached = buildBodyLods(opts);
	return cached;
}
