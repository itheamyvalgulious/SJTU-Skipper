// Signed distance primitives + field rasterisation for the procedural figure body.
// Everything here is three-free so it can be exercised headlessly (bun) and reused
// at runtime without extra allocation during generation.

import { type Vec3, clamp } from './math';

/** Round cone (capsule with linearly varying radius): exact SDF (iq). */
export interface RoundCone {
	kind: 'cone';
	/** start point */
	a: Vec3;
	/** end point */
	b: Vec3;
	/** radius at a */
	r0: number;
	/** radius at b */
	r1: number;
	/** Approximate anisotropic scaling of the cross section (perpendicular to a vertical axis). */
	sx?: number;
	sz?: number;
	/** blend group (default 'core'): prims inside one group are smooth-unioned with the
	 *  group's blend radius, groups are then attached to each other with the attach radius */
	group?: string;
}

/** Ellipsoid with approximate SDF (iq). */
export interface Ellipsoid {
	kind: 'ell';
	c: Vec3;
	r: Vec3;
	group?: string;
}

export type Prim = RoundCone | Ellipsoid;

const EPS = 1e-9;

/** Approximate signed distance; negative inside. */
export function primSdf(px: number, py: number, pz: number, prim: Prim): number {
	if (prim.kind === 'ell') {
		const [cx, cy, cz] = prim.c;
		const [rx, ry, rz] = prim.r;
		const qx = (px - cx) / rx;
		const qy = (py - cy) / ry;
		const qz = (pz - cz) / rz;
		const k0 = Math.sqrt(qx * qx + qy * qy + qz * qz);
		const s1 = 1 / (rx * rx);
		const s2 = 1 / (ry * ry);
		const s3 = 1 / (rz * rz);
		const k1 = Math.sqrt(qx * qx * s1 + qy * qy * s2 + qz * qz * s3);
		if (k1 < EPS) return -Math.min(rx, ry, rz);
		return (k0 * (k0 - 1)) / k1;
	}

	const sx = prim.sx ?? 1;
	const sz = prim.sz ?? 1;
	let x = px;
	let y = py;
	let z = pz;
	if (sx !== 1 || sz !== 1) {
		// Non-uniform cross-section scaling. Valid because the anisotropic prims in the
		// body all have (near) vertical axes, so scaling x/z is perpendicular to the axis.
		x /= sx;
		z /= sz;
	}
	const [ax, ay, az] = prim.a;
	const bax = prim.b[0] - ax;
	const bay = prim.b[1] - ay;
	const baz = prim.b[2] - az;
	const l2 = bax * bax + bay * bay + baz * baz;
	if (l2 < EPS) {
		return Math.hypot(x - ax, y - ay, z - az) - prim.r0;
	}
	const rr = prim.r0 - prim.r1;
	const a2 = l2 - rr * rr;
	const il2 = 1 / l2;

	const pax = x - ax;
	const pay = y - ay;
	const paz = z - az;
	const yy = pax * bax + pay * bay + paz * baz;
	const zz = yy - l2;
	const qx = pax * l2 - bax * yy;
	const qy = pay * l2 - bay * yy;
	const qz = paz * l2 - baz * yy;
	const x2 = qx * qx + qy * qy + qz * qz;
	const y2 = yy * yy * l2;
	const z2 = zz * zz * l2;

	const k = Math.sign(rr) * rr * rr * x2;
	let d: number;
	if (Math.sign(zz) * a2 * z2 > k) {
		d = Math.sqrt(x2 + z2) * il2 - prim.r1;
	} else if (Math.sign(yy) * a2 * y2 < k) {
		d = Math.sqrt(x2 + y2) * il2 - prim.r0;
	} else {
		d = (Math.sqrt(x2 * a2 * il2) + yy * rr) * il2 - prim.r0;
	}
	if (sx !== 1 || sz !== 1) d *= Math.min(sx, sz);
	return d;
}

/** Polynomial smooth minimum (iq). */
export function smin(a: number, b: number, k: number): number {
	// guard against +Infinity * 0 = NaN for the initial "empty" field values
	if (a === Infinity) return b;
	if (b === Infinity) return a;
	const h = clamp(0.5 + (0.5 * (b - a)) / k, 0, 1);
	return b + (a - b) * h - k * h * (1 - h);
}

export interface Field {
	nx: number;
	ny: number;
	nz: number;
	cell: number;
	min: Vec3;
	/** scalar field, x fastest, size nx*ny*nz. +Infinity outside every prim. */
	data: Float32Array;
}

export interface Bounds {
	min: Vec3;
	max: Vec3;
}

