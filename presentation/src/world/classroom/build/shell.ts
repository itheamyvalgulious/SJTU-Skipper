import * as THREE from 'three';
import { LAYOUT, tierDepth, tierFrontZ, tierY } from '../layout';
import { bakeAO, box, type Geo, mergeAll, plane, plateWithHoles, quadFromCorners, rbox } from '../geom';
import type { ClassroomMaterials } from '../materials';

const ROOM = LAYOUT.room;
const TIER_STEP = LAYOUT.seating.tierStep;

export interface ShellBuild {
	walls: THREE.Mesh;
	ceiling: THREE.Mesh;
	tiers: THREE.Mesh;
	tierNosing: THREE.Mesh;
	stage: THREE.Mesh;
	glass: THREE.Mesh;
	windowFrames: THREE.Mesh;
	sky: THREE.Mesh[];
	corridors: THREE.Mesh[];
	doorFrames: THREE.Mesh;
	/** 墙面竖向吸音板分格 */
	panels: THREE.Mesh;
	/** 踢脚线 */
	skirting: THREE.Mesh;
	lightPanels: THREE.Mesh;
	lightHousings: THREE.Mesh;
	/** 天花灯带在地面上的光池(夜) */
	lightPools: THREE.Mesh;
	/** 侧窗光斑: 白天(右窗) / 傍晚(左窗) */
	sunPatchRight: THREE.Mesh;
	sunPatchLeft: THREE.Mesh;
	godRays: THREE.Mesh;
	exitSign: THREE.Mesh;
	meshes: THREE.Mesh[];
	sampleMeshes: THREE.Mesh[];
}

const uLeft = (z: number): number => ROOM.z1 - z;
const uRight = (z: number): number => z - ROOM.z0;

function windowHoles(u0: number): Array<[number, number, number, number]> {
	const panes = LAYOUT.windows.panes;
	const mullion = LAYOUT.windows.mullion;
	const span = LAYOUT.windows.z1 - LAYOUT.windows.z0;
	const paneW = (span - (panes - 1) * mullion) / panes;
	const holes: Array<[number, number, number, number]> = [];
	for (let i = 0; i < panes; i++) {
		const a = u0 + i * (paneW + mullion);
		holes.push([a, LAYOUT.windows.y0, a + paneW, LAYOUT.windows.y1]);
	}
	return holes;
}

/** 竖直阴角处的假 AO */
function cornerAO(x: number, z: number): number {
	const cxs = [ROOM.x0, ROOM.x1];
	const czs = [ROOM.z0, ROOM.z1];
	let best = Infinity;
	for (const cx of cxs) {
		for (const cz of czs) {
			best = Math.min(best, Math.hypot(x - cx, z - cz));
		}
	}
	const t = THREE.MathUtils.clamp(best / 1.35, 0, 1);
	return 0.85 + 0.15 * t;
}

function buildWalls(): Geo {
	const { x0, x1, z0, z1, h, wallT } = ROOM;
	const out: Geo[] = [];

	// 左墙 (x = -6): 5 扇窗 + 前门洞
	const leftHoles = windowHoles(uLeft(LAYOUT.windows.z1));
	const frontDoor = LAYOUT.doors.front;
	leftHoles.push([
		uLeft(frontDoor.z + frontDoor.w / 2),
		LAYOUT.stage.h,
		uLeft(frontDoor.z - frontDoor.w / 2),
		LAYOUT.stage.h + frontDoor.h,
	]);
	out.push(plateWithHoles(z1 - z0, h, leftHoles, wallT).rotateY(Math.PI / 2).translate(x0 - wallT, 0, z1));

	// 右墙 (x = +6): 仅 5 扇窗
	out.push(plateWithHoles(z1 - z0, h, windowHoles(uRight(LAYOUT.windows.z0)), wallT).rotateY(-Math.PI / 2).translate(x1 + wallT, 0, z0));

	// 后墙 (z = +6.4): 后门洞
	const backY = tierY(LAYOUT.seating.rows - 1);
	const d = LAYOUT.doors.back;
	out.push(
		plateWithHoles(x1 - x0, h, [[x1 - (d.x + d.w / 2), backY, x1 - (d.x - d.w / 2), backY + d.h]], wallT)
			.rotateY(Math.PI)
			.translate(x1, 0, z1 + wallT),
	);

	// 前墙 (z = -7): 无洞
	out.push(plateWithHoles(x1 - x0, h, [], wallT).translate(x0, 0, z0 - wallT));

	const merged = mergeAll(out);
	return bakeAO(merged, (p, n) => {
		let ao = cornerAO(p.x, p.z);
		if (n.y < 0.55 && p.y < 0.75) ao *= 0.93 + 0.07 * (p.y / 0.75); // 墙脚
		if (p.y > ROOM.h - 1.1) ao *= 0.94 + 0.06 * (1 - (p.y - (ROOM.h - 1.1)) / 1.1); // 天花阴角
		return ao;
	});
}

