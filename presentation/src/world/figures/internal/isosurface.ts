// Isosurface extraction for the smooth-union distance field.
//
// Hybrid of classic marching cubes and marching tetrahedra:
//  - every cell is polygonised with the (leaner, ~3 tris/cell) marching cubes table;
//  - any cell touching an *ambiguous* grid face (two opposite corners inside,
//    two outside — the configuration classic MC cannot resolve consistently) is
//    re-meshed with 6 marching tetrahedra, which have no ambiguous cases.
// Both meshers share one vertex cache keyed by the geometric identity of each cut
// point (grid edge / face diagonal / body diagonal), so the result is watertight:
// adjacent meshes connect identical cut points and every non-ambiguous shared face
// carries the same segment in both cells.
//
// Triangles are re-oriented at the end using the field gradient (outward winding).

import { fieldGradient } from './sdf';
import type { Field } from './sdf';
import { CORNER_XYZ, EDGE_CORNERS, TRI_TABLE } from './mcTables';

export interface MeshData {
	/** xyz interleaved */
	positions: Float32Array;
	/** triangle indices */
	indices: Uint32Array;
}

/** local cell corner index: x + 2y + 4z (also the MC table convention) */
const CORNER_OFF = CORNER_XYZ;

/** six tets per cell, all sharing the diagonal (0,0,0)-(1,1,1) (Freudenthal split) */
const TETS: ReadonlyArray<readonly [number, number, number, number]> = [
	[0, 1, 3, 7],
	[0, 3, 2, 7],
	[0, 2, 6, 7],
	[0, 6, 4, 7],
	[0, 4, 5, 7],
	[0, 5, 1, 7],
];

/** tet edge pairs (indices into the tet corner list 0..3) */
const TET_EDGES: ReadonlyArray<readonly [number, number]> = [
	[0, 1],
	[0, 2],
	[0, 3],
	[1, 2],
	[1, 3],
	[2, 3],
];

/** tet faces: 3 boundary edges in cyclic order (walk order for cut polygons) */
const TET_FACES: ReadonlyArray<readonly [number, number, number]> = [
	[0, 3, 1], // (0,1,2)
	[0, 4, 2], // (0,1,3)
	[1, 5, 2], // (0,2,3)
	[3, 5, 4], // (1,2,3)
];

/** faces touching each tet edge */
const EDGE_FACES: ReadonlyArray<readonly [number, number]> = [
	[0, 1],
	[0, 2],
	[1, 2],
	[0, 3],
	[1, 3],
	[2, 3],
];

