import * as THREE from 'three';
import { LAYOUT, SEAT_YAW, deskSpanX, deskZ, seatPosition, seatX, tierY } from '../layout';
import { box, type Geo, mergeAll, plane, rbox } from '../geom';
import type { ClassroomMaterials } from '../materials';
import type { SeatAnchor } from '../types';

const DESK_TOP = LAYOUT.seating.deskTop;
/** 笔记本铰链相对机身中心的 z */
const LAPTOP_HINGE_Z = -0.05;
const LAPTOP_LID_ANGLE = (-104 * Math.PI) / 180;
/** 笔记本屏幕界面变体数量(与 materials.laptopScreens 对应) */
export const SCREEN_VARIANTS = 4;

export interface LaptopGeometry {
	body: Geo;
	screen: Geo;
	/** 屏幕中心相对笔记本原点(桌面)的局部坐标 */
	screenOffset: THREE.Vector3;
}

function hingeXform(g: Geo, hingeZ: number, hingeY: number, angle: number): Geo {
	return g.applyMatrix4(new THREE.Matrix4().makeRotationX(angle)).translate(0, hingeY, hingeZ);
}

/** 简化笔记本(批量实例化): 机身 + 屏幕, 铰链在后侧, 屏幕朝向 +Z(学生) */
export function buildLaptopGeometry(): LaptopGeometry {
	const baseZ = 0.055;
	const base = box(0.32, 0.012, 0.21, { y: 0.006, z: baseZ });
	const lid = mergeAll([rbox(0.32, 0.006, 0.205, 0.0025, 1, { y: 0, z: 0.1025 })]);
	const screenLocal = plane(0.292, 0.16425, { y: -0.0034, z: 0.1025, rx: Math.PI / 2 });
	hingeXform(lid, LAPTOP_HINGE_Z, 0.012, LAPTOP_LID_ANGLE);
	hingeXform(screenLocal, LAPTOP_HINGE_Z, 0.012, LAPTOP_LID_ANGLE);

	const screenOffset = new THREE.Vector3(0, -0.0034, 0.1025)
		.applyMatrix4(new THREE.Matrix4().makeRotationX(LAPTOP_LID_ANGLE))
		.add(new THREE.Vector3(0, 0.012, LAPTOP_HINGE_Z));

	return { body: mergeAll([base, lid]), screen: screenLocal, screenOffset };
}

/** 主角笔记本: 独立精细网格(键盘、转轴、边框), 屏幕为 16:9 平面 */
export interface HeroLaptop {
	group: THREE.Group;
	screen: THREE.Mesh;
	frame: THREE.Mesh;
	screenWidth: number;
	screenHeight: number;
}

export function buildHeroLaptop(mats: ClassroomMaterials): HeroLaptop {
	const group = new THREE.Group();
	group.name = 'heroLaptop';

	const screenW = 0.33;
	const screenH = (screenW * 9) / 16;
	const lidW = 0.345;
	const lidH = 0.228;
	const lidT = 0.006;
	const lidAngle = LAPTOP_LID_ANGLE;
	const hingeZ = -0.056;
	const hingeY = 0.0125;

	const baseGeo = rbox(0.345, 0.013, 0.238, 0.005, 2, { y: 0.0065, z: 0.062 });
	const base = new THREE.Mesh(baseGeo, mats.heroBody);
	base.name = 'heroLaptop_base';
	base.castShadow = true;
	base.receiveShadow = true;
	group.add(base);

	const keyboard = new THREE.Mesh(plane(0.286, 0.116, { y: 0.0132, z: 0.05, rx: -Math.PI / 2 }), mats.heroKey);
	keyboard.name = 'heroLaptop_keyboard';
	group.add(keyboard);

	const pad = new THREE.Mesh(rbox(0.098, 0.002, 0.06, 0.001, 1, { y: 0.0138, z: 0.145 }), mats.frame);
	pad.name = 'heroLaptop_trackpad';
	group.add(pad);

	const hingeGeo = mergeAll([cylGeo(0.0065, 0.335, hingeY + 0.002, hingeZ), cylGeo(0.004, 0.05, hingeY - 0.004, hingeZ + 0.08)]);
	const hinge = new THREE.Mesh(hingeGeo, mats.heroBody);
	hinge.name = 'heroLaptop_hinge';
	group.add(hinge);

	const lidGroup = new THREE.Group();
	lidGroup.name = 'heroLaptop_lidGroup';
	lidGroup.position.set(0, hingeY, hingeZ);
	lidGroup.rotation.x = lidAngle;
	group.add(lidGroup);

	const lidGeo = rbox(lidW, lidT, lidH, 0.0035, 2, { z: lidH / 2 });
	const lid = new THREE.Mesh(lidGeo, mats.heroBody);
	lid.name = 'heroLaptop_lid';
	lid.castShadow = true;
	lidGroup.add(lid);

	const bezel = new THREE.Mesh(plane(lidW - 0.008, lidH - 0.01, { y: -lidT / 2 - 0.0004, z: lidH / 2, rx: Math.PI / 2 }), mats.frame);
	bezel.name = 'heroLaptop_bezel';
	lidGroup.add(bezel);

	// 屏幕: 16:9 平面, 自发光, 不受雾影响; mesh 原点 = 屏幕中心
	const screenMat = mats.heroScreen.clone();
	screenMat.name = 'heroScreenMaterial';
	const screen = new THREE.Mesh(plane(screenW, screenH), screenMat);
	screen.name = 'heroScreen';
	screen.position.set(0, -lidT / 2 - 0.0012, lidH / 2);
	screen.rotation.x = Math.PI / 2;
	screen.renderOrder = 1;
	lidGroup.add(screen);

	return { group, screen, frame: lid, screenWidth: screenW, screenHeight: screenH };
}

