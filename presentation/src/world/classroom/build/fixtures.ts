import * as THREE from 'three';
import { LAYOUT } from '../layout';
import { box, type Geo, mergeAll, plane, rbox } from '../geom';
import type { ClassroomMaterials } from '../materials';

export interface FixturesBuild {
	/** 投影幕布内容面(可替换贴图) */
	frontScreen: THREE.Mesh;
	/** 幕布亮度衰减层 */
	screenVignette: THREE.Mesh;
	/** 幕布周围投影光晕 */
	screenHalo: THREE.Mesh;
	frontScreenFrame: THREE.Mesh;
	/** 幕布两侧白板 */
	whiteboards: THREE.Mesh;
	whiteboardFrames: THREE.Mesh;
	lectern: THREE.Mesh;
	/** 讲桌上的小屏(冷蓝发光) */
	lecternScreen: THREE.Mesh;
	/** 讲桌麦克风 */
	microphone: THREE.Mesh;
	/** 讲台前沿细线 */
	stageLine: THREE.Mesh;
	meshes: THREE.Mesh[];
	sampleMeshes: THREE.Mesh[];
}

function buildScreenFrame(): Geo {
	const s = LAYOUT.frontScreen;
	const t = 0.06;
	const d = 0.09;
	const list: Geo[] = [
		box(t, s.h + t * 2, d, { x: s.cx - s.w / 2 - t / 2, y: s.cy, z: s.z + 0.012 }),
		box(t, s.h + t * 2, d, { x: s.cx + s.w / 2 + t / 2, y: s.cy, z: s.z + 0.012 }),
		box(s.w + t * 2, t, d, { x: s.cx, y: s.cy - s.h / 2 - t / 2, z: s.z + 0.012 }),
		box(s.w + t * 2, t, d, { x: s.cx, y: s.cy + s.h / 2 + t / 2, z: s.z + 0.012 }),
		// 顶部落幕盒
		rbox(s.w + 0.34, 0.14, 0.18, 0.02, 1, { x: s.cx, y: s.cy + s.h / 2 + 0.12, z: s.z + 0.03 }),
	];
	return mergeAll(list);
}

function buildWhiteboardSurfaces(): Geo {
	return mergeAll(LAYOUT.whiteboards.map((b) => plane(b.w, b.h, { x: b.cx, y: b.cy, z: LAYOUT.whiteboardZ })));
}

function buildWhiteboardFrames(): Geo {
	const list: Geo[] = [];
	const t = 0.034;
	for (const b of LAYOUT.whiteboards) {
		const z = LAYOUT.whiteboardZ + 0.008;
		list.push(box(t, b.h + t * 2, 0.045, { x: b.cx - b.w / 2 - t / 2, y: b.cy, z }));
		list.push(box(t, b.h + t * 2, 0.045, { x: b.cx + b.w / 2 + t / 2, y: b.cy, z }));
		list.push(box(b.w + t * 2, t, 0.045, { x: b.cx, y: b.cy + b.h / 2 + t / 2, z }));
		list.push(box(b.w + t * 2, t, 0.045, { x: b.cx, y: b.cy - b.h / 2 - t / 2, z }));
		// 笔槽 + 笔
		const trayY = b.cy - b.h / 2 - 0.055;
		list.push(rbox(b.w * 0.55, 0.03, 0.085, 0.008, 1, { x: b.cx, y: trayY, z: LAYOUT.whiteboardZ + 0.055 }));
		for (let i = 0; i < 2; i++) {
			const g = new THREE.CylinderGeometry(0.0085, 0.0085, 0.13, 6, 1, false);
			g.rotateZ(Math.PI / 2 + (i === 0 ? 0.02 : -0.015));
			g.translate(b.cx - 0.16 + i * 0.06, trayY + 0.022, LAYOUT.whiteboardZ + 0.055);
			list.push(g);
		}
		list.push(rbox(0.12, 0.028, 0.05, 0.008, 1, { x: b.cx + 0.3, y: trayY + 0.023, z: LAYOUT.whiteboardZ + 0.055 }));
	}
	return mergeAll(list);
}