/** 台阶前缘压条(细窄, 让阶梯感更清晰) */
function buildTierNosing(): Geo {
	const width = ROOM.x1 - ROOM.x0;
	const rows = LAYOUT.seating.rows;
	const list: Geo[] = [];
	for (let i = 0; i < rows; i++) {
		const zFront = i === 0 ? tierFrontZ(0) - 0.14 : tierFrontZ(i);
		list.push(box(width, 0.016, 0.032, { x: 0, y: tierY(i) + 0.008, z: zFront + 0.016 }));
	}
	// 讲台前两级过渡踏步
	list.push(box(width, 0.016, 0.03, { x: 0, y: LAYOUT.stage.h * 0.675 + 0.008, z: -3.855 }));
	list.push(box(width, 0.016, 0.03, { x: 0, y: LAYOUT.stage.h * 0.3375 + 0.008, z: -3.725 }));
	return mergeAll(list);
}

/** 台阶体(含讲台前的两级过渡踏步) */
function buildTiers(): Geo {
	const width = ROOM.x1 - ROOM.x0;
	const bottom = -0.4;
	const slabs: Array<[number, number, number]> = [
		[-4.0, -3.87, LAYOUT.stage.h * 0.675],
		[-3.87, -3.74, LAYOUT.stage.h * 0.3375],
	];
	const rows = LAYOUT.seating.rows;
	for (let i = 0; i < rows; i++) {
		const z0 = i === 0 ? tierFrontZ(0) - 0.14 : tierFrontZ(i);
		slabs.push([z0, tierFrontZ(i) + tierDepth(i), tierY(i)]);
	}
	const merged = mergeAll(
		slabs.map(([z0, z1, top]) =>
			rbox(width, top - bottom, z1 - z0, 0.013, 1, { x: 0, y: (top + bottom) / 2, z: (z0 + z1) / 2 }),
		),
	);
	return bakeAO(merged, (p, n) => {
		let ao = 1;
		if (n.y < 0.55) {
			ao *= 0.9; // 踢面
			ao *= 1 - 0.06 * THREE.MathUtils.clamp((p.y + 0.4) / 0.4, 0, 1); // 越靠下越暗
		} else {
			// 水平面: 台阶前缘一条窄阴影带
			const row = Math.round(p.y / TIER_STEP);
			const front = tierFrontZ(row);
			const dz = p.z - front;
			if (dz > -0.02 && dz < 0.16) ao *= 0.93 + 0.07 * (dz / 0.16);
			ao *= 0.995;
		}
		const dx = Math.min(Math.abs(p.x - ROOM.x0), Math.abs(p.x - ROOM.x1));
		if (dx < 0.75) ao *= 0.94 + 0.06 * (dx / 0.75);
		const dzBack = ROOM.z1 - p.z;
		if (dzBack < 0.6) ao *= 0.96 + 0.04 * (dzBack / 0.6);
		return ao;
	});
}

