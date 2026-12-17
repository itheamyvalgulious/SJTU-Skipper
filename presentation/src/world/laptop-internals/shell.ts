import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/examples/jsm/geometries/RoundedBoxGeometry.js';
import { mergeGeometries } from 'three/examples/jsm/utils/BufferGeometryUtils.js';
import { SHELL } from './layout';
import type { LaptopMaterials } from './materials';

/** 合并几何(自动统一 indexed/non-indexed, 避免 mergeGeometries 返回 null) */
function mergeAll(geos: THREE.BufferGeometry[]): THREE.BufferGeometry {
	const normalized = geos.map((g) => (g.index ? g.toNonIndexed() : g));
	const merged = mergeGeometries(normalized, false);
	if (!merged) throw new Error('mergeGeometries failed');
	return merged;
}

/**
 * 笔记本顶盖(C 面)内侧: 铝合金面板 + 键帽背面矩阵 + 转轴 + 排线。
 * 镜头从两块面板之间的缝隙( slitZ )俯冲穿过。
 */
export function buildShell(mats: LaptopMaterials): {
	group: THREE.Group;
	setVisible(visible: boolean): void;
} {
	const group = new THREE.Group();
	group.name = 'shell';
	const yMid = (SHELL.panelBottom + SHELL.panelTop) / 2;
	const thickness = SHELL.panelTop - SHELL.panelBottom;
	const width = SHELL.deckHalfW * 2;
	const dummy = new THREE.Object3D();

	// 两块面板: 转轴侧 + 键盘侧, 中间留缝(单材质, 减少 draw call)
	const hingePanelDepth = SHELL.slitZ - SHELL.slitHalf - SHELL.deckBackZ;
	const hingePanel = new THREE.Mesh(new THREE.BoxGeometry(width, thickness, hingePanelDepth), mats.deckAlu);
	hingePanel.position.set(0, yMid, (SHELL.deckBackZ + SHELL.slitZ - SHELL.slitHalf) / 2);
	hingePanel.name = 'deck-hinge';
	group.add(hingePanel);

	const keyPanelDepth = SHELL.deckFrontZ - (SHELL.slitZ + SHELL.slitHalf);
	const keyPanel = new THREE.Mesh(new THREE.BoxGeometry(width, thickness, keyPanelDepth), mats.deckAlu);
	keyPanel.position.set(0, yMid, (SHELL.slitZ + SHELL.slitHalf + SHELL.deckFrontZ) / 2);
	keyPanel.name = 'deck-keys';
	group.add(keyPanel);

	// 缝口机加工亮边
	const edgeMat = mats.cpuLid;
	for (const z of [SHELL.slitZ - SHELL.slitHalf - 0.02, SHELL.slitZ + SHELL.slitHalf + 0.02]) {
		const lip = new THREE.Mesh(new THREE.BoxGeometry(width, 0.08, 0.05), edgeMat);
		lip.position.set(0, SHELL.panelBottom + 0.04, z);
		group.add(lip);
	}

	// 裙边(四个侧壁, 向下 1.1)
	const skirtH = 1.15;
	const skirtY = SHELL.panelBottom - skirtH / 2;
	const wallT = 0.22;
	const skirtMat = mats.deckInner;
	const skirtParts: THREE.BufferGeometry[] = [];
	for (const dir of [-1, 1]) {
		const side = new THREE.BoxGeometry(wallT, skirtH, SHELL.deckFrontZ - SHELL.deckBackZ);
		side.translate(dir * (SHELL.deckHalfW - wallT / 2), skirtY, 0);
		skirtParts.push(side);
		const end = new THREE.BoxGeometry(width, skirtH, wallT);
		end.translate(0, skirtY, dir > 0 ? SHELL.deckFrontZ - wallT / 2 : SHELL.deckBackZ + wallT / 2);
		skirtParts.push(end);
	}
	const skirt = new THREE.Mesh(mergeAll(skirtParts), skirtMat);
	skirt.name = 'deck-skirt';
	group.add(skirt);

	// --- 键帽背面矩阵 ---
	const keyW = 2.9;
	const keyH = 0.8;
	const keyPitch = 3.32;
	const rows = [-11.4, -8.08, -4.76, -1.44, 1.88, 5.2];
	const cols = 16;
	const keyZStart = rows[0];
	const keyGeo = new RoundedBoxGeometry(keyW, keyH, keyW, 1, 0.1);
	const skip = new Set<string>();
	for (let r = 0; r < rows.length; r++) {
		skip.add(`${r}-0`);
		skip.add(`${r}-15`);
	}
	// 空格行(最靠近使用者的一排 r=0): 中间大键, 其余位置留给修饰键
	for (let c = 3; c <= 12; c++) skip.add(`0-${c}`);
	const keys = new THREE.InstancedMesh(keyGeo, mats.key, cols * rows.length);
	let keyCount = 0;
	for (let r = 0; r < rows.length; r++) {
		for (let c = 0; c < cols; c++) {
			if (skip.has(`${r}-${c}`)) continue;
			const x = (c - (cols - 1) / 2) * keyPitch;
			dummy.position.set(x, SHELL.panelBottom - keyH / 2 - 0.02, keyZStart + (rows.length - 1 - r) * keyPitch);
			dummy.rotation.set(0, 0, 0);
			dummy.scale.set(1, 1, 1);
			dummy.updateMatrix();
			keys.setMatrixAt(keyCount++, dummy.matrix);
		}
	}
	keys.count = keyCount;
	keys.instanceMatrix.needsUpdate = true;
	keys.name = 'keycaps-inside';
	group.add(keys);
	// 空格键(与 r=0 同排)
	const spacebar = new THREE.Mesh(new RoundedBoxGeometry(29.0, keyH, keyW, 1, 0.1), mats.key);
	spacebar.position.set(-0.3, SHELL.panelBottom - keyH / 2 - 0.02, keyZStart + (rows.length - 1) * keyPitch);
	group.add(spacebar);

	// --- 触控板内侧 (键盘面板前部) ---
	const tpZ = 11.4;
	const tpPlate = new THREE.Mesh(new RoundedBoxGeometry(13.6, 0.3, 6.0, 2, 0.1), mats.touchpad);
	tpPlate.position.set(0, SHELL.panelBottom - 0.16, tpZ);
	group.add(tpPlate);
	const tpFrame = new THREE.Mesh(new THREE.BoxGeometry(14.0, 0.14, 6.4), mats.key);
	tpFrame.position.set(0, SHELL.panelBottom - 0.05, tpZ);
	group.add(tpFrame);

	// --- 转轴(两根圆柱 + 支架) ---
	const hingeZ = SHELL.deckBackZ - 0.35;
	const hingeY = SHELL.panelTop - 0.3;
	const hingeParts: THREE.BufferGeometry[] = [];
	for (const x of [-11.5, 11.5]) {
		const barrel = new THREE.CylinderGeometry(0.55, 0.55, 9.2, 20);
		barrel.rotateZ(Math.PI / 2);
		barrel.translate(x, hingeY, hingeZ);
		hingeParts.push(barrel);
		const bracket = new RoundedBoxGeometry(3.4, 0.5, 1.6, 2, 0.08);
		bracket.translate(x, yMid + 0.35, hingeZ + 0.55);
		hingeParts.push(bracket);
	}
	const hinges = new THREE.Mesh(mergeAll(hingeParts), mats.hinge);
	hinges.name = 'hinge';
	group.add(hinges);
	// 转轴盖板(内侧)
	const hingeCover = new THREE.Mesh(new THREE.BoxGeometry(width - 4.5, 0.28, 1.4), mats.deckInner);
	hingeCover.position.set(0, SHELL.panelBottom - 0.14, SHELL.deckBackZ + 0.7);
	group.add(hingeCover);

	// --- 面板内侧支撑柱 ---
	const bossGeo = new THREE.CylinderGeometry(0.4, 0.4, 1.2, 10);
	const bosses = new THREE.InstancedMesh(bossGeo, mats.deckInner, 8);
	const bossPositions: Array<[number, number]> = [
		[-26, -15],
		[-26, 15],
		[26, -15],
		[26, 15],
		[-12, -3],
		[14, -6],
		[10, 12],
		[-14, 13],
	];
	bossPositions.forEach(([x, z], i) => {
		dummy.position.set(x, SHELL.panelBottom - 0.6, z);
		dummy.rotation.set(0, 0, 0);
		dummy.scale.set(1, 1, 1);
		dummy.updateMatrix();
		bosses.setMatrixAt(i, dummy.matrix);
	});
	bosses.instanceMatrix.needsUpdate = true;
	group.add(bosses);

	// --- 排线(屏幕 / 天线) ---
	const cableSpecs: Array<{ points: Array<[number, number, number]>; radius: number }> = [
		{
			radius: 0.3,
			points: [
				[11.0, 0.5, -14.5],
				[9.6, 3.2, -16.2],
				[7.8, 6.6, -17.6],
				[6.8, 9.6, -18.5],
				[6.4, 10.8, -18.9],
			],
		},
		{
			radius: 0.13,
			points: [
				[23.5, 0.35, -7.5],
				[25.4, 4.0, -14.0],
				[26.2, 9.7, -18.2],
			],
		},
		{
			radius: 0.13,
			points: [
				[22.5, 0.35, -9.5],
				[24.1, 4.5, -14.4],
				[25.1, 9.7, -18.4],
			],
		},
	];
	const cableGeos: THREE.BufferGeometry[] = [];
	for (const spec of cableSpecs) {
		const curve = new THREE.CatmullRomCurve3(
			spec.points.map(([x, y, z]) => new THREE.Vector3(x, y, z)),
			false,
			'centripetal',
		);
		cableGeos.push(new THREE.TubeGeometry(curve, 40, spec.radius, 8, false));
	}
	const cables = new THREE.Mesh(mergeAll(cableGeos), mats.rubber);
	cables.name = 'cable';
	group.add(cables);
	// 走线孔胶圈(实例化)
	const grommets = new THREE.InstancedMesh(new THREE.CylinderGeometry(0.55, 0.62, 0.28, 12), mats.rubber, 3);
	[
		[11.0, -14.5],
		[23.5, -7.5],
		[22.5, -9.5],
	].forEach(([x, z], i) => {
		dummy.position.set(x, 0.14, z);
		dummy.rotation.set(0, 0, 0);
		dummy.scale.set(1, 1, 1);
		dummy.updateMatrix();
		grommets.setMatrixAt(i, dummy.matrix);
	});
	grommets.instanceMatrix.needsUpdate = true;
	group.add(grommets);

	return {
		group,
		setVisible(visible: boolean): void {
			group.visible = visible;
		},
	};
}
