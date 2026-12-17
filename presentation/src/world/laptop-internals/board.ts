import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/examples/jsm/geometries/RoundedBoxGeometry.js';
import { mergeGeometries } from 'three/examples/jsm/utils/BufferGeometryUtils.js';
import { BOARD } from './layout';
import type { LaptopLayout } from './layout';
import type { LaptopMaterials } from './materials';
import { buildRibbonGeometry } from './utils';

/**
 * 主板: 板体 + 走线贴图顶面 + 发光信号带(自定义 shader)。
 * 另含机内底板与铜柱, 让镜头俯冲时下方不是虚空。
 */
export function buildBoard(layout: LaptopLayout, mats: LaptopMaterials): THREE.Group {
	const group = new THREE.Group();
	group.name = 'board';

	// 板体(顶面 y=0, 向下 1.4); 顶面被走线贴图平面覆盖, 直接剔除顶面三角形省一次全屏填充
	const bodyGeo = new RoundedBoxGeometry(BOARD.w, BOARD.thickness, BOARD.d, 3, 0.16);
	// BoxGeometry 的分组顺序: +x/-x/+y/-y/+z/-z → materialIndex=2 即顶面
	try {
		const srcIndex = bodyGeo.getIndex();
		if (srcIndex) {
			const kept: number[] = [];
			for (const g of bodyGeo.groups) {
				if (g.materialIndex === 2) continue;
				for (let i = g.start; i < g.start + g.count; i++) kept.push(srcIndex.getX(i));
			}
			if (kept.length > 0) {
				bodyGeo.setIndex(kept);
				bodyGeo.clearGroups();
			}
		}
	} catch {
		// 分组结构变化时保持完整盒体, 仅多一次填充
	}
	const body = new THREE.Mesh(bodyGeo, mats.pcbBody);
	body.position.y = -BOARD.thickness / 2;
	body.name = 'pcb-body';
	group.add(body);

	// 顶面走线/丝印贴图
	const top = new THREE.Mesh(new THREE.PlaneGeometry(BOARD.w, BOARD.d), mats.pcbTop);
	top.rotation.x = -Math.PI / 2;
	top.position.y = 0.012;
	top.name = 'pcb-top';
	group.add(top);

	// 发光信号走线
	const ribbons = layout.routes.map((r) => ({
		points: r.points,
		y: 0.035,
		width: r.width,
		seed: r.seed,
	}));
	const traceGeo = buildRibbonGeometry(ribbons);
	const traces = new THREE.Mesh(traceGeo, mats.trace);
	traces.frustumCulled = false;
	traces.renderOrder = 2;
	traces.name = 'signal-traces';
	group.add(traces);

	// 过孔(小圆柱)
	const viaGeo = new THREE.CylinderGeometry(0.085, 0.085, 0.05, 6);
	const vias = new THREE.InstancedMesh(viaGeo, mats.via, layout.vias.length);
	const dummy = new THREE.Object3D();
	layout.vias.forEach(([x, z], i) => {
		dummy.position.set(x, 0.026, z);
		dummy.rotation.set(0, 0, 0);
		const s = 0.8 + ((i * 37) % 11) / 22;
		dummy.scale.set(s, 1, s);
		dummy.updateMatrix();
		vias.setMatrixAt(i, dummy.matrix);
	});
	vias.instanceMatrix.needsUpdate = true;
	vias.name = 'vias';
	group.add(vias);

	// 机内底板(深色, 提供向下视野)
	const floor = new THREE.Mesh(new THREE.PlaneGeometry(78, 54), mats.chassisFloor);
	floor.rotation.x = -Math.PI / 2;
	floor.position.y = -3.2;
	floor.name = 'chassis-floor';
	group.add(floor);

	// 机内四周内壁(封闭世界: 顶盖内表面 + 内壁 + 底板, 远处用壁面/雾收边, 不再有虚空)
	const wallTop = 9.55;
	const wallBottom = -3.2;
	const wallH = wallTop - wallBottom;
	const wallT = 0.6;
	const wallGeos: THREE.BufferGeometry[] = [];
	const halfW = BOARD.w / 2 + 0.7;
	const wallBackZ = -(BOARD.d / 2 + 1.6);
	const wallFrontZ = BOARD.d / 2 + 0.7;
	for (const dir of [-1, 1]) {
		const side = new THREE.BoxGeometry(wallT, wallH, wallFrontZ - wallBackZ);
		side.translate(dir * halfW, wallBottom + wallH / 2, (wallFrontZ + wallBackZ) / 2);
		wallGeos.push(side);
		const end = new THREE.BoxGeometry(halfW * 2 + wallT * 2, wallH, wallT);
		end.translate(0, wallBottom + wallH / 2, dir > 0 ? wallFrontZ : wallBackZ);
		wallGeos.push(end);
	}
	const walls = new THREE.Mesh(mergeGeometries(wallGeos.map((g) => g.toNonIndexed()), false) as THREE.BufferGeometry, mats.chassisWall);
	walls.name = 'chassis-walls';
	group.add(walls);
	// 内壁横向加强筋(给尺度感)
	const ribCount = 4;
	const ribs = new THREE.InstancedMesh(new THREE.BoxGeometry(0.35, 0.28, 30), mats.standoff, ribCount * 2);
	let ribIndex = 0;
	for (const dir of [-1, 1]) {
		for (let i = 0; i < ribCount; i++) {
			dummy.position.set(dir * (halfW - wallT / 2 - 0.2), -1.6 + i * 3.0, 0);
			dummy.rotation.set(0, 0, 0);
			dummy.scale.set(1, 1, 1);
			dummy.updateMatrix();
			ribs.setMatrixAt(ribIndex++, dummy.matrix);
		}
	}
	ribs.instanceMatrix.needsUpdate = true;
	ribs.name = 'chassis-ribs';
	group.add(ribs);

	// 铜柱
	const standGeo = new THREE.CylinderGeometry(0.5, 0.55, 1.85, 10);
	const stand = new THREE.InstancedMesh(standGeo, mats.standoff, layout.screwPoints.length);
	layout.screwPoints.forEach(([x, z], i) => {
		dummy.position.set(x, -3.2 + 0.925, z);
		dummy.rotation.set(0, 0, 0);
		dummy.scale.set(1, 1, 1);
		dummy.updateMatrix();
		stand.setMatrixAt(i, dummy.matrix);
	});
	stand.instanceMatrix.needsUpdate = true;
	stand.name = 'standoffs';
	group.add(stand);

	return group;
}