function buildStage(): Geo {
	const s = LAYOUT.stage;
	const width = ROOM.x1 - ROOM.x0;
	const merged = mergeAll([
		rbox(width, s.h + 0.4, s.z1 - s.z0, 0.012, 1, { x: 0, y: (s.h - 0.4) / 2, z: (s.z0 + s.z1) / 2 }),
		rbox(width, 0.045, 0.07, 0.012, 1, { x: 0, y: s.h - 0.02, z: s.z1 - 0.02 }),
	]);
	return bakeAO(merged, (p, n) => {
		let ao = 1;
		if (n.y < 0.55) ao *= 0.8;
		// 讲台后部与两侧靠墙压暗
		const dzFront = s.z1 - p.z;
		if (dzFront < 0.5) ao *= 0.93 + 0.07 * (dzFront / 0.5);
		const dx = Math.min(Math.abs(p.x - ROOM.x0), Math.abs(p.x - ROOM.x1));
		if (dx < 0.8) ao *= 0.95 + 0.05 * (dx / 0.8);
		const dzWall = p.z - s.z0;
		if (dzWall < 0.8) ao *= 0.94 + 0.06 * (dzWall / 0.8);
		return ao;
	});
}

function buildCeiling(): Geo {
	const { x0, x1, z0, z1 } = ROOM;
	const merged = box(x1 - x0 + 0.4, 0.2, z1 - z0 + 0.4, { x: 0, y: ROOM.h + 0.1, z: (z0 + z1) / 2 });
	return bakeAO(merged, (p) => {
		let ao = 1;
		const dx = Math.min(Math.abs(p.x - x0), Math.abs(p.x - x1));
		const dz = Math.min(Math.abs(p.z - z0), Math.abs(p.z - z1));
		const d = Math.min(dx, dz);
		if (d < 1.1) ao *= 0.95 + 0.05 * (d / 1.1);
		return ao;
	});
}

function buildWindows(): { glass: Geo; frames: Geo } {
	const glassList: Geo[] = [];
	const frameList: Geo[] = [];
	const { panes, mullion, y0, y1 } = LAYOUT.windows;
	const span = LAYOUT.windows.z1 - LAYOUT.windows.z0;
	const paneW = (span - (panes - 1) * mullion) / panes;
	const frameT = 0.06;
	const zMid = (LAYOUT.windows.z0 + LAYOUT.windows.z1) / 2;
	for (const sx of [ROOM.x0, ROOM.x1]) {
		const inward = sx < 0 ? 1 : -1;
		glassList.push(plane(span - 0.05, y1 - y0 - 0.04, { x: sx + inward * 0.075, y: (y0 + y1) / 2, z: zMid, ry: -Math.PI / 2 }));
		frameList.push(box(0.1, frameT, span + 0.08, { x: sx + inward * 0.085, y: y0 + frameT * 0.4, z: zMid }));
		frameList.push(box(0.1, frameT, span + 0.08, { x: sx + inward * 0.085, y: y1 - frameT * 0.4, z: zMid }));
		for (let i = 0; i <= panes; i++) {
			const z = LAYOUT.windows.z0 + i * (paneW + mullion) - mullion / 2;
			frameList.push(
				box(0.1, y1 - y0, Math.max(mullion, 0.07), {
					x: sx + inward * 0.085,
					y: (y0 + y1) / 2,
					z: Math.min(LAYOUT.windows.z1, Math.max(LAYOUT.windows.z0, z)),
				}),
			);
		}
		frameList.push(box(0.22, 0.06, span + 0.12, { x: sx + inward * 0.14, y: y0 - 0.075, z: zMid }));
	}
	return { glass: mergeAll(glassList), frames: mergeAll(frameList) };
}

function buildSky(): Geo[] {
	const { y0, y1 } = LAYOUT.windows;
	const span = LAYOUT.windows.z1 - LAYOUT.windows.z0;
	const zMid = (LAYOUT.windows.z0 + LAYOUT.windows.z1) / 2;
	const yMid = (y0 + y1) / 2 + 1.0;
	return [
		plane(span * 1.7, 5.0, { x: ROOM.x0 - 2.4, y: yMid, z: zMid, ry: Math.PI / 2 }),
		plane(span * 1.7, 5.0, { x: ROOM.x1 + 2.4, y: yMid, z: zMid, ry: -Math.PI / 2 }),
	];
}

function buildCorridors(): Geo[] {
	const d = LAYOUT.doors.back;
	const f = LAYOUT.doors.front;
	const backY = tierY(LAYOUT.seating.rows - 1);
	return [
		plane(10.0, 6.0, { x: d.x + 0.6, y: backY + d.h / 2 + 1.1, z: ROOM.z1 + 2.2, ry: Math.PI }),
		plane(9.0, 6.5, { x: ROOM.x0 - 2.4, y: LAYOUT.stage.h + 0.8, z: f.z, ry: Math.PI / 2 }),
	];
}