function cylGeo(radius: number, length: number, y: number, z: number): Geo {
	const g = new THREE.CylinderGeometry(radius, radius, length, 8, 1, false);
	g.rotateZ(Math.PI / 2);
	g.translate(0, y, z);
	return g;
}

/** 折叠椅: 原点在椅面中心的地面上, 靠背位于 +Z(学生面向 -Z) */
export function buildChairGeometry(): Geo {
	return mergeAll([
		rbox(0.46, 0.04, 0.44, 0.014, 1, { y: 0.45 }),
		rbox(0.44, 0.36, 0.035, 0.012, 1, { y: 0.63, z: 0.2, rx: 0.1 }),
		box(0.022, 0.45, 0.022, { x: -0.19, y: 0.225, z: -0.17 }),
		box(0.022, 0.45, 0.022, { x: 0.19, y: 0.225, z: -0.17 }),
		box(0.022, 0.45, 0.022, { x: -0.19, y: 0.225, z: 0.16 }),
		box(0.022, 0.45, 0.022, { x: 0.19, y: 0.225, z: 0.16 }),
		box(0.4, 0.02, 0.02, { y: 0.14, z: 0.16 }),
		box(0.4, 0.02, 0.02, { y: 0.14, z: -0.17 }),
	]);
}

/** 连排长桌: 桌面 + 支撑(面板单独一个几何, 用深灰材质) */
export function buildDeskTopGeometry(): Geo {
	const [x0, x1] = deskSpanX();
	const len = x1 - x0;
	const supports: Geo[] = [];
	for (const sx of [-3.2, -1.07, 1.07, 3.2]) {
		supports.push(box(0.045, DESK_TOP - 0.045, 0.44, { x: sx, y: (DESK_TOP - 0.045) / 2, z: -0.01 }));
	}
	return mergeAll([
		rbox(len, 0.045, LAYOUT.seating.deskDepth, 0.018, 1, { y: DESK_TOP - 0.0225 }),
		// 桌面后缘线槽
		rbox(len, 0.02, 0.05, 0.006, 1, { y: DESK_TOP - 0.05, z: -LAYOUT.seating.deskDepth / 2 + 0.03 }),
		...supports,
	]);
}

export function buildDeskPanelGeometry(): Geo {
	const [x0, x1] = deskSpanX();
	const len = x1 - x0;
	return mergeAll([rbox(len, 0.4, 0.022, 0.01, 1, { y: 0.49, z: -LAYOUT.seating.deskDepth / 2 + 0.011 })]);
}

