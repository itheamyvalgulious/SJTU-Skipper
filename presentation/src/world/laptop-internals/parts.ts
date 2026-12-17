import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/examples/jsm/geometries/RoundedBoxGeometry.js';
import type { LaptopLayout } from './layout';
import type { LaptopMaterials } from './materials';
import { mulberry32 } from './layout';

/**
 * 元件层: 电容森林 / 电感 / DrMOS / SMD 矩阵 / 电池仓 / M.2 / 内存槽 / 连接器。
 */
export function buildParts(layout: LaptopLayout, mats: LaptopMaterials): THREE.Group {
	const group = new THREE.Group();
	group.name = 'parts';
	const dummy = new THREE.Object3D();
	const rng = mulberry32(0x51ade);

	// --- 电容(圆柱, 实例化; 大地标电容同样走实例) ---
	const capGeo = new THREE.CylinderGeometry(1, 1, 1, 16, 1);
	const capBodies = new THREE.InstancedMesh(capGeo, mats.capBody, layout.caps.length);
	const capTops = new THREE.InstancedMesh(capGeo, mats.capTop, layout.caps.length);
	const tint = new THREE.Color();
	layout.caps.forEach((c, i) => {
		dummy.position.set(c.x, c.h / 2, c.z);
		dummy.rotation.set(0, 0, 0);
		dummy.scale.set(c.r, c.h, c.r);
		dummy.updateMatrix();
		capBodies.setMatrixAt(i, dummy.matrix);
		tint.setScalar(0.82 + rng() * 0.26);
		capBodies.setColorAt(i, tint);

		dummy.position.set(c.x, c.h - 0.025, c.z);
		dummy.scale.set(c.r * 0.93, 0.06, c.r * 0.93);
		dummy.updateMatrix();
		capTops.setMatrixAt(i, dummy.matrix);
	});
	capBodies.instanceMatrix.needsUpdate = true;
	if (capBodies.instanceColor) capBodies.instanceColor.needsUpdate = true;
	capTops.instanceMatrix.needsUpdate = true;
	capBodies.name = 'capacitors';
	group.add(capBodies, capTops);

	// --- 电感(黑色模压方块 + 两端银端子) ---
	const indBody = new THREE.InstancedMesh(
		new RoundedBoxGeometry(1, 1, 1, 2, 0.14),
		mats.inductorBody,
		layout.inductors.length,
	);
	const indTerm = new THREE.InstancedMesh(new THREE.BoxGeometry(1, 1, 1), mats.inductorTerminal, layout.inductors.length * 2);
	layout.inductors.forEach((ind, i) => {
		dummy.position.set(ind.x, ind.h / 2, ind.z);
		dummy.rotation.set(0, 0, 0);
		dummy.scale.set(ind.s, ind.h, ind.s);
		dummy.updateMatrix();
		indBody.setMatrixAt(i, dummy.matrix);
		for (let k = 0; k < 2; k++) {
			const dir = k === 0 ? -1 : 1;
			dummy.position.set(ind.x + dir * (ind.s / 2 + 0.07), 0.045, ind.z);
			dummy.scale.set(0.4, 0.09, ind.s * 0.68);
			dummy.updateMatrix();
			indTerm.setMatrixAt(i * 2 + k, dummy.matrix);
		}
	});
	indBody.instanceMatrix.needsUpdate = true;
	indTerm.instanceMatrix.needsUpdate = true;
	group.add(indBody, indTerm);

	// --- DrMOS(扁平银色) ---
	const mosfets = new THREE.InstancedMesh(
		new RoundedBoxGeometry(1, 1, 1, 1, 0.06),
		mats.mosfet,
		layout.mosfets.length,
	);
	layout.mosfets.forEach((m, i) => {
		dummy.position.set(m.x, m.h / 2, m.z);
		dummy.rotation.set(0, 0, 0);
		dummy.scale.set(m.sx, m.h, m.sz);
		dummy.updateMatrix();
		mosfets.setMatrixAt(i, dummy.matrix);
	});
	mosfets.instanceMatrix.needsUpdate = true;
	group.add(mosfets);

	// --- SMD 小元件矩阵 + 焊盘 ---
	const smdBody = new THREE.InstancedMesh(
		new RoundedBoxGeometry(1, 1, 1, 1, 0.05),
		mats.smdBody,
		layout.smds.length,
	);
	const smdPad = new THREE.InstancedMesh(new THREE.BoxGeometry(1, 1, 1), mats.smdPad, layout.smds.length * 2);
	layout.smds.forEach((s, i) => {
		const cos = Math.cos(s.yaw);
		const sin = Math.sin(s.yaw);
		dummy.position.set(s.x, s.h / 2, s.z);
		dummy.rotation.set(0, s.yaw, 0);
		dummy.scale.set(s.sx, s.h, s.sz);
		dummy.updateMatrix();
		smdBody.setMatrixAt(i, dummy.matrix);
		tint.setScalar(s.bright ? 1.35 : 0.8 + rng() * 0.3);
		smdBody.setColorAt(i, tint);
		for (let k = 0; k < 2; k++) {
			const dir = k === 0 ? -1 : 1;
			const ox = dir * (s.sx * 0.5 + 0.05);
			dummy.position.set(s.x + cos * ox, 0.024, s.z + sin * ox);
			dummy.rotation.set(0, s.yaw, 0);
			dummy.scale.set(s.sx * 0.5, 0.048, s.sz * 0.94);
			dummy.updateMatrix();
			smdPad.setMatrixAt(i * 2 + k, dummy.matrix);
		}
	});
	smdBody.instanceMatrix.needsUpdate = true;
	if (smdBody.instanceColor) smdBody.instanceColor.needsUpdate = true;
	smdPad.instanceMatrix.needsUpdate = true;
	smdBody.name = 'smd-matrix';
	group.add(smdBody, smdPad);

	// --- 电池仓 ---
	const bat = new THREE.Group();
	bat.name = 'battery';
	bat.position.set(layout.battery.x, 0, layout.battery.z);
	const plate = new THREE.Mesh(
		new RoundedBoxGeometry(layout.battery.w, 0.22, layout.battery.d, 2, 0.3),
		mats.batteryPlate,
	);
	plate.position.y = 0.11;
	bat.add(plate);
	// 凹槽轮廓
	const grooveW = layout.battery.w - 0.7;
	const grooveD = layout.battery.d - 0.7;
	const grooveBar = (w: number, d: number, x: number, z: number): void => {
		const bar = new THREE.Mesh(new THREE.BoxGeometry(w, 0.1, d), mats.batteryGroove);
		bar.position.set(x, 0.24, z);
		bat.add(bar);
	};
	grooveBar(grooveW, 0.16, 0, -grooveD / 2);
	grooveBar(grooveW, 0.16, 0, grooveD / 2);
	grooveBar(0.16, grooveD, -grooveW / 2, 0);
	grooveBar(0.16, grooveD, grooveW / 2, 0);
	// 电芯
	const cellGeo = new RoundedBoxGeometry(2.9, 1.25, 9.6, 3, 0.16);
	const cellXs = [-4.8, -1.6, 1.6, 4.8];
	for (const cx of cellXs) {
		const cell = new THREE.Mesh(cellGeo, mats.batteryCell);
		cell.position.set(cx, 0.22 + 0.625, 0);
		bat.add(cell);
		const label = new THREE.Mesh(new THREE.PlaneGeometry(2.55, 8.4), mats.batteryLabel);
		label.rotation.x = -Math.PI / 2;
		label.position.set(cx, 0.22 + 1.252, 0);
		bat.add(label);
		// 端部银色极耳
		const tab = new THREE.Mesh(new THREE.BoxGeometry(1.6, 0.16, 0.5), mats.batteryTab);
		tab.position.set(cx, 0.32, 4.55);
		bat.add(tab);
	}
	group.add(bat);

	// --- M.2 SSD ---
	const ssd = new THREE.Group();
	ssd.name = 'ssd';
	ssd.position.set(layout.ssd.x, 0, layout.ssd.z);
	const stick = new THREE.Mesh(new RoundedBoxGeometry(layout.ssd.w, 0.13, layout.ssd.d, 2, 0.04), mats.ssdPcb);
	stick.position.y = 0.2;
	ssd.add(stick);
	const chipGeo = new RoundedBoxGeometry(2.0, 0.16, 1.5, 1, 0.04);
	for (const cx of [-3.4, -0.9, 1.6, 3.6]) {
		const chip = new THREE.Mesh(chipGeo, mats.ssdChip);
		chip.position.set(cx, 0.34, 0);
		ssd.add(chip);
	}
	// 金手指(银色触点)
	const pinGeo = new THREE.BoxGeometry(0.07, 0.03, 0.36);
	const pins = new THREE.InstancedMesh(pinGeo, mats.connectorPin, 24);
	for (let i = 0; i < 24; i++) {
		dummy.position.set(layout.ssd.w / 2 - 0.4, 0.275, -0.9 + i * 0.078);
		dummy.rotation.set(0, 0, 0);
		dummy.scale.set(1, 1, 1);
		dummy.updateMatrix();
		pins.setMatrixAt(i, dummy.matrix);
	}
	pins.instanceMatrix.needsUpdate = true;
	ssd.add(pins);
	const screwHole = new THREE.Mesh(new THREE.CylinderGeometry(0.28, 0.28, 0.05, 12), mats.screw);
	screwHole.position.set(-layout.ssd.w / 2 + 0.35, 0.29, 0);
	ssd.add(screwHole);
	const socket = new THREE.Mesh(new THREE.BoxGeometry(0.9, 0.62, 2.3), mats.connectorBody);
	socket.position.set(layout.ssd.w / 2 + 0.5, 0.31, 0);
	ssd.add(socket);
	group.add(ssd);

	// --- 内存插槽 ---
	const dimms = new THREE.Group();
	dimms.name = 'dimms';
	for (const slot of layout.dimmSlots) {
		const body = new THREE.Mesh(new RoundedBoxGeometry(slot.w, 0.5, 1.0, 2, 0.1), mats.connectorBody);
		body.position.set(slot.x, 0.25, slot.z);
		dimms.add(body);
		const slotCut = new THREE.Mesh(new THREE.BoxGeometry(slot.w - 0.5, 0.1, 0.34), mats.batteryPlate);
		slotCut.position.set(slot.x, 0.5, slot.z);
		dimms.add(slotCut);
		for (const dir of [-1, 1]) {
			const latch = new THREE.Mesh(new RoundedBoxGeometry(0.6, 1.0, 1.2, 2, 0.08), mats.connectorBody);
			latch.position.set(slot.x + dir * (slot.w / 2 + 0.02), 0.5, slot.z);
			dimms.add(latch);
		}
		const pinCount = Math.floor((slot.w - 0.8) / 0.26);
		const slotPins = new THREE.InstancedMesh(new THREE.BoxGeometry(0.12, 0.06, 0.5), mats.connectorPin, pinCount);
		for (let i = 0; i < pinCount; i++) {
			dummy.position.set(slot.x - (slot.w - 1.2) / 2 + i * 0.26, 0.5, slot.z);
			dummy.rotation.set(0, 0, 0);
			dummy.scale.set(1, 1, 1);
			dummy.updateMatrix();
			slotPins.setMatrixAt(i, dummy.matrix);
		}
		slotPins.instanceMatrix.needsUpdate = true;
		dimms.add(slotPins);
	}
	group.add(dimms);

	// --- 排线/电池连接器 ---
	for (const c of layout.connectors) {
		const body = new THREE.Mesh(new RoundedBoxGeometry(c.w, c.h, c.d, 2, 0.06), mats.connectorBody);
		body.position.set(c.x, c.h / 2, c.z);
		group.add(body);
		const lever = new THREE.Mesh(new THREE.BoxGeometry(c.w * 0.8, 0.08, 0.12), mats.connectorPin);
		lever.position.set(c.x, c.h + 0.03, c.z + c.d * 0.3);
		group.add(lever);
	}

	// --- 螺丝(板角 + 风扇固定) ---
	const screwPositions: Array<[number, number]> = [...layout.screwPoints];
	for (const fan of layout.fans) {
		for (let k = 0; k < 4; k++) {
			const a = (Math.PI / 4) * (k * 2 + 1);
			screwPositions.push([fan.x + Math.cos(a) * (fan.r - 0.42), fan.z + Math.sin(a) * (fan.r - 0.42)]);
		}
	}
	const screws = new THREE.InstancedMesh(new THREE.CylinderGeometry(0.32, 0.34, 0.1, 10), mats.screw, screwPositions.length);
	screwPositions.forEach(([x, z], i) => {
		dummy.position.set(x, 0.05, z);
		dummy.rotation.set(0, 0, 0);
		dummy.scale.set(1, 1, 1);
		dummy.updateMatrix();
		screws.setMatrixAt(i, dummy.matrix);
	});
	screws.instanceMatrix.needsUpdate = true;
	group.add(screws);

	return group;
}
