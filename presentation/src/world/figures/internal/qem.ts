// Quadric-error-metric mesh decimation (Garland & Heckbert style edge collapses).
//
// - no half-edge structure: per-vertex doubly linked lists of incident triangle
//   "slots" (slot = triangle * 3 + corner), O(1) link/unlink.
// - lazy binary heap of candidate collapses (error, v0, v1, version stamps).
// - topology safety: the link condition is required (a manifold interior edge may
//   only be collapsed when the two vertices share exactly the two opposite
//   neighbours); normal flips are rejected by a dot-product test.
// - the merged position is optimised from the summed quadric but clamped to
//   `maxDrift * edgeLength` around the edge midpoint, which keeps silhouettes
//   stable even at high reduction ratios.

export interface DecimateOptions {
	/** stop once the live triangle count reaches this */
	targetTris: number;
	/** stop when the cheapest remaining collapse has squared error above this (m^2) */
	maxError?: number;
	/** clamp for optimal vertex drift, measured in edge lengths */
	maxDrift?: number;
}

export interface DecimateResult {
	positions: Float32Array;
	indices: Uint32Array;
	/** number of performed collapses */
	collapses: number;
}

const MAX_DEGREE = 64;

export function decimate(
	positionsIn: ArrayLike<number>,
	indicesIn: ArrayLike<number>,
	opts: DecimateOptions,
): DecimateResult {
	const nv0 = positionsIn.length / 3;
	const nf0 = indicesIn.length / 3;
	const targetTris = Math.max(4, opts.targetTris | 0);
	const maxError = opts.maxError ?? Number.POSITIVE_INFINITY;
	const maxDrift = opts.maxDrift ?? 4;

	const pos = new Float64Array(nv0 * 3);
	for (let i = 0; i < pos.length; i++) pos[i] = positionsIn[i];
	const tri = new Int32Array(nf0 * 3);
	for (let i = 0; i < tri.length; i++) tri[i] = indicesIn[i];
	const tdel = new Uint8Array(nf0);
	const alive = new Uint8Array(nv0).fill(1);
	const ver = new Uint32Array(nv0);
	const quad = new Float64Array(nv0 * 10);

	// ---------- incident triangle lists ----------
	const vhead = new Int32Array(nv0).fill(-1);
	const snext = new Int32Array(nf0 * 3).fill(-1);
	const sprev = new Int32Array(nf0 * 3).fill(-1);
	const linkSlot = (slot: number) => {
		const v = tri[slot];
		const h = vhead[v];
		snext[slot] = h;
		sprev[slot] = -1;
		if (h >= 0) sprev[h] = slot;
		vhead[v] = slot;
	};
	const unlinkSlot = (slot: number) => {
		const v = tri[slot];
		const p = sprev[slot];
		const n = snext[slot];
		if (p >= 0) snext[p] = n;
		else vhead[v] = n;
		if (n >= 0) sprev[n] = p;
	};
	for (let t = 0; t < nf0; t++) {
		linkSlot(t * 3);
		linkSlot(t * 3 + 1);
		linkSlot(t * 3 + 2);
	}

	// ---------- per-vertex quadrics (area weighted planes) ----------
	for (let t = 0; t < nf0; t++) {
		const ia = tri[t * 3] * 3;
		const ib = tri[t * 3 + 1] * 3;
		const ic = tri[t * 3 + 2] * 3;
		const e1x = pos[ib] - pos[ia];
		const e1y = pos[ib + 1] - pos[ia + 1];
		const e1z = pos[ib + 2] - pos[ia + 2];
		const e2x = pos[ic] - pos[ia];
		const e2y = pos[ic + 1] - pos[ia + 1];
		const e2z = pos[ic + 2] - pos[ia + 2];
		let nx = e1y * e2z - e1z * e2y;
		let ny = e1z * e2x - e1x * e2z;
		let nz = e1x * e2y - e1y * e2x;
		const len = Math.hypot(nx, ny, nz);
		if (len < 1e-14) continue;
		const w = len * 0.5;
		nx /= len;
		ny /= len;
		nz /= len;
		const d = -(nx * pos[ia] + ny * pos[ia + 1] + nz * pos[ia + 2]);
		const q0 = w * nx * nx;
		const q1 = w * nx * ny;
		const q2 = w * nx * nz;
		const q3 = w * nx * d;
		const q4 = w * ny * ny;
		const q5 = w * ny * nz;
		const q6 = w * ny * d;
		const q7 = w * nz * nz;
		const q8 = w * nz * d;
		const q9 = w * d * d;
		for (const vi of [tri[t * 3], tri[t * 3 + 1], tri[t * 3 + 2]]) {
			const o = vi * 10;
			quad[o] += q0;
			quad[o + 1] += q1;
			quad[o + 2] += q2;
			quad[o + 3] += q3;
			quad[o + 4] += q4;
			quad[o + 5] += q5;
			quad[o + 6] += q6;
			quad[o + 7] += q7;
			quad[o + 8] += q8;
			quad[o + 9] += q9;
		}
	}

	// ---------- binary heap of collapses (lazy invalidation) ----------
	let hCap = 1 << 16;
	let hLen = 0;
	let hErr = new Float64Array(hCap);
	let hA = new Int32Array(hCap);
	let hB = new Int32Array(hCap);
	let hVA = new Uint32Array(hCap);
	let hVB = new Uint32Array(hCap);
	const growHeap = () => {
		hCap *= 2;
		const ne = new Float64Array(hCap);
		ne.set(hErr);
		hErr = ne;
		const na = new Int32Array(hCap);
		na.set(hA);
		hA = na;
		const nb = new Int32Array(hCap);
		nb.set(hB);
		hB = nb;
		const nva = new Uint32Array(hCap);
		nva.set(hVA);
		hVA = nva;
		const nvb = new Uint32Array(hCap);
		nvb.set(hVB);
		hVB = nvb;
	};
	const hSwap = (i: number, j: number) => {
		const e = hErr[i];
		hErr[i] = hErr[j];
		hErr[j] = e;
		const a = hA[i];
		hA[i] = hA[j];
		hA[j] = a;
		const b = hB[i];
		hB[i] = hB[j];
		hB[j] = b;
		const va = hVA[i];
		hVA[i] = hVA[j];
		hVA[j] = va;
		const vb = hVB[i];
		hVB[i] = hVB[j];
		hVB[j] = vb;
	};
	const hPush = (err: number, a: number, b: number) => {
		if (hLen === hCap) growHeap();
		let i = hLen++;
		hErr[i] = err;
		hA[i] = a;
		hB[i] = b;
		hVA[i] = ver[a];
		hVB[i] = ver[b];
		while (i > 0) {
			const p = (i - 1) >> 1;
			if (hErr[p] <= hErr[i]) break;
			hSwap(i, p);
			i = p;
		}
	};
	// popped values (read by the caller after a successful pop)
	let topErr = 0;
	let topA = 0;
	let topB = 0;
	let topVA = 0;
	let topVB = 0;
	const hPop = (): boolean => {
		if (hLen === 0) return false;
		topErr = hErr[0];
		topA = hA[0];
		topB = hB[0];
		topVA = hVA[0];
		topVB = hVB[0];
		hLen--;
		if (hLen > 0) {
			hErr[0] = hErr[hLen];
			hA[0] = hA[hLen];
			hB[0] = hB[hLen];
			hVA[0] = hVA[hLen];
			hVB[0] = hVB[hLen];
			let i = 0;
			for (;;) {
				const l = i * 2 + 1;
				const r = l + 1;
				let m = i;
				if (l < hLen && hErr[l] < hErr[m]) m = l;
				if (r < hLen && hErr[r] < hErr[m]) m = r;
				if (m === i) break;
				hSwap(i, m);
				i = m;
			}
		}
		return true;
	};

	// ---------- helpers ----------
	const nbrA = new Int32Array(MAX_DEGREE);
	const nbrB = new Int32Array(MAX_DEGREE);
	const opt = new Float64Array(3);

	const collectNeighbors = (v: number, out: Int32Array): number => {
		let n = 0;
		for (let slot = vhead[v]; slot >= 0; slot = snext[slot]) {
			const t = (slot / 3) | 0;
			if (tdel[t]) continue;
			for (let c = 0; c < 3; c++) {
				const u = tri[t * 3 + c];
				if (u === v) continue;
				let dup = false;
				for (let q = 0; q < n; q++) {
					if (out[q] === u) {
						dup = true;
						break;
					}
				}
				if (!dup && n < MAX_DEGREE) out[n++] = u;
			}
		}
		return n;
	};

	/** merged quadric error; also writes the chosen position into `opt`, returns error */
	const evalCandidate = (v: number, w: number): number => {
		const qv = v * 10;
		const qw = w * 10;
		const a00 = quad[qv] + quad[qw];
		const a01 = quad[qv + 1] + quad[qw + 1];
		const a02 = quad[qv + 2] + quad[qw + 2];
		const a03 = quad[qv + 3] + quad[qw + 3];
		const a11 = quad[qv + 4] + quad[qw + 4];
		const a12 = quad[qv + 5] + quad[qw + 5];
		const a13 = quad[qv + 6] + quad[qw + 6];
		const a22 = quad[qv + 7] + quad[qw + 7];
		const a23 = quad[qv + 8] + quad[qw + 8];
		const a33 = quad[qv + 9] + quad[qw + 9];

		const errAt = (x: number, y: number, z: number): number =>
			a00 * x * x +
			2 * a01 * x * y +
			2 * a02 * x * z +
			2 * a03 * x +
			a11 * y * y +
			2 * a12 * y * z +
			2 * a13 * y +
			a22 * z * z +
			2 * a23 * z +
			a33;

		const vx = pos[v * 3], vy = pos[v * 3 + 1], vz = pos[v * 3 + 2];
		const wx = pos[w * 3], wy = pos[w * 3 + 1], wz = pos[w * 3 + 2];
		const mx = (vx + wx) * 0.5, my = (vy + wy) * 0.5, mz = (vz + wz) * 0.5;
		const edgeLen = Math.hypot(wx - vx, wy - vy, wz - vz);

		let bestErr = Infinity;
		let bx = mx, by = my, bz = mz;
		const consider = (x: number, y: number, z: number) => {
			const e = errAt(x, y, z);
			if (e < bestErr) {
				bestErr = e;
				bx = x;
				by = y;
				bz = z;
			}
		};

		// optimal point via inverse of the 3x3 quadric block
		const i00 = a11 * a22 - a12 * a12;
		const i01 = a02 * a12 - a01 * a22;
		const i02 = a01 * a12 - a02 * a11;
		const i11 = a00 * a22 - a02 * a02;
		const i12 = a02 * a01 - a00 * a12;
		const i22 = a00 * a11 - a01 * a01;
		const det = a00 * i00 + a01 * i01 + a02 * i02;
		if (Math.abs(det) > 1e-12) {
			const ox = -(i00 * a03 + i01 * a13 + i02 * a23) / det;
			const oy = -(i01 * a03 + i11 * a13 + i12 * a23) / det;
			const oz = -(i02 * a03 + i12 * a13 + i22 * a23) / det;
			const dx = ox - mx, dy = oy - my, dz = oz - mz;
			if (dx * dx + dy * dy + dz * dz <= maxDrift * maxDrift * edgeLen * edgeLen) {
				consider(ox, oy, oz);
			}
		}
		consider(vx, vy, vz);
		consider(wx, wy, wz);
		consider(mx, my, mz);
		opt[0] = bx;
		opt[1] = by;
		opt[2] = bz;
		return bestErr;
	};

	/** manifold interior edge + link condition */
	const collapseAllowed = (v: number, w: number): boolean => {
		let shared = 0;
		for (let slot = vhead[v]; slot >= 0; slot = snext[slot]) {
			const t = (slot / 3) | 0;
			if (tdel[t]) continue;
			if (tri[t * 3] === w || tri[t * 3 + 1] === w || tri[t * 3 + 2] === w) shared++;
		}
		if (shared !== 2) return false;
		const na = collectNeighbors(v, nbrA);
		const nb = collectNeighbors(w, nbrB);
		let common = 0;
		for (let i = 0; i < nb; i++) {
			const u = nbrB[i];
			if (u === v) continue;
			for (let j = 0; j < na; j++) {
				if (nbrA[j] === u) {
					common++;
					break;
				}
			}
		}
		return common === 2;
	};

	/** no triangle facing away should flip with the merged position */
	const flipAllowed = (v: number, w: number): boolean => {
		const px = opt[0], py = opt[1], pz = opt[2];
		for (let pass = 0; pass < 2; pass++) {
			const src = pass === 0 ? v : w;
			for (let slot = vhead[src]; slot >= 0; slot = snext[slot]) {
				const t = (slot / 3) | 0;
				if (tdel[t]) continue;
				const i0 = tri[t * 3], i1 = tri[t * 3 + 1], i2 = tri[t * 3 + 2];
				const nMerge = (i0 === v || i0 === w ? 1 : 0) + (i1 === v || i1 === w ? 1 : 0) + (i2 === v || i2 === w ? 1 : 0);
				if (nMerge >= 2) continue; // will be deleted
				const ax = i0 === v || i0 === w ? px : pos[i0 * 3];
				const ay = i0 === v || i0 === w ? py : pos[i0 * 3 + 1];
				const az = i0 === v || i0 === w ? pz : pos[i0 * 3 + 2];
				const bx = i1 === v || i1 === w ? px : pos[i1 * 3];
				const by = i1 === v || i1 === w ? py : pos[i1 * 3 + 1];
				const bz = i1 === v || i1 === w ? pz : pos[i1 * 3 + 2];
				const cx = i2 === v || i2 === w ? px : pos[i2 * 3];
				const cy = i2 === v || i2 === w ? py : pos[i2 * 3 + 1];
				const cz = i2 === v || i2 === w ? pz : pos[i2 * 3 + 2];
				const ux = bx - ax, uy = by - ay, uz = bz - az;
				const vx2 = cx - ax, vy2 = cy - ay, vz2 = cz - az;
				const nx1 = uy * vz2 - uz * vy2;
				const ny1 = uz * vx2 - ux * vz2;
				const nz1 = ux * vy2 - uy * vx2;
				const oax = pos[i0 * 3], oay = pos[i0 * 3 + 1], oaz = pos[i0 * 3 + 2];
				const obx = pos[i1 * 3], oby = pos[i1 * 3 + 1], obz = pos[i1 * 3 + 2];
				const ocx = pos[i2 * 3], ocy = pos[i2 * 3 + 1], ocz = pos[i2 * 3 + 2];
				const ux0 = obx - oax, uy0 = oby - oay, uz0 = obz - oaz;
				const vx0 = ocx - oax, vy0 = ocy - oay, vz0 = ocz - oaz;
				const nx0 = uy0 * vz0 - uz0 * vy0;
				const ny0 = uz0 * vx0 - ux0 * vz0;
				const nz0 = ux0 * vy0 - uy0 * vx0;
				if (nx1 * nx0 + ny1 * ny0 + nz1 * nz0 < 0) return false;
			}
		}
		return true;
	};

	// ---------- seed the heap ----------
	for (let t = 0; t < nf0; t++) {
		const a = tri[t * 3];
		const b = tri[t * 3 + 1];
		const c = tri[t * 3 + 2];
		const e1 = evalCandidate(a, b);
		hPush(e1, a, b);
		const e2 = evalCandidate(b, c);
		hPush(e2, b, c);
		const e3 = evalCandidate(c, a);
		hPush(e3, c, a);
	}

	// ---------- collapse loop ----------
	let liveTris = nf0;
	let collapses = 0;
	while (liveTris > targetTris && hPop()) {
		const a = topA;
		const b = topB;
		if (!alive[a] || !alive[b]) continue;
		if (ver[a] !== topVA || ver[b] !== topVB) continue;
		if (topErr > maxError) break;
		if (!collapseAllowed(a, b)) continue;
		const err = evalCandidate(a, b);
		if (err > maxError) continue;
		if (!flipAllowed(a, b)) continue;

		const px = opt[0], py = opt[1], pz = opt[2];
		pos[a * 3] = px;
		pos[a * 3 + 1] = py;
		pos[a * 3 + 2] = pz;
		for (let q = 0; q < 10; q++) quad[a * 10 + q] += quad[b * 10 + q];
		ver[a]++;
		alive[b] = 0;

		let slot = vhead[b];
		while (slot >= 0) {
			const next = snext[slot];
			const t = (slot / 3) | 0;
			if (tdel[t]) {
				slot = next;
				continue;
			}
			const hasA = tri[t * 3] === a || tri[t * 3 + 1] === a || tri[t * 3 + 2] === a;
			if (hasA) {
				tdel[t] = 1;
				liveTris--;
				unlinkSlot(t * 3);
				unlinkSlot(t * 3 + 1);
				unlinkSlot(t * 3 + 2);
			} else {
				unlinkSlot(slot);
				tri[slot] = a;
				linkSlot(slot);
			}
			slot = next;
		}
		vhead[b] = -1;
		collapses++;

		const n = collectNeighbors(a, nbrA);
		for (let q = 0; q < n; q++) {
			const u = nbrA[q];
			if (!alive[u]) continue;
			hPush(evalCandidate(a, u), a, u);
		}
	}

	// ---------- compact ----------
	const remap = new Int32Array(nv0).fill(-1);
	const outPos: number[] = [];
	for (let t = 0; t < nf0; t++) {
		if (tdel[t]) continue;
		for (let c = 0; c < 3; c++) {
			const v = tri[t * 3 + c];
			if (remap[v] < 0) {
				remap[v] = outPos.length / 3;
				outPos.push(pos[v * 3], pos[v * 3 + 1], pos[v * 3 + 2]);
			}
		}
	}
	const outIdx: number[] = [];
	for (let t = 0; t < nf0; t++) {
		if (tdel[t]) continue;
		const a = remap[tri[t * 3]];
		const b = remap[tri[t * 3 + 1]];
		const c = remap[tri[t * 3 + 2]];
		if (a === b || b === c || c === a) continue;
		outIdx.push(a, b, c);
	}
	return {
		positions: new Float32Array(outPos),
		indices: new Uint32Array(outIdx),
		collapses,
	};
}
