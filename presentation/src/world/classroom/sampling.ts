import * as THREE from 'three';
import type { SamplePoints } from './types';

interface Emitter {
	geometry: THREE.BufferGeometry;
	matrix: THREE.Matrix4;
	color: THREE.Color;
	/** SkinnedMesh 预计算的蒙皮后顶点(局部空间) */
	skinnedPositions?: Float32Array;
	/** 当 Emitter 来自 InstancedMesh 的某一实例时指向它 */
	source: THREE.Mesh | null;
}

interface Distribution {
	triangles: Float32Array; // 9 floats/tri (世界坐标)
	colors: Float32Array; // 3 floats/tri
	cdf: Float32Array;
	total: number;
	triangleCount: number;
}

const _a = new THREE.Vector3();
const _b = new THREE.Vector3();
const _c = new THREE.Vector3();
const _ab = new THREE.Vector3();
const _ac = new THREE.Vector3();
const _cross = new THREE.Vector3();
const _m = new THREE.Matrix4();
const _col = new THREE.Color();

function collectEmitters(objects: THREE.Object3D[], includeInstanced: boolean): Emitter[] {
	const meshes: THREE.Mesh[] = [];
	const seen = new Set<THREE.Object3D>();
	const addMesh = (o: THREE.Object3D): void => {
		if (seen.has(o)) return;
		const mesh = o as THREE.Mesh;
		if (!mesh.isMesh) return;
		seen.add(o);
		meshes.push(mesh);
	};
	for (const obj of objects) {
		if (!obj) continue;
		addMesh(obj);
		if ((obj as THREE.Mesh).isMesh) continue;
		obj.traverse(addMesh);
	}
	const out: Emitter[] = [];
	for (const mesh of meshes) {
		const geo = mesh.geometry as THREE.BufferGeometry | undefined;
		const pos = geo?.getAttribute('position') as THREE.BufferAttribute | undefined;
		if (!geo || !pos) continue;
		const mat = Array.isArray(mesh.material) ? mesh.material[0] : mesh.material;
		const baseColor = (mat as THREE.MeshStandardMaterial | undefined)?.color ?? new THREE.Color(0x9aa1a9);

		// SkinnedMesh: 采样当前蒙皮姿态(坐姿等)而不是绑定姿态
		let skinnedPositions: Float32Array | undefined;
		const sk = mesh as THREE.SkinnedMesh;
		if ((sk as { isSkinnedMesh?: boolean }).isSkinnedMesh) {
			const getVertex = (sk as { getVertexPosition?: (i: number, t: THREE.Vector3) => THREE.Vector3 })
				.getVertexPosition;
			if (typeof getVertex === 'function') {
				sk.skeleton?.update?.();
				skinnedPositions = new Float32Array(pos.count * 3);
				for (let i = 0; i < pos.count; i++) {
					sk.getVertexPosition(i, _a);
					skinnedPositions[i * 3] = _a.x;
					skinnedPositions[i * 3 + 1] = _a.y;
					skinnedPositions[i * 3 + 2] = _a.z;
				}
			}
		}

		const inst = mesh as THREE.InstancedMesh;
		if (inst.isInstancedMesh && includeInstanced) {
			for (let i = 0; i < inst.count; i++) {
				inst.getMatrixAt(i, _m);
				const world = new THREE.Matrix4().multiplyMatrices(mesh.matrixWorld, _m);
				out.push({
					geometry: geo,
					matrix: world,
					color: baseColor.clone(),
					skinnedPositions,
					source: mesh,
				});
			}
		} else {
			out.push({
				geometry: geo,
				matrix: mesh.matrixWorld.clone(),
				color: baseColor.clone(),
				skinnedPositions,
				source: mesh,
			});
		}
	}
	return out;
}

