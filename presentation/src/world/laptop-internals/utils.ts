import * as THREE from 'three';

/** 画布工具 + 走线带几何(与布局共享坐标系)。 */

export interface Canvas2D {
	canvas: HTMLCanvasElement;
	ctx: CanvasRenderingContext2D;
}

export function makeCanvas(w: number, h: number): Canvas2D {
	const canvas = document.createElement('canvas');
	canvas.width = w;
	canvas.height = h;
	const ctx = canvas.getContext('2d');
	if (!ctx) throw new Error('2D canvas 不可用');
	return { canvas, ctx };
}

export interface CanvasTextureOptions {
	/** 颜色贴图需要 sRGB(默认 true) */
	srgb?: boolean;
	anisotropy?: number;
	repeat?: [number, number];
}

export function canvasTexture({ canvas }: Canvas2D, opts: CanvasTextureOptions = {}): THREE.CanvasTexture {
	const tex = new THREE.CanvasTexture(canvas);
	tex.colorSpace = opts.srgb === false ? THREE.NoColorSpace : THREE.SRGBColorSpace;
	tex.anisotropy = opts.anisotropy ?? 4;
	if (opts.repeat) {
		tex.wrapS = THREE.RepeatWrapping;
		tex.wrapT = THREE.RepeatWrapping;
		tex.repeat.set(opts.repeat[0], opts.repeat[1]);
	}
	tex.needsUpdate = true;
	return tex;
}

export interface RibbonSpec {
	points: Array<[number, number]>;
	y: number;
	width: number;
	seed: number;
}

/**
 * 把多条平面折线合并成一份"走线带"几何:
 * - 每个点做 miter 偏移(±width/2), 相邻点之间铺两三角面;
 * - 附加属性 aU(沿线 0..1), aSide(-1..1 横向), aSeed(每条随机)。
 */
export function buildRibbonGeometry(ribbons: RibbonSpec[]): THREE.BufferGeometry {
	const positions: number[] = [];
	const aU: number[] = [];
	const aSide: number[] = [];
	const aSeed: number[] = [];

	for (const ribbon of ribbons) {
		const pts = ribbon.points;
		const n = pts.length;
		if (n < 2) continue;
		const half = ribbon.width / 2;
		const normals: Array<[number, number]> = [];
		const lengths: number[] = [0];
		for (let i = 0; i < n - 1; i++) {
			const dx = pts[i + 1][0] - pts[i][0];
			const dz = pts[i + 1][1] - pts[i][1];
			const len = Math.hypot(dx, dz) || 1e-5;
			normals.push([-dz / len, dx / len]);
			lengths.push(lengths[i] + len);
		}
		const total = lengths[lengths.length - 1] || 1;
		const verts: Array<{ x: number; z: number; u: number }> = [];
		for (let i = 0; i < n; i++) {
			const n0 = normals[Math.max(0, i - 1)];
			const n1 = normals[Math.min(normals.length - 1, i)];
			let mx = n0[0] + n1[0];
			let mz = n0[1] + n1[1];
			const ml = Math.hypot(mx, mz) || 1;
			mx /= ml;
			mz /= ml;
			const dot = mx * n0[0] + mz * n0[1];
			const scale = Math.min(2.2, 1 / Math.max(0.45, dot));
			const ox = mx * half * scale;
			const oz = mz * half * scale;
			verts.push({ x: pts[i][0] + ox, z: pts[i][1] + oz, u: lengths[i] / total });
			verts.push({ x: pts[i][0] - ox, z: pts[i][1] - oz, u: lengths[i] / total });
		}
		for (let i = 0; i < n - 1; i++) {
			const a = verts[i * 2];
			const b = verts[i * 2 + 1];
			const c = verts[(i + 1) * 2];
			const d = verts[(i + 1) * 2 + 1];
			const quad: Array<{ v: typeof a; side: number }> = [
				{ v: a, side: -1 },
				{ v: b, side: 1 },
				{ v: c, side: -1 },
				{ v: b, side: 1 },
				{ v: d, side: 1 },
				{ v: c, side: -1 },
			];
			for (const { v, side } of quad) {
				positions.push(v.x, ribbon.y, v.z);
				aU.push(v.u);
				aSide.push(side);
				aSeed.push(ribbon.seed);
			}
		}
	}

	const geo = new THREE.BufferGeometry();
	geo.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
	geo.setAttribute('aU', new THREE.Float32BufferAttribute(aU, 1));
	geo.setAttribute('aSide', new THREE.Float32BufferAttribute(aSide, 1));
	geo.setAttribute('aSeed', new THREE.Float32BufferAttribute(aSeed, 1));
	geo.computeBoundingSphere();
	return geo;
}

/** 单位圆盘上的小圆点(尘埃贴图之外的程序化点) */
export const TAU = Math.PI * 2;

export function polar(r: number, theta: number): [number, number] {
	return [Math.cos(theta) * r, Math.sin(theta) * r];
}

/** 简单高斯判定用的近似正态 */
export function gaussian(rng: () => number): number {
	return (rng() + rng() + rng() + rng() - 2) * 0.7;
}