function primBounds(prim: Prim, pad: number): Bounds {
	if (prim.kind === 'ell') {
		const [cx, cy, cz] = prim.c;
		const [rx, ry, rz] = prim.r;
		return {
			min: [cx - rx - pad, cy - ry - pad, cz - rz - pad],
			max: [cx + rx + pad, cy + ry + pad, cz + rz + pad],
		};
	}
	const sx = prim.sx ?? 1;
	const sz = prim.sz ?? 1;
	const rMax = Math.max(prim.r0, prim.r1);
	return {
		min: [
			Math.min(prim.a[0], prim.b[0]) - rMax * sx - pad,
			Math.min(prim.a[1], prim.b[1]) - rMax - pad,
			Math.min(prim.a[2], prim.b[2]) - rMax * sz - pad,
		],
		max: [
			Math.max(prim.a[0], prim.b[0]) + rMax * sx + pad,
			Math.max(prim.a[1], prim.b[1]) + rMax + pad,
			Math.max(prim.a[2], prim.b[2]) + rMax * sz + pad,
		],
	};
}

export function boundsOfPrims(prims: Prim[], pad: number): Bounds {
	let minX = Infinity;
	let minY = Infinity;
	let minZ = Infinity;
	let maxX = -Infinity;
	let maxY = -Infinity;
	let maxZ = -Infinity;
	for (const p of prims) {
		const b = primBounds(p, pad);
		if (b.min[0] < minX) minX = b.min[0];
		if (b.min[1] < minY) minY = b.min[1];
		if (b.min[2] < minZ) minZ = b.min[2];
		if (b.max[0] > maxX) maxX = b.max[0];
		if (b.max[1] > maxY) maxY = b.max[1];
		if (b.max[2] > maxZ) maxZ = b.max[2];
	}
	return { min: [minX, minY, minZ], max: [maxX, maxY, maxZ] };
}

export interface BlendConfig {
	/** smooth-min radius inside the torso/head group */
	coreK: number;
	/** smooth-min radius inside each limb group */
	limbK: number;
	/** smooth-min radius attaching limbs to the core */
	attachK: number;
}

/**
 * Analytic (grid-free) version of {@link rasterizeFieldGrouped} — the same smooth
 * union evaluated at an arbitrary point. Used to derive exact surface normals after
 * decimation: the gradient of the ideal SDF is perfectly smooth, so shading no longer
 * reveals the polygon facets of a low-poly LOD.
 */
export function makeGroupedSdf(
	prims: Prim[],
	cfg: BlendConfig,
): (x: number, y: number, z: number) => number {
	const groups: Array<{ k: number; isCore: boolean; prims: Prim[] }> = [];
	const byName = new Map<string, number>();
	for (const p of prims) {
		const name = p.group ?? 'core';
		let idx = byName.get(name);
		if (idx === undefined) {
			idx = groups.length;
			byName.set(name, idx);
			groups.push({ k: name === 'core' ? cfg.coreK : cfg.limbK, isCore: name === 'core', prims: [] });
		}
		groups[idx].prims.push(p);
	}
	const coreIdx = groups.findIndex((g) => g.isCore);
	const order = [coreIdx >= 0 ? coreIdx : 0, ...groups.map((_, i) => i).filter((i) => i !== coreIdx)];
	return (x: number, y: number, z: number): number => {
		let out = Infinity;
		let first = true;
		for (const gi of order) {
			const g = groups[gi];
			let v = Infinity;
			for (let i = 0; i < g.prims.length; i++) {
				v = smin(v, primSdf(x, y, z, g.prims[i]), g.k);
			}
			out = first ? v : smin(out, v, cfg.attachK);
			first = false;
		}
		return out;
	};
}

/**
 * Grouped smooth union: prims inside one group blend with `limbK` (limbs) or `coreK`
 * (the torso group), the groups blend into each other with `attachK`. This keeps the
 * torso one continuous surface (a single large blend radius) while limbs stay crisp
 * and only melt into the torso around their joints.
 */
