import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/examples/jsm/geometries/RoundedBoxGeometry.js';
import * as BufferGeometryUtils from 'three/examples/jsm/utils/BufferGeometryUtils.js';

export type Geo = THREE.BufferGeometry;

/** 只保留 position/normal/uv, 保证可安全合并 */
export function clean(g: Geo): Geo {
	for (const name of Object.keys(g.attributes)) {
		if (name !== 'position' && name !== 'normal' && name !== 'uv' && name !== 'color') g.deleteAttribute(name);
	}
	if (!g.attributes.uv) {
		const count = g.attributes.position.count;
		g.setAttribute('uv', new THREE.BufferAttribute(new Float32Array(count * 2), 2));
	}
	if (!g.attributes.normal) g.computeVertexNormals();
	return g;
}

type MergeFn = (geometries: Geo[], useGroups?: boolean) => Geo | null;

/** 合并几何(兼容 mergeGeometries / mergeBufferGeometries, 自动处理索引/非索引混用) */
export function mergeAll(list: Geo[]): Geo {
	const src = list.map(clean);
	const needsNonIndexed = src.some((g) => g.index === null);
	const normalized = needsNonIndexed ? src.map((g) => (g.index ? g.toNonIndexed() : g)) : src;
	const utils = BufferGeometryUtils as unknown as Record<string, MergeFn | undefined>;
	const merge = utils.mergeGeometries ?? utils.mergeBufferGeometries;
	if (!merge) throw new Error('[classroom] BufferGeometryUtils.mergeGeometries 不可用');
	const out = merge(normalized, false);
	if (!out) throw new Error('[classroom] 几何合并失败');
	return out;
}

export interface PlaceOpts {
	x?: number;
	y?: number;
	z?: number;
	rx?: number;
	ry?: number;
	rz?: number;
	sx?: number;
	sy?: number;
	sz?: number;
}

const _m = new THREE.Matrix4();
const _e = new THREE.Euler();
const _q = new THREE.Quaternion();
const _v = new THREE.Vector3();

/** 就地变换几何 */
export function place(g: Geo, o: PlaceOpts = {}): Geo {
	_e.set(o.rx ?? 0, o.ry ?? 0, o.rz ?? 0, 'XYZ');
	_q.setFromEuler(_e);
	_v.set(o.sx ?? 1, o.sy ?? 1, o.sz ?? 1);
	_m.compose(new THREE.Vector3(o.x ?? 0, o.y ?? 0, o.z ?? 0), _q, _v);
	g.applyMatrix4(_m);
	return g;
}

/** 立方体 + 位置 */
export function box(w: number, h: number, d: number, o: PlaceOpts = {}): Geo {
	return place(new THREE.BoxGeometry(w, h, d), o);
}

/** 圆角盒(避免廉价硬方块感); radius 必须小于最小边长的一半 */
export function rbox(w: number, h: number, d: number, radius = 0.02, segments = 1, o: PlaceOpts = {}): Geo {
	const r = Math.min(radius, Math.min(w, h, d) / 2 - 1e-4);
	const g = r > 0.0015 ? new RoundedBoxGeometry(w, h, d, Math.max(1, segments), r) : new THREE.BoxGeometry(w, h, d);
	return place(g, o);
}

/** 圆柱 */
export function cyl(
	radiusTop: number,
	radiusBottom: number,
	height: number,
	radialSegments = 10,
	o: PlaceOpts = {},
	openEnded = false,
): Geo {
	return place(new THREE.CylinderGeometry(radiusTop, radiusBottom, height, radialSegments, 1, openEnded), o);
}

/** 平面(默认朝 +Z) */
export function plane(w: number, h: number, o: PlaceOpts = {}): Geo {
	return place(new THREE.PlaneGeometry(w, h), o);
}

/**
 * 在 XY 平面构造一个带洞口的矩形轮廓, 再挤出成板。
 * 局部坐标: x = 沿墙方向(从 0 起), y = 高度(从 0 起), 挤出沿 +Z。
 * holes: [x0, y0, x1, y1]
 */
export function plateWithHoles(
	width: number,
	height: number,
	holes: Array<[number, number, number, number]>,
	depth: number,
): Geo {
	const shape = new THREE.Shape();
	shape.moveTo(0, 0);
	shape.lineTo(width, 0);
	shape.lineTo(width, height);
	shape.lineTo(0, height);
	shape.lineTo(0, 0);
	for (const [x0, y0, x1, y1] of holes) {
		const path = new THREE.Path();
		path.moveTo(x0, y0);
		path.lineTo(x1, y0);
		path.lineTo(x1, y1);
		path.lineTo(x0, y1);
		path.lineTo(x0, y0);
		shape.holes.push(path);
	}
	const g = new THREE.ExtrudeGeometry(shape, { depth, bevelEnabled: false, curveSegments: 1 });
	g.computeVertexNormals();
	return g;
}

export function disposeGeometry(g: Geo): void {
	g.dispose();
}

const _aoP = new THREE.Vector3();
const _aoN = new THREE.Vector3();

/**
 * 把假 AO 烘进顶点色(乘算, 线性空间)。fn 返回 <1 即为压暗。
 * 注意: 合并后再调用, 保证所有顶点都有 color 属性。
 */
export function bakeAO(g: Geo, fn: (p: THREE.Vector3, n: THREE.Vector3) => number): Geo {
	const pos = g.getAttribute('position');
	if (!g.getAttribute('normal')) g.computeVertexNormals();
	const nor = g.getAttribute('normal');
	const colors = new Float32Array(pos.count * 3);
	for (let i = 0; i < pos.count; i++) {
		_aoP.fromBufferAttribute(pos, i);
		_aoN.fromBufferAttribute(nor, i);
		const raw = fn(_aoP, _aoN);
		const v = Math.max(0, Math.min(1, Number.isFinite(raw) ? raw : 1));
		colors[i * 3] = v;
		colors[i * 3 + 1] = v;
		colors[i * 3 + 2] = v;
	}
	g.setAttribute('color', new THREE.BufferAttribute(colors, 3));
	return g;
}

/** 由四个角点构造四边形(uv 为 0..1), 用于投影光斑 */
export function quadFromCorners(a: THREE.Vector3, b: THREE.Vector3, c: THREE.Vector3, d: THREE.Vector3): Geo {
	const g = new THREE.BufferGeometry();
	const positions = new Float32Array([
		a.x, a.y, a.z,
		b.x, b.y, b.z,
		c.x, c.y, c.z,
		d.x, d.y, d.z,
	]);
	g.setAttribute('position', new THREE.BufferAttribute(positions, 3));
	g.setAttribute('uv', new THREE.BufferAttribute(new Float32Array([0, 1, 1, 1, 1, 0, 0, 0]), 2));
	g.setIndex([0, 1, 2, 0, 2, 3]);
	g.computeVertexNormals();
	return g;
}