export function isosurface(field: Field): MeshData {
	const { nx, ny, nz, cell, data } = field;
	const [minX, minY, minZ] = field.min;
	const sy = nx;
	const sz = nx * ny;
	const planeSize = nx * ny * nz;
	const cellBase = 7 * planeSize;

	const vertMap = new Map<number, number>();
	const positions: number[] = [];
	const indices: number[] = [];

	const cornerVal = new Float64Array(8);
	const cornerI = new Int32Array(8);
	const cornerJ = new Int32Array(8);
	const cornerK = new Int32Array(8);
	const edgeVert = new Int32Array(12);
	const cutIdx = new Int32Array(6);
	const faceEA = new Int32Array(4);
	const faceEB = new Int32Array(4);
	const tv = new Float64Array(4);
	const tcorner = new Int32Array(4);

	/**
	 * Get (or create) the cut vertex on the cell edge between cell corners ca/cb.
	 * All categories of cell edges are addressed by geometric identity so that
	 * different cells/tets sharing an edge map to the same vertex.
	 */
	const cutVertex = (i: number, j: number, k: number, ca: number, cb: number): number => {
		const oa = CORNER_OFF[ca];
		const ob = CORNER_OFF[cb];
		const loIsA =
			oa[0] !== ob[0] ? oa[0] < ob[0] : oa[1] !== ob[1] ? oa[1] < ob[1] : oa[2] < ob[2];
		const loCorner = loIsA ? ca : cb;
		const hiCorner = loIsA ? cb : ca;
		const oLo = CORNER_OFF[loCorner];
		const oHi = CORNER_OFF[hiCorner];
		const diffX = oLo[0] !== oHi[0];
		const diffY = oLo[1] !== oHi[1];
		const diffZ = oLo[2] !== oHi[2];
		const nDiff = (diffX ? 1 : 0) + (diffY ? 1 : 0) + (diffZ ? 1 : 0);
		const gi = i + oLo[0];
		const gj = j + oLo[1];
		const gk = k + oLo[2];
		// categories: 0..2 axis edges, 3..5 face diagonals, 6 body diagonal
		let cat: number;
		if (nDiff === 1) cat = diffX ? 0 : diffY ? 1 : 2;
		else if (nDiff === 2) cat = !diffX ? 3 : !diffY ? 4 : 5;
		else cat = 6;
		const key = cat * planeSize + (gi + gj * sy + gk * sz);
		let id = vertMap.get(key);
		if (id !== undefined) return id;
		const vLo = cornerVal[loCorner];
		const vHi = cornerVal[hiCorner];
		let tt = vLo / (vLo - vHi);
		if (!Number.isFinite(tt)) tt = 0.5;
		else if (tt < 0) tt = 0;
		else if (tt > 1) tt = 1;
		id = positions.length / 3;
		positions.push(
			minX + (gi + tt * (oHi[0] - oLo[0])) * cell,
			minY + (gj + tt * (oHi[1] - oLo[1])) * cell,
			minZ + (gk + tt * (oHi[2] - oLo[2])) * cell,
		);
		vertMap.set(key, id);
		return id;
	};

	// ---- pass 1: mark cells that touch an ambiguous grid face (4 cut edges) ----
	const useMT = new Uint8Array((nx - 1) * (ny - 1) * (nz - 1));
	const cxCount = nx - 1;
	const cyCount = ny - 1;
	const czCount = nz - 1;
	// a face is ambiguous when its 4 corner signs alternate around the loop (4 transitions)
	const markFace = (
		i: number,
		j: number,
		k: number,
		axis: number,
		s0: boolean,
		s1: boolean,
		s2: boolean,
		s3: boolean,
	) => {
		const transitions =
			(s0 !== s1 ? 1 : 0) + (s1 !== s2 ? 1 : 0) + (s2 !== s3 ? 1 : 0) + (s3 !== s0 ? 1 : 0);
		if (transitions !== 4) return;
		if (axis === 0) {
			if (i - 1 >= 0 && i - 1 < cxCount) useMT[i - 1 + j * cxCount + k * cxCount * cyCount] = 1;
			if (i < cxCount) useMT[i + j * cxCount + k * cxCount * cyCount] = 1;
		} else if (axis === 1) {
			if (j - 1 >= 0 && j - 1 < cyCount) useMT[i + (j - 1) * cxCount + k * cxCount * cyCount] = 1;
			if (j < cyCount) useMT[i + j * cxCount + k * cxCount * cyCount] = 1;
		} else {
			if (k - 1 >= 0 && k - 1 < czCount) useMT[i + j * cxCount + (k - 1) * cxCount * cyCount] = 1;
			if (k < czCount) useMT[i + j * cxCount + k * cxCount * cyCount] = 1;
		}
	};
	for (let i = 0; i < nx; i++) {
		for (let j = 0; j < ny - 1; j++) {
			for (let k = 0; k < nz - 1; k++) {
				// face normal x at grid plane i: corners (i,j,k),(i,j+1,k),(i,j+1,k+1),(i,j,k+1)
				const s0 = data[i + j * sy + k * sz] < 0;
				const s1 = data[i + (j + 1) * sy + k * sz] < 0;
				const s2 = data[i + (j + 1) * sy + (k + 1) * sz] < 0;
				const s3 = data[i + j * sy + (k + 1) * sz] < 0;
				markFace(i, j, k, 0, s0, s1, s2, s3);
			}
		}
	}
	for (let j = 0; j < ny; j++) {
		for (let i = 0; i < nx - 1; i++) {
			for (let k = 0; k < nz - 1; k++) {
				const s0 = data[i + j * sy + k * sz] < 0;
				const s1 = data[i + 1 + j * sy + k * sz] < 0;
				const s2 = data[i + 1 + j * sy + (k + 1) * sz] < 0;
				const s3 = data[i + j * sy + (k + 1) * sz] < 0;
				markFace(i, j, k, 1, s0, s1, s2, s3);
			}
		}
	}
	for (let k = 0; k < nz; k++) {
		for (let i = 0; i < nx - 1; i++) {
			for (let j = 0; j < ny - 1; j++) {
				const s0 = data[i + j * sy + k * sz] < 0;
				const s1 = data[i + 1 + j * sy + k * sz] < 0;
				const s2 = data[i + 1 + (j + 1) * sy + k * sz] < 0;
				const s3 = data[i + (j + 1) * sy + k * sz] < 0;
				markFace(i, j, k, 2, s0, s1, s2, s3);
			}
		}
	}

	// ---- pass 2: polygonise surface cells ----
	for (let k = 0; k < nz - 1; k++) {
		const baseZ = k * sz;
		for (let j = 0; j < ny - 1; j++) {
			const baseY = baseZ + j * sy;
			for (let i = 0; i < nx - 1; i++) {
				let anyNeg = false;
				let anyPos = false;
				let cubeindex = 0;
				for (let c = 0; c < 8; c++) {
					const o = CORNER_OFF[c];
					const gi = i + o[0];
					const gj = j + o[1];
					const gk = k + o[2];
					const v = data[gi + gj * sy + gk * sz];
					cornerVal[c] = v;
					cornerI[c] = gi;
					cornerJ[c] = gj;
					cornerK[c] = gk;
					if (v < 0) {
						anyNeg = true;
						cubeindex |= 1 << c;
					} else anyPos = true;
				}
				if (!(anyNeg && anyPos)) continue;

				const mtFlag = useMT[i + j * cxCount + k * cxCount * cyCount] === 1;

				if (!mtFlag) {
					// marching cubes
					edgeVert.fill(-1);
					const off = cubeindex * 16;
					for (let q = 0; q < 16; q += 3) {
						const e0 = TRI_TABLE[off + q];
						if (e0 < 0) break;
						const e1 = TRI_TABLE[off + q + 1];
						const e2 = TRI_TABLE[off + q + 2];
						let v0 = edgeVert[e0];
						if (v0 < 0) {
							const ec = EDGE_CORNERS[e0];
							v0 = cutVertex(i, j, k, ec[0], ec[1]);
							edgeVert[e0] = v0;
						}
						let v1 = edgeVert[e1];
						if (v1 < 0) {
							const ec = EDGE_CORNERS[e1];
							v1 = cutVertex(i, j, k, ec[0], ec[1]);
							edgeVert[e1] = v1;
						}
						let v2 = edgeVert[e2];
						if (v2 < 0) {
							const ec = EDGE_CORNERS[e2];
							v2 = cutVertex(i, j, k, ec[0], ec[1]);
							edgeVert[e2] = v2;
						}
						indices.push(v0, v1, v2);
					}
					continue;
				}

				// marching tetrahedra (ambiguous neighbourhood)
				for (let t = 0; t < 6; t++) {
					const tc = TETS[t];
					const v0 = cornerVal[tc[0]];
					const v1 = cornerVal[tc[1]];
					const v2 = cornerVal[tc[2]];
					const v3 = cornerVal[tc[3]];
					const s0 = v0 < 0 ? 1 : 0;
					const s1 = v1 < 0 ? 1 : 0;
					const s2 = v2 < 0 ? 1 : 0;
					const s3 = v3 < 0 ? 1 : 0;
					const mask = s0 | (s1 << 1) | (s2 << 2) | (s3 << 3);
					if (mask === 0 || mask === 15) continue;

					tv[0] = v0;
					tv[1] = v1;
					tv[2] = v2;
					tv[3] = v3;
					tcorner[0] = tc[0];
					tcorner[1] = tc[1];
					tcorner[2] = tc[2];
					tcorner[3] = tc[3];

					cutIdx.fill(-1);
					for (let e = 0; e < 6; e++) {
						const a = TET_EDGES[e][0];
						const b = TET_EDGES[e][1];
						if ((tv[a] < 0) === (tv[b] < 0)) continue;
						cutIdx[e] = cutVertex(i, j, k, tcorner[a], tcorner[b]);
					}

					faceEA.fill(-1);
					faceEB.fill(-1);
					let mixedFaces = 0;
					for (let f = 0; f < 4; f++) {
						const fe = TET_FACES[f];
						let first = -1;
						for (let q = 0; q < 3; q++) {
							const e = fe[q];
							if (cutIdx[e] >= 0) {
								if (first < 0) first = e;
								else {
									faceEA[f] = first;
									faceEB[f] = e;
									mixedFaces++;
									break;
								}
							}
						}
					}
					if (mixedFaces < 3) continue;

					let startEdge = -1;
					for (let e = 0; e < 6; e++) {
						if (cutIdx[e] >= 0) {
							startEdge = e;
							break;
						}
					}
					if (startEdge < 0) continue;
					let curFace = -1;
					const ef = EDGE_FACES[startEdge];
					if (faceEA[ef[0]] >= 0) curFace = ef[0];
					else if (faceEA[ef[1]] >= 0) curFace = ef[1];
					if (curFace < 0) continue;

					const poly: number[] = [];
					let curEdge = startEdge;
					for (let guard = 0; guard < 5; guard++) {
						poly.push(cutIdx[curEdge]);
						const nextEdge = faceEA[curFace] === curEdge ? faceEB[curFace] : faceEA[curFace];
						if (nextEdge === startEdge) break;
						const nf = EDGE_FACES[nextEdge];
						const other = nf[0] === curFace ? nf[1] : nf[0];
						if (faceEA[other] < 0) break;
						curEdge = nextEdge;
						curFace = other;
					}
					for (let q = 1; q + 1 < poly.length; q++) {
						indices.push(poly[0], poly[q], poly[q + 1]);
					}
				}
			}
		}
	}

	// ---- pass 3: orient outward via gradient (degenerate slivers kept for watertightness) ----
	const out: number[] = [];
	for (let t = 0; t < indices.length / 3; t++) {
		const i0 = indices[t * 3] * 3;
		const i1 = indices[t * 3 + 1] * 3;
		const i2 = indices[t * 3 + 2] * 3;
		const ax = positions[i1] - positions[i0];
		const ay = positions[i1 + 1] - positions[i0 + 1];
		const az = positions[i1 + 2] - positions[i0 + 2];
		const bx = positions[i2] - positions[i0];
		const by = positions[i2 + 1] - positions[i0 + 1];
		const bz = positions[i2 + 2] - positions[i0 + 2];
		const nxv = ay * bz - az * by;
		const nyv = az * bx - ax * bz;
		const nzv = ax * by - ay * bx;
		if (nxv * nxv + nyv * nyv + nzv * nzv < 1e-16) {
			out.push(indices[t * 3], indices[t * 3 + 1], indices[t * 3 + 2]);
			continue;
		}
		const cx = (positions[i0] + positions[i1] + positions[i2]) / 3;
		const cy = (positions[i0 + 1] + positions[i1 + 1] + positions[i2 + 1]) / 3;
		const cz = (positions[i0 + 2] + positions[i1 + 2] + positions[i2 + 2]) / 3;
		const g = fieldGradient(field, cx, cy, cz);
		if (nxv * g[0] + nyv * g[1] + nzv * g[2] < 0) {
			out.push(indices[t * 3], indices[t * 3 + 2], indices[t * 3 + 1]);
		} else {
			out.push(indices[t * 3], indices[t * 3 + 1], indices[t * 3 + 2]);
		}
	}

	return { positions: new Float32Array(positions), indices: new Uint32Array(out) };
}