export interface SeatingBuild {
	desks: THREE.InstancedMesh;
	deskPanels: THREE.InstancedMesh;
	chairs: THREE.InstancedMesh;
	laptopBodies: THREE.InstancedMesh;
	/** 每种界面变体一个 InstancedMesh(合起来是全部笔记本屏幕) */
	laptopScreens: THREE.InstancedMesh[];
	/** 桌面屏幕反光贴片 */
	screenSpills: THREE.InstancedMesh;
	/** 桌子/椅子的接触阴影 */
	deskShadows: THREE.InstancedMesh;
	chairShadows: THREE.InstancedMesh;
	heroLaptop: HeroLaptop;
	seats: SeatAnchor[];
	heroSeat: SeatAnchor;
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

export function buildSeating(mats: ClassroomMaterials, laptopRatio = 0.78, seed = 20260417): SeatingBuild {
	const { rows, cols } = LAYOUT.seating;
	const heroRow = LAYOUT.hero.row;
	const heroCol = LAYOUT.hero.col;
	const rand = mulberry32(seed);

	const desks = new THREE.InstancedMesh(buildDeskTopGeometry(), mats.desk, rows);
	desks.name = 'classroom_desks';
	desks.castShadow = true;
	desks.receiveShadow = true;
	const deskPanels = new THREE.InstancedMesh(buildDeskPanelGeometry(), mats.deskPanel, rows);
	deskPanels.name = 'classroom_deskPanels';
	deskPanels.castShadow = true;
	deskPanels.receiveShadow = true;

	const chairs = new THREE.InstancedMesh(buildChairGeometry(), mats.chair, rows * cols);
	chairs.name = 'classroom_chairs';
	chairs.castShadow = true;
	chairs.receiveShadow = true;

	const laptopGeo = buildLaptopGeometry();
	const laptopSeats: Array<{ row: number; col: number; variant: number }> = [];
	for (let r = 0; r < rows; r++) {
		for (let c = 0; c < cols; c++) {
			if (r === heroRow && c === heroCol) continue;
			if (rand() < laptopRatio) {
				// 界面变体分布: 多数浅色
				const roll = rand();
				const variant = roll < 0.34 ? 0 : roll < 0.62 ? 1 : roll < 0.85 ? 2 : 3;
				laptopSeats.push({ row: r, col: c, variant });
			}
		}
	}
	const byVariant: Array<Array<{ row: number; col: number }>> = [[], [], [], []];
	for (const s of laptopSeats) byVariant[s.variant].push(s);

	const laptopBodies = new THREE.InstancedMesh(laptopGeo.body, mats.metal, laptopSeats.length);
	laptopBodies.name = 'classroom_laptopBodies';
	laptopBodies.castShadow = true;
	laptopBodies.receiveShadow = true;

	const laptopScreens = byVariant.map((list, i) => {
		const mesh = new THREE.InstancedMesh(laptopGeo.screen, mats.laptopScreens[i], list.length);
		mesh.name = `classroom_laptopScreens_${i}`;
		return mesh;
	});

	// 桌面屏幕反光贴片(柔和冷光, 加色)
	const spillGeo = plane(0.62, 0.46, { rx: -Math.PI / 2 });
	const screenSpills = new THREE.InstancedMesh(spillGeo, mats.screenSpill, laptopSeats.length + 1);
	screenSpills.name = 'classroom_screenSpills';
	screenSpills.renderOrder = 2;

	// 接触阴影
	const shadowGeo = plane(1, 1, { rx: -Math.PI / 2 });
	const deskShadows = new THREE.InstancedMesh(shadowGeo, mats.contactShadow, rows);
	deskShadows.name = 'classroom_deskShadows';
	deskShadows.renderOrder = 1;
	const chairShadows = new THREE.InstancedMesh(shadowGeo, mats.contactShadow, rows * cols);
	chairShadows.name = 'classroom_chairShadows';
	chairShadows.renderOrder = 1;

	const m = new THREE.Matrix4();
	const q = new THREE.Quaternion();
	const pos = new THREE.Vector3();
	const scl = new THREE.Vector3(1, 1, 1);
	const e = new THREE.Euler();
	const flat = new THREE.Quaternion().setFromEuler(new THREE.Euler(0, 0, 0));

	// 桌子 + 桌下接触阴影
	for (let r = 0; r < rows; r++) {
		pos.set(0, tierY(r), deskZ(r));
		q.identity();
		m.compose(pos, q, scl);
		desks.setMatrixAt(r, m);
		deskPanels.setMatrixAt(r, m);
		pos.set(0, tierY(r) + 0.004, deskZ(r) + 0.02);
		scl.set(7.4, 1, 0.95);
		m.compose(pos, flat, scl);
		deskShadows.setMatrixAt(r, m);
		scl.set(1, 1, 1);
	}

	// 椅子 + 椅下接触阴影
	let chairIndex = 0;
	for (let r = 0; r < rows; r++) {
		for (let c = 0; c < cols; c++) {
			const [px, py, pz] = seatPosition(r, c);
			pos.set(px, py, pz);
			e.set(0, (rand() - 0.5) * 0.06, 0);
			q.setFromEuler(e);
			m.compose(pos, q, scl);
			chairs.setMatrixAt(chairIndex, m);
			pos.set(px, py + 0.004, pz + 0.02);
			scl.set(0.68, 1, 0.62);
			m.compose(pos, flat, scl);
			chairShadows.setMatrixAt(chairIndex, m);
			scl.set(1, 1, 1);
			chairIndex++;
		}
	}

	// 笔记本 + 桌面反光（严格对齐座位中心正前方，不加随机位移/偏航，确保键盘正对学生双手）
	const laptopBySeat = new Map<string, THREE.Vector3>();
	const variantIndex = [0, 0, 0, 0];
	let spillIndex = 0;
	for (const s of laptopSeats) {
		const [px] = seatPosition(s.row, s.col);
		pos.set(px, tierY(s.row) + DESK_TOP + 0.001, deskZ(s.row) + 0.04);
		q.identity();
		m.compose(pos, q, scl);
		laptopBodies.setMatrixAt(laptopSeats.indexOf(s), m);
		const vi = variantIndex[s.variant]++;
		laptopScreens[s.variant].setMatrixAt(vi, m);
		const screenWorld = laptopGeo.screenOffset.clone().applyMatrix4(m);
		laptopBySeat.set(`${s.row}:${s.col}`, screenWorld);

		// 反光贴片: 笔记本前方桌面（与机身同一中心线）
		pos.set(px, tierY(s.row) + DESK_TOP + 0.0025, deskZ(s.row) + 0.16);
		m.compose(pos, flat, scl);
		screenSpills.setMatrixAt(spillIndex++, m);
	}

	for (const mesh of [desks, deskPanels, chairs, laptopBodies, screenSpills, deskShadows, chairShadows, ...laptopScreens]) {
		mesh.instanceMatrix.needsUpdate = true;
		mesh.computeBoundingSphere();
	}
	desks.count = rows;
	deskPanels.count = rows;

	// 主角笔记本
	const hero = buildHeroLaptop(mats);
	const heroSeatPos = seatPosition(heroRow, heroCol);
	const heroLaptopPos = new THREE.Vector3(seatX(heroCol), tierY(heroRow) + DESK_TOP + 0.001, deskZ(heroRow) + 0.04);
	hero.group.position.copy(heroLaptopPos);
	hero.group.rotation.y = 0;
	hero.group.updateMatrixWorld(true);
	const heroScreenCenter = new THREE.Vector3();
	hero.screen.getWorldPosition(heroScreenCenter);

	// 主角笔记本的桌面反光
	pos.set(heroLaptopPos.x, tierY(heroRow) + DESK_TOP + 0.0025, deskZ(heroRow) + 0.16);
	scl.set(1.15, 1, 1.15);
	m.compose(pos, flat, scl);
	screenSpills.setMatrixAt(spillIndex++, m);
	scl.set(1, 1, 1);
	screenSpills.instanceMatrix.needsUpdate = true;
	screenSpills.computeBoundingSphere();

	const seats: SeatAnchor[] = [];
	for (let r = 0; r < rows; r++) {
		for (let c = 0; c < cols; c++) {
			const [px, py, pz] = seatPosition(r, c);
			const isHero = r === heroRow && c === heroCol;
			const screenCenter = isHero ? heroScreenCenter.clone() : laptopBySeat.get(`${r}:${c}`)?.clone() ?? null;
			seats.push({
				index: r * cols + c,
				row: r,
				col: c,
				isHero,
				hasLaptop: isHero || screenCenter !== null,
				position: new THREE.Vector3(px, py, pz),
				yaw: SEAT_YAW,
				tierY: tierY(r),
				deskPosition: new THREE.Vector3(0, tierY(r) + DESK_TOP, deskZ(r)),
				screenCenter,
				laptopPosition: isHero ? heroLaptopPos.clone() : new THREE.Vector3(px, tierY(r) + DESK_TOP + 0.001, deskZ(r) + 0.04),
				occupant: null,
				state: null,
			});
		}
	}

	const heroSeat = seats[heroRow * cols + heroCol];
	void heroSeatPos;

	return {
		desks,
		deskPanels,
		chairs,
		laptopBodies,
		laptopScreens,
		screenSpills,
		deskShadows,
		chairShadows,
		heroLaptop: hero,
		seats,
		heroSeat,
	};
}