function buildDistribution(objects: THREE.Object3D[], includeInstanced: boolean, maxTriangles: number): Distribution {
	const emitters = collectEmitters(objects, includeInstanced);
	// 先统计三角形总数
	let total = 0;
	for (const e of emitters) {
		const pos = e.geometry.getAttribute('position');
		const index = e.geometry.getIndex();
		const count = index ? index.count : pos.count;
		total += Math.floor(count / 3);
	}
	const stride = Math.max(1, Math.ceil(total / maxTriangles));
	const triEstimate = Math.ceil(total / stride);
	const triangles = new Float32Array(triEstimate * 9);
	const colors = new Float32Array(triEstimate * 3);
	const cdf = new Float32Array(triEstimate + 1);
	let out = 0;
	let cumulative = 0;
	for (const e of emitters) {
		const pos = e.geometry.getAttribute('position');
		const index = e.geometry.getIndex();
		const triCount = Math.floor((index ? index.count : pos.count) / 3);
		const readVertex = (i: number, outVec: THREE.Vector3): THREE.Vector3 => {
			const skinned = e.skinnedPositions;
			if (skinned) outVec.set(skinned[i * 3], skinned[i * 3 + 1], skinned[i * 3 + 2]);
			else outVec.fromBufferAttribute(pos, i);
			return outVec.applyMatrix4(e.matrix);
		};
		for (let t = 0; t < triCount; t += stride) {
			if (out >= triEstimate) break;
			const i0 = index ? index.getX(t * 3) : t * 3;
			const i1 = index ? index.getX(t * 3 + 1) : t * 3 + 1;
			const i2 = index ? index.getX(t * 3 + 2) : t * 3 + 2;
			readVertex(i0, _a);
			readVertex(i1, _b);
			readVertex(i2, _c);
			_ab.subVectors(_b, _a);
			_ac.subVectors(_c, _a);
			const area = _cross.crossVectors(_ab, _ac).length() * 0.5;
			cumulative += area;
			cdf[out + 1] = cumulative;
			const o9 = out * 9;
			triangles[o9] = _a.x;
			triangles[o9 + 1] = _a.y;
			triangles[o9 + 2] = _a.z;
			triangles[o9 + 3] = _b.x;
			triangles[o9 + 4] = _b.y;
			triangles[o9 + 5] = _b.z;
			triangles[o9 + 6] = _c.x;
			triangles[o9 + 7] = _c.y;
			triangles[o9 + 8] = _c.z;
			_col.copy(e.color);
			colors[out * 3] = _col.r;
			colors[out * 3 + 1] = _col.g;
			colors[out * 3 + 2] = _col.b;
			out++;
		}
	}
	return {
		triangles: triangles.subarray(0, out * 9),
		colors: colors.subarray(0, out * 3),
		cdf: cdf.subarray(0, out + 1),
		total: cumulative,
		triangleCount: out,
	};
}

function mulberry32(seed: number): () => number {
	let a = seed >>> 0;
	return () => {
		a = (a + 0x6d2b79f5) >>> 0;
		let t = a;
		t = Math.imul(t ^ (t >>> 15), t | 1);
		t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
		return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
	};
}

/** 静态几何表面采样器(按面积加权, 支持 InstancedMesh) */
export class SurfaceSampler {
	private cache: Distribution | null = null;
	private readonly objects: () => THREE.Object3D[];

	constructor(objects: () => THREE.Object3D[], private readonly options: { maxTriangles?: number; seed?: number } = {}) {
		this.objects = objects;
	}

	/** 为采样重新收集(几何变化后调用) */
	invalidate(): void {
		this.cache = null;
	}

	private distribution(): Distribution {
		if (!this.cache) {
			this.cache = buildDistribution(this.objects(), true, this.options.maxTriangles ?? 60000);
		}
		return this.cache;
	}

	sample(count: number, seed?: number): SamplePoints {
		const dist = this.distribution();
		const rand = mulberry32(seed ?? this.options.seed ?? 0x5eed1234);
		const positions = new Float32Array(count * 3);
		const colors = new Float32Array(count * 3);
		if (dist.total <= 0 || dist.triangleCount === 0) {
			return { count, positions, colors };
		}
		for (let i = 0; i < count; i++) {
			const target = rand() * dist.total;
			// 二分查找
			let lo = 0;
			let hi = dist.triangleCount;
			while (lo < hi - 1) {
				const mid = (lo + hi) >> 1;
				if (dist.cdf[mid] <= target) lo = mid;
				else hi = mid;
			}
			const o9 = lo * 9;
			const r1 = Math.sqrt(rand());
			const r2 = rand();
			const wa = 1 - r1;
			const wb = r1 * (1 - r2);
			const wc = r1 * r2;
			positions[i * 3] = dist.triangles[o9] * wa + dist.triangles[o9 + 3] * wb + dist.triangles[o9 + 6] * wc;
			positions[i * 3 + 1] = dist.triangles[o9 + 1] * wa + dist.triangles[o9 + 4] * wb + dist.triangles[o9 + 7] * wc;
			positions[i * 3 + 2] = dist.triangles[o9 + 2] * wa + dist.triangles[o9 + 5] * wb + dist.triangles[o9 + 8] * wc;
			const jitter = 0.82 + rand() * 0.36;
			colors[i * 3] = Math.min(1, dist.colors[lo * 3] * jitter);
			colors[i * 3 + 1] = Math.min(1, dist.colors[lo * 3 + 1] * jitter);
			colors[i * 3 + 2] = Math.min(1, dist.colors[lo * 3 + 2] * jitter);
		}
		return { count, positions, colors };
	}

	dispose(): void {
		this.cache = null;
	}
}