function buildDoorFrames(): Geo {
	const list: Geo[] = [];
	const t = 0.075;
	const wT = ROOM.wallT + 0.05;
	const d = LAYOUT.doors.back;
	const f = LAYOUT.doors.front;
	const backY = tierY(LAYOUT.seating.rows - 1);
	const zc = ROOM.z1 + ROOM.wallT / 2;
	list.push(box(t, d.h, wT, { x: d.x - d.w / 2 + t / 2, y: backY + d.h / 2, z: zc }));
	list.push(box(t, d.h, wT, { x: d.x + d.w / 2 - t / 2, y: backY + d.h / 2, z: zc }));
	list.push(box(d.w, t, wT, { x: d.x, y: backY + d.h - t / 2, z: zc }));
	list.push(box(d.w + 0.14, 0.028, 0.2, { x: d.x, y: backY + 0.012, z: ROOM.z1 - 0.04 }));
	const xc = ROOM.x0 - ROOM.wallT / 2;
	const fy = LAYOUT.stage.h;
	list.push(box(wT, f.h, t, { x: xc, y: fy + f.h / 2, z: f.z - f.w / 2 + t / 2 }));
	list.push(box(wT, f.h, t, { x: xc, y: fy + f.h / 2, z: f.z + f.w / 2 - t / 2 }));
	list.push(box(wT, t, f.w, { x: xc, y: fy + f.h - t / 2, z: f.z }));
	list.push(box(0.2, 0.028, f.w + 0.14, { x: ROOM.x0 + 0.04, y: fy + 0.012, z: f.z }));
	return mergeAll(list);
}

/** 后墙/侧墙竖向吸音板分格 */
function buildPanels(): Geo {
	const { pitch, width, depth } = LAYOUT.acousticPanel;
	const list: Geo[] = [];
	const backY = tierY(LAYOUT.seating.rows - 1) + 0.05;
	// 后墙: 上段整片
	for (let x = ROOM.x0 + 0.45; x <= ROOM.x1 - 0.45; x += pitch) {
		list.push(box(width, ROOM.h - 0.55 - backY, depth, { x, y: (backY + ROOM.h - 0.55) / 2, z: ROOM.z1 - depth / 2 }));
	}
	// 侧墙: 窗上/窗下两段
	for (const sx of [ROOM.x0, ROOM.x1]) {
		const inward = sx < 0 ? 1 : -1;
		for (let z = ROOM.z0 + 0.5; z <= ROOM.z1 - 0.5; z += pitch) {
			list.push(box(depth, 1.15, width, { x: sx + inward * (depth / 2), y: 0.75, z }));
			list.push(box(depth, ROOM.h - 0.55 - (LAYOUT.windows.y1 + 0.2), width, { x: sx + inward * (depth / 2), y: (LAYOUT.windows.y1 + 0.2 + ROOM.h - 0.55) / 2, z }));
		}
	}
	return mergeAll(list);
}

/** 踢脚线(讲台前沿、后墙) */
function buildSkirting(): Geo {
	const list: Geo[] = [];
	const h = 0.105;
	const d = 0.028;
	// 前墙(讲台标高)
	list.push(box(ROOM.x1 - ROOM.x0, h, d, { x: 0, y: LAYOUT.stage.h + h / 2, z: ROOM.z0 + d / 2 }));
	// 侧墙(讲台段)
	for (const sx of [ROOM.x0, ROOM.x1]) {
		const inward = sx < 0 ? 1 : -1;
		list.push(box(d, h, 3.0, { x: sx + inward * (d / 2), y: LAYOUT.stage.h + h / 2, z: ROOM.z0 + 1.5 }));
	}
	// 后墙(后部通道标高)
	const backY = tierY(LAYOUT.seating.rows - 1);
	list.push(box(ROOM.x1 - ROOM.x0, h, d, { x: 0, y: backY + h / 2, z: ROOM.z1 - d / 2 }));
	return mergeAll(list);
}