export function rasterizeFieldGrouped(prims: Prim[], cfg: BlendConfig, cell: number): Field {
	const pad = Math.max(cfg.coreK, cfg.limbK, cfg.attachK) + cell;
	const b = boundsOfPrims(prims, pad);
	const min: Vec3 = [b.min[0] - cell, b.min[1] - cell, b.min[2] - cell];
	const max: Vec3 = [b.max[0] + cell, b.max[1] + cell, b.max[2] + cell];
	const nx = Math.max(2, Math.ceil((max[0] - min[0]) / cell) + 1);
	const ny = Math.max(2, Math.ceil((max[1] - min[1]) / cell) + 1);
	const nz = Math.max(2, Math.ceil((max[2] - min[2]) / cell) + 1);
	const sy = nx;
	const sz = nx * ny;
	const size = nx * ny * nz;

	const groupIds = new Map<string, number>();
	for (const p of prims) {
		const g = p.group ?? 'core';
		if (!groupIds.has(g)) groupIds.set(g, groupIds.size);
	}
	const groupCount = groupIds.size;
	const groupFields: Float32Array[] = [];
	for (let g = 0; g < groupCount; g++) {
		const f = new Float32Array(size);
		f.fill(Infinity);
		groupFields.push(f);
	}

	for (const prim of prims) {
		const g = groupIds.get(prim.group ?? 'core') as number;
		const k = (prim.group ?? 'core') === 'core' ? cfg.coreK : cfg.limbK;
		const field = groupFields[g];
		const pb = primBounds(prim, k + cell);
		const i0 = Math.max(0, Math.floor((pb.min[0] - min[0]) / cell));
		const i1 = Math.min(nx - 1, Math.ceil((pb.max[0] - min[0]) / cell));
		const j0 = Math.max(0, Math.floor((pb.min[1] - min[1]) / cell));
		const j1 = Math.min(ny - 1, Math.ceil((pb.max[1] - min[1]) / cell));
		const k0 = Math.max(0, Math.floor((pb.min[2] - min[2]) / cell));
		const k1 = Math.min(nz - 1, Math.ceil((pb.max[2] - min[2]) / cell));
		for (let kk = k0; kk <= k1; kk++) {
			const pz = min[2] + kk * cell;
			const baseZ = kk * sz;
			for (let j = j0; j <= j1; j++) {
				const py = min[1] + j * cell;
				const baseY = baseZ + j * sy;
				for (let i = i0; i <= i1; i++) {
					const px = min[0] + i * cell;
					const d = primSdf(px, py, pz, prim);
					const idx = baseY + i;
					field[idx] = smin(field[idx], d, k);
				}
			}
		}
	}

	const coreId = groupIds.get('core');
	const data = groupFields[coreId ?? 0];
	for (let g = 0; g < groupCount; g++) {
		if (g === coreId) continue;
		const f = groupFields[g];
		for (let idx = 0; idx < size; idx++) {
			const v = f[idx];
			if (v !== Infinity) data[idx] = smin(data[idx], v, cfg.attachK);
		}
	}
	return { nx, ny, nz, cell, min, data };
}

/** Trilinear sample (clamped at the border). */
export function sampleField(f: Field, x: number, y: number, z: number): number {
	const fx = clamp((x - f.min[0]) / f.cell, 0, f.nx - 1.001);
	const fy = clamp((y - f.min[1]) / f.cell, 0, f.ny - 1.001);
	const fz = clamp((z - f.min[2]) / f.cell, 0, f.nz - 1.001);
	const i = Math.floor(fx);
	const j = Math.floor(fy);
	const k = Math.floor(fz);
	const tx = fx - i;
	const ty = fy - j;
	const tz = fz - k;
	const sy = f.nx;
	const sz = f.nx * f.ny;
	const d = f.data;
	const s000 = d[i + sy * j + sz * k];
	const s100 = d[i + 1 + sy * j + sz * k];
	const s010 = d[i + sy * (j + 1) + sz * k];
	const s110 = d[i + 1 + sy * (j + 1) + sz * k];
	const s001 = d[i + sy * j + sz * (k + 1)];
	const s101 = d[i + 1 + sy * j + sz * (k + 1)];
	const s011 = d[i + sy * (j + 1) + sz * (k + 1)];
	const s111 = d[i + 1 + sy * (j + 1) + sz * (k + 1)];
	const sx00 = s000 + (s100 - s000) * tx;
	const sx10 = s010 + (s110 - s010) * tx;
	const sx01 = s001 + (s101 - s001) * tx;
	const sx11 = s011 + (s111 - s011) * tx;
	const sy0 = sx00 + (sx10 - sx00) * ty;
	const sy1 = sx01 + (sx11 - sx01) * ty;
	return sy0 + (sy1 - sy0) * tz;
}

/** Central-difference gradient of the sampled field. */
export function fieldGradient(f: Field, x: number, y: number, z: number, h = 0.004): Vec3 {
	const gx = sampleField(f, x + h, y, z) - sampleField(f, x - h, y, z);
	const gy = sampleField(f, x, y + h, z) - sampleField(f, x, y - h, z);
	const gz = sampleField(f, x, y, z + h) - sampleField(f, x, y, z - h);
	return [gx, gy, gz];
}