function buildLectern(): { body: Geo; screen: Geo; mic: Geo } {
	const l = LAYOUT.lectern;
	const y0 = LAYOUT.stage.h;
	const body = mergeAll([
		rbox(0.7, 0.035, 0.54, 0.012, 1, { x: l.x, y: y0 + 0.018, z: l.z }),
		rbox(0.62, 1.02, 0.46, 0.02, 1, { x: l.x, y: y0 + 0.05 + 0.51, z: l.z }),
		rbox(0.66, 0.032, 0.5, 0.012, 1, { x: l.x, y: y0 + 1.09, z: l.z + 0.03, rx: -0.2 }),
		rbox(0.66, 0.09, 0.03, 0.01, 1, { x: l.x, y: y0 + 1.14, z: l.z - 0.22 }),
	]);
	const screen = plane(0.3, 0.19, { x: l.x, y: y0 + 1.108, z: l.z + 0.04, rx: -Math.PI / 2 - 0.2 });
	const micParts: Geo[] = [];
	const stem = new THREE.CylinderGeometry(0.006, 0.008, 0.3, 6, 1, false);
	stem.translate(0, 0.15, 0);
	stem.applyMatrix4(new THREE.Matrix4().makeRotationZ(0.16).premultiply(new THREE.Matrix4().makeRotationX(0.18)));
	stem.translate(l.x + 0.22, y0 + 1.1, l.z - 0.02);
	const head = new THREE.SphereGeometry(0.017, 8, 6);
	head.translate(l.x + 0.265, y0 + 1.39, l.z - 0.047);
	micParts.push(stem, head);
	return { body, screen, mic: mergeAll(micParts) };
}

export function buildFixtures(mats: ClassroomMaterials): FixturesBuild {
	const s = LAYOUT.frontScreen;

	// mesh 原点 = 屏幕中心(相机机位依赖该原点)
	const frontScreen = new THREE.Mesh(plane(s.w, s.h), mats.projector);
	frontScreen.name = 'frontScreen';
	frontScreen.position.set(s.cx, s.cy, s.z);

	// 投影光晕(幕布四周柔和泛光)
	const screenHalo = new THREE.Mesh(plane(s.w + 1.5, s.h + 1.3), mats.screenHalo);
	screenHalo.name = 'frontScreenHalo';
	screenHalo.position.set(s.cx, s.cy, s.z + 0.006);
	screenHalo.renderOrder = 1;

	const screenVignette = new THREE.Mesh(plane(s.w, s.h), mats.projectorVignette);
	screenVignette.name = 'frontScreenVignette';
	screenVignette.position.set(s.cx, s.cy, s.z + 0.004);
	screenVignette.renderOrder = 2;

	const frontScreenFrame = new THREE.Mesh(buildScreenFrame(), mats.frame);
	frontScreenFrame.name = 'frontScreenFrame';
	frontScreenFrame.castShadow = true;

	// 幕布身后的衬托墙面(浅中冷灰), 让白底 PPT 边界清楚
	const screenWall = new THREE.Mesh(
		plane(6.6, 3.7, { x: 0, y: 3.12, z: LAYOUT.frontScreen.z - 0.035 }),
		mats.screenWall,
	);
	screenWall.name = 'frontScreenWall';
	screenWall.receiveShadow = true;

	const whiteboards = new THREE.Mesh(buildWhiteboardSurfaces(), mats.board);
	whiteboards.name = 'whiteboards';
	const whiteboardFrames = new THREE.Mesh(buildWhiteboardFrames(), mats.metal);
	whiteboardFrames.name = 'whiteboardFrames';
	whiteboardFrames.castShadow = true;

	const lecternParts = buildLectern();
	const lectern = new THREE.Mesh(lecternParts.body, mats.desk);
	lectern.name = 'lectern';
	lectern.castShadow = true;
	lectern.receiveShadow = true;
	const lecternScreen = new THREE.Mesh(lecternParts.screen, mats.laptopScreens[1]);
	lecternScreen.name = 'lecternScreen';
	const microphone = new THREE.Mesh(lecternParts.mic, mats.frame);
	microphone.name = 'microphone';

	// 讲台前沿细线
	const stageLine = new THREE.Mesh(
		mergeAll([
			box(LAYOUT.room.x1 - LAYOUT.room.x0 - 0.1, 0.022, 0.022, {
				x: 0,
				y: LAYOUT.stage.h + 0.011,
				z: LAYOUT.stage.z1 - 0.055,
			}),
		]),
		mats.frame,
	);
	stageLine.name = 'stageEdgeLine';

	const meshes = [screenWall, frontScreen, screenHalo, frontScreenFrame, whiteboards, whiteboardFrames, lectern, lecternScreen, microphone, stageLine];
	for (const m of meshes) m.receiveShadow = true;
	screenHalo.castShadow = false;
	frontScreen.castShadow = false;

	return {
		frontScreen,
		screenVignette,
		screenHalo,
		frontScreenFrame,
		whiteboards,
		whiteboardFrames,
		lectern,
		lecternScreen,
		microphone,
		stageLine,
		meshes,
		sampleMeshes: [screenWall, frontScreenFrame, whiteboardFrames, lectern, frontScreen, stageLine],
	};
}