function buildCeilingLights(): { panels: Geo; housings: Geo; pools: Geo } {
	const { x, z0, z1, w } = LAYOUT.ceilingLights;
	const panels: Geo[] = [];
	const housings: Geo[] = [];
	const pools: Geo[] = [];
	const len = z1 - z0;
	for (const cx of x) {
		panels.push(plane(w, len, { x: cx, y: ROOM.h - 0.006, z: (z0 + z1) / 2, rx: Math.PI / 2 }));
		housings.push(rbox(w + 0.14, 0.014, len + 0.18, 0.004, 1, { x: cx, y: ROOM.h - 0.0035, z: (z0 + z1) / 2 }));
		// 台阶面上的光池(每个台阶一条)
		const rows = LAYOUT.seating.rows;
		for (let i = 0; i < rows; i++) {
			const fz = tierFrontZ(i);
			const zA = Math.max(fz + 0.02, z0);
			const zB = Math.min(fz + tierDepth(i) - 0.02, z1);
			if (zB - zA < 0.4) continue;
			const y = tierY(i) + 0.01;
			pools.push(
				quadFromCorners(
					new THREE.Vector3(cx - w * 2.4, y, zA),
					new THREE.Vector3(cx + w * 2.4, y, zA),
					new THREE.Vector3(cx + w * 2.4, y, zB),
					new THREE.Vector3(cx - w * 2.4, y, zB),
				),
			);
		}
	}
	return { panels: mergeAll(panels), housings: mergeAll(housings), pools: mergeAll(pools) };
}

interface PolyPoint {
	p: THREE.Vector3;
	uv: [number, number];
}

/**
 * 侧窗光斑: 把每一扇窗格沿光方向投到各层台阶面上, 并按台阶 z 范围裁剪。
 * 得到"阳光透过侧窗落在阶梯上"的斜向光带(白天/傍晚)。
 */
function buildSunPatches(side: 'left' | 'right', lightDir: THREE.Vector3): Geo {
	const wallX = side === 'left' ? ROOM.x0 : ROOM.x1;
	const { panes, mullion, y0, y1 } = LAYOUT.windows;
	const span = LAYOUT.windows.z1 - LAYOUT.windows.z0;
	const paneW = (span - (panes - 1) * mullion) / panes;
	const tris: Geo[] = [];

	// 每扇窗格的矩形 (y, z)
	const paneRects: Array<[number, number, number, number]> = [];
	for (let i = 0; i < panes; i++) {
		const a = LAYOUT.windows.z0 + i * (paneW + mullion);
		paneRects.push([y0, a, y1, a + paneW]);
	}

	const rows = LAYOUT.seating.rows;
	for (const [py0, pz0, py1, pz1] of paneRects) {
		for (let i = 0; i < rows; i++) {
			const Y = tierY(i);
			const zA = tierFrontZ(i) + 0.02;
			const zB = tierFrontZ(i) + tierDepth(i) - 0.02;
			// 投影到台阶面
			const corners: PolyPoint[] = (
				[
					[py0, pz0, 0, 0],
					[py1, pz0, 1, 0],
					[py1, pz1, 1, 1],
					[py0, pz1, 0, 1],
				] as Array<[number, number, number, number]>
			).map(([yy, zz, u, v]) => {
				const t = (Y - yy) / lightDir.y;
				return {
					p: new THREE.Vector3(wallX + t * lightDir.x, Y, zz + t * lightDir.z),
					uv: [u, v] as [number, number],
				};
			});
			let poly = corners;
			poly = clipPoly(poly, (p) => p.z >= zA, 'z', zA);
			poly = clipPoly(poly, (p) => p.z <= zB, 'z', zB);
			poly = clipPoly(poly, (p) => p.x >= ROOM.x0 - 0.1, 'x', ROOM.x0 - 0.1);
			poly = clipPoly(poly, (p) => p.x <= ROOM.x1 + 0.1, 'x', ROOM.x1 + 0.1);
			if (poly.length < 3) continue;
			for (let k = 1; k < poly.length - 1; k++) {
				const g = new THREE.BufferGeometry();
				const a = poly[0];
				const b = poly[k];
				const c = poly[k + 1];
				g.setAttribute(
					'position',
					new THREE.BufferAttribute(
						new Float32Array([a.p.x, a.p.y, a.p.z, b.p.x, b.p.y, b.p.z, c.p.x, c.p.y, c.p.z]),
						3,
					),
				);
				g.setAttribute(
					'uv',
					new THREE.BufferAttribute(new Float32Array([a.uv[0], a.uv[1], b.uv[0], b.uv[1], c.uv[0], c.uv[1]]), 2),
				);
				g.computeVertexNormals();
				tris.push(g);
			}
		}
	}
	if (!tris.length) return mergeAll([box(0.001, 0.001, 0.001, { x: 0, y: -60, z: 0 })]);
	return mergeAll(tris);
}

