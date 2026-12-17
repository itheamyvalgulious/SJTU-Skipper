// Skin weight computation for the generated figure mesh.
//
// Weights are derived from the distance to each bone's capsule axis with a steep
// inverse-distance falloff (1/(d^2 + core^2)^2), which keeps joints tight while
// still blending across them, followed by Laplacian smoothing over the mesh graph
// (topological, so the hand never picks up thigh weights just because it hangs
// nearby). Finally the strongest 4 influences are kept and renormalised for the
// 4-bone GPU skinning limits.

import { vec3, type Vec3 } from './math';

export interface SkinBone {
	name: string;
	a: Vec3;
	b: Vec3;
}

export interface SkinWeights {
	/** 4 bone indices per vertex */
	skinIndex: Uint8Array;
	/** 4 weights per vertex (sums to 1) */
	skinWeight: Float32Array;
}

export interface WeightOptions {
	/** falloff power, default 4 (i.e. 1/(d^2+core^2)^2) */
	power?: number;
	/** softening core in metres, default 0.006 */
	core?: number;
	/** Laplacian smoothing passes, default 3 */
	smoothIterations?: number;
	/** smoothing strength 0..1, default 0.55 */
	smoothStrength?: number;
}

export function computeSkinWeights(
	positions: Float32Array,
	indices: Uint32Array,
	bones: SkinBone[],
	opts: WeightOptions = {},
): SkinWeights {
	const nv = positions.length / 3;
	const nb = bones.length;
	const core = opts.core ?? 0.006;
	const power = opts.power ?? 2; // applied to (d^2 + core^2)
	const smoothIterations = opts.smoothIterations ?? 3;
	const smoothStrength = opts.smoothStrength ?? 0.55;
	const core2 = core * core;

	// dense weights (nv x nb) — small enough for our meshes
	let weights = new Float32Array(nv * nb);
	for (let v = 0; v < nv; v++) {
		const p: Vec3 = [positions[v * 3], positions[v * 3 + 1], positions[v * 3 + 2]];
		const base = v * nb;
		let sum = 0;
		for (let b = 0; b < nb; b++) {
			const d2 = vec3.distSqToSegment(p, bones[b].a, bones[b].b);
			const w = 1 / Math.pow(d2 + core2, power);
			weights[base + b] = w;
			sum += w;
		}
		const inv = sum > 0 ? 1 / sum : 0;
		for (let b = 0; b < nb; b++) weights[base + b] *= inv;
	}

	// vertex adjacency (deduplicated)
	const nbrs: number[][] = new Array(nv);
	for (let v = 0; v < nv; v++) nbrs[v] = [];
	const seen = new Set<number>();
	for (let t = 0; t < indices.length / 3; t++) {
		const a = indices[t * 3];
		const b = indices[t * 3 + 1];
		const c = indices[t * 3 + 2];
		for (const [u, w] of [
			[a, b],
			[b, c],
			[c, a],
			[b, a],
			[c, b],
			[a, c],
		]) {
			const key = u * nv + w;
			if (!seen.has(key)) {
				seen.add(key);
				nbrs[u].push(w);
			}
		}
	}

	if (smoothIterations > 0) {
		let next = new Float32Array(nv * nb);
		for (let it = 0; it < smoothIterations; it++) {
			for (let v = 0; v < nv; v++) {
				const base = v * nb;
				const adj = nbrs[v];
				const k = adj.length;
				const invK = k > 0 ? 1 / k : 0;
				for (let b = 0; b < nb; b++) {
					let s = 0;
					for (let q = 0; q < k; q++) s += weights[adj[q] * nb + b];
					next[base + b] =
						weights[base + b] * (1 - smoothStrength) + s * invK * smoothStrength;
				}
				// renormalise
				let sum = 0;
				for (let b = 0; b < nb; b++) sum += next[base + b];
				const inv = sum > 0 ? 1 / sum : 0;
				for (let b = 0; b < nb; b++) next[base + b] *= inv;
			}
			const tmp = weights;
			weights = next;
			next = tmp;
		}
	}

	// keep the top 4 influences
	const skinIndex = new Uint8Array(nv * 4);
	const skinWeight = new Float32Array(nv * 4);
	const idx = new Array<number>(nb);
	for (let v = 0; v < nv; v++) {
		const base = v * nb;
		for (let b = 0; b < nb; b++) idx[b] = b;
		idx.sort((x, y) => weights[base + y] - weights[base + x]);
		let sum = 0;
		for (let q = 0; q < 4; q++) sum += weights[base + idx[q]];
		const inv = sum > 0 ? 1 / sum : 0;
		for (let q = 0; q < 4; q++) {
			skinIndex[v * 4 + q] = idx[q];
			skinWeight[v * 4 + q] = weights[base + idx[q]] * inv;
		}
	}
	return { skinIndex, skinWeight };
}