/** 半平面裁剪(插值 uv) */
function clipPoly(poly: PolyPoint[], keep: (p: THREE.Vector3) => boolean, axis: 'x' | 'z', value: number): PolyPoint[] {
	const out: PolyPoint[] = [];
	for (let i = 0; i < poly.length; i++) {
		const cur = poly[i];
		const nxt = poly[(i + 1) % poly.length];
		const curIn = keep(cur.p);
		const nxtIn = keep(nxt.p);
		if (curIn) out.push(cur);
		if (curIn !== nxtIn) {
			const denom = axis === 'x' ? nxt.p.x - cur.p.x : nxt.p.z - cur.p.z;
			const t = Math.abs(denom) < 1e-6 ? 0 : (value - (axis === 'x' ? cur.p.x : cur.p.z)) / denom;
			out.push({
				p: new THREE.Vector3().lerpVectors(cur.p, nxt.p, THREE.MathUtils.clamp(t, 0, 1)),
				uv: [cur.uv[0] + (nxt.uv[0] - cur.uv[0]) * t, cur.uv[1] + (nxt.uv[1] - cur.uv[1]) * t],
			});
		}
	}
	return out;
}

const _basis = new THREE.Matrix4();
const _rx = new THREE.Vector3();
const _ry = new THREE.Vector3();
const _rz = new THREE.Vector3();

function quad(dirY: THREE.Vector3, dirX: THREE.Vector3, center: THREE.Vector3, w: number, h: number): Geo {
	_rx.copy(dirX).normalize();
	_ry.copy(dirY).normalize();
	_rz.crossVectors(_rx, _ry).normalize();
	_basis.makeBasis(_rx, _ry, _rz).setPosition(center);
	const g = new THREE.PlaneGeometry(w, h);
	g.applyMatrix4(_basis);
	return g;
}

/** 侧窗斜射下来的假体积光片 */
function buildGodRays(perSide: number): Geo {
	const list: Geo[] = [];
	const zA = LAYOUT.windows.z0 + 0.55;
	const zB = LAYOUT.windows.z1 - 0.55;
	const length = 5.2;
	for (const sx of [ROOM.x0, ROOM.x1]) {
		const inward = sx < 0 ? 1 : -1;
		const dir = new THREE.Vector3(inward * 0.6, -0.8, 0);
		for (let i = 0; i < perSide; i++) {
			const z = perSide === 1 ? (zA + zB) / 2 : zA + ((zB - zA) * i) / (perSide - 1);
			const start = new THREE.Vector3(sx + inward * 0.06, LAYOUT.windows.y1 - 0.1, z);
			const center = start.clone().addScaledVector(dir, length / 2);
			list.push(quad(dir, new THREE.Vector3(0, 0, 1), center, 1.3, length));
		}
	}
	return mergeAll(list);
}

function buildExitSign(): Geo {
	const backY = tierY(LAYOUT.seating.rows - 1);
	const d = LAYOUT.doors.back;
	return box(d.w * 0.7, 0.15, 0.05, { x: d.x, y: backY + d.h + 0.24, z: ROOM.z1 - 0.04 });
}

/** 各昼夜关键帧的太阳光行进方向(与 lighting.ts 的 KEYS 对应) */
const LIGHT_DIR_DAY = new THREE.Vector3(-0.72, -0.5, 0.48).normalize();
const LIGHT_DIR_DUSK = new THREE.Vector3(0.85, -0.2, 0.35).normalize();

export function buildShell(mats: ClassroomMaterials, godRaysPerSide: number): ShellBuild {
	const walls = new THREE.Mesh(buildWalls(), mats.wall);
	walls.name = 'classroom_walls';
	const ceiling = new THREE.Mesh(buildCeiling(), mats.ceiling);
	ceiling.name = 'classroom_ceiling';
	const tiers = new THREE.Mesh(buildTiers(), mats.tier);
	tiers.name = 'classroom_tiers';
	const tierNosing = new THREE.Mesh(buildTierNosing(), mats.deskPanel);
	tierNosing.name = 'classroom_tierNosing';
	const stage = new THREE.Mesh(buildStage(), mats.stage);
	stage.name = 'classroom_stage';
	const win = buildWindows();
	const glass = new THREE.Mesh(win.glass, mats.glass);
	glass.name = 'classroom_windowGlass';
	const windowFrames = new THREE.Mesh(win.frames, mats.metal);
	windowFrames.name = 'classroom_windowFrames';
	const sky = buildSky().map((g, i) => {
		const m = new THREE.Mesh(g, mats.sky);
		m.name = `classroom_sky_${i}`;
		return m;
	});
	const corridors = buildCorridors().map((g, i) => {
		const m = new THREE.Mesh(g, mats.corridor);
		m.name = `classroom_corridor_${i}`;
		return m;
	});
	const doorFrames = new THREE.Mesh(buildDoorFrames(), mats.metal);
	doorFrames.name = 'classroom_doorFrames';
	const panels = new THREE.Mesh(buildPanels(), mats.panel);
	panels.name = 'classroom_acousticPanels';
	const skirting = new THREE.Mesh(buildSkirting(), mats.skirt);
	skirting.name = 'classroom_skirting';
	const lights = buildCeilingLights();
	const lightPanels = new THREE.Mesh(lights.panels, mats.ceilingLight);
	lightPanels.name = 'classroom_lightPanels';
	const lightHousings = new THREE.Mesh(lights.housings, mats.ceilingLight);
	lightHousings.name = 'classroom_lightHousings';
	const lightPools = new THREE.Mesh(lights.pools, mats.lightPool);
	lightPools.name = 'classroom_lightPools';
	lightPools.renderOrder = 2;
	const sunPatchRight = new THREE.Mesh(buildSunPatches('right', LIGHT_DIR_DAY), mats.sunPatchRight);
	sunPatchRight.name = 'classroom_sunPatchRight';
	sunPatchRight.renderOrder = 2;
	const sunPatchLeft = new THREE.Mesh(buildSunPatches('left', LIGHT_DIR_DUSK), mats.sunPatchLeft);
	sunPatchLeft.name = 'classroom_sunPatchLeft';
	sunPatchLeft.renderOrder = 2;
	const godRays = new THREE.Mesh(buildGodRays(godRaysPerSide), mats.godRay);
	godRays.name = 'classroom_godRays';
	godRays.renderOrder = 3;
	const exitSign = new THREE.Mesh(buildExitSign(), mats.ceilingLight);
	exitSign.name = 'classroom_exitSign';
	const floor = new THREE.Mesh(
		bakeAO(box(ROOM.x1 - ROOM.x0, 0.4, ROOM.z1 - ROOM.z0, { x: 0, y: -0.4, z: (ROOM.z0 + ROOM.z1) / 2 }), (p) =>
			cornerAO(p.x, p.z),
		),
		mats.floor,
	);
	floor.name = 'classroom_floorBase';

	const meshes = [
		walls,
		ceiling,
		tiers,
		tierNosing,
		stage,
		glass,
		windowFrames,
		doorFrames,
		panels,
		skirting,
		lightPanels,
		lightHousings,
		exitSign,
		floor,
		...sky,
		...corridors,
	];
	for (const m of meshes) {
		m.receiveShadow = true;
		m.castShadow = false;
	}
	panels.receiveShadow = true;
	skirting.castShadow = true;
	lightPanels.castShadow = false;
	lightHousings.castShadow = false;

	return {
		walls,
		ceiling,
		tiers,
		tierNosing,
		stage,
		glass,
		windowFrames,
		sky,
		corridors,
		doorFrames,
		panels,
		skirting,
		lightPanels,
		lightHousings,
		lightPools,
		sunPatchRight,
		sunPatchLeft,
		godRays,
		exitSign,
		meshes,
		sampleMeshes: [walls, ceiling, tiers, tierNosing, stage, windowFrames, doorFrames, panels, skirting, lightHousings, floor],
	};
}
