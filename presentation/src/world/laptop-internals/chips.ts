import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/examples/jsm/geometries/RoundedBoxGeometry.js';
import type { LaptopLayout } from './layout';
import type { LaptopMaterials } from './materials';

/**
 * 芯片组: GPU(视觉中心, 顶面蓝色发光标记) / CPU(铝制 IHS) / 显存颗粒。
 */
export function buildChips(layout: LaptopLayout, mats: LaptopMaterials): THREE.Group {
	const group = new THREE.Group();
	group.name = 'chips';

	// --- GPU ---
	const gpu = new THREE.Group();
	gpu.name = 'gpu';
	gpu.position.set(layout.gpu.x, 0, layout.gpu.z);
	const size = layout.gpu.size;
	const substrate = new THREE.Mesh(
		new RoundedBoxGeometry(size, 0.5, size, 2, 0.05),
		mats.gpuSubstrate,
	);
	substrate.position.y = 0.25;
	gpu.add(substrate);

	// 基板四边的蓝色发光带(掠射角可见的"通电"感)
	const rimH = 0.4;
	for (const [nx, nz] of [
		[0, 1],
		[0, -1],
		[1, 0],
		[-1, 0],
	]) {
		const rim = new THREE.Mesh(new THREE.PlaneGeometry(size + 0.02, rimH), mats.gpuRim);
		rim.position.set(nx * (size / 2 + 0.01), 0.27, nz * (size / 2 + 0.01));
		rim.rotation.y = nx !== 0 ? (Math.PI / 2) * -nx : 0;
		rim.renderOrder = 3;
		gpu.add(rim);
	}

	const subDecal = new THREE.Mesh(new THREE.PlaneGeometry(size * 0.985, size * 0.985), mats.gpuSubDecal);
	subDecal.rotation.x = -Math.PI / 2;
	subDecal.position.y = 0.506;
	gpu.add(subDecal);

	const die = new THREE.Mesh(new THREE.BoxGeometry(size * 0.56, 0.56, size * 0.56), mats.gpuDie);
	die.position.y = 0.5 + 0.28;
	gpu.add(die);

	const spreader = new THREE.Mesh(
		new RoundedBoxGeometry(size * 0.52, 0.32, size * 0.52, 2, 0.04),
		mats.gpuSpreader,
	);
	spreader.position.y = 1.06 + 0.16;
	gpu.add(spreader);

	// 激光刻字(浅色小字, 常显) —— 位于蓝色标记下层
	const etch = new THREE.Mesh(new THREE.PlaneGeometry(size * 0.5, size * 0.5), mats.gpuEtch);
	etch.rotation.x = -Math.PI / 2;
	etch.position.y = 1.383;
	etch.renderOrder = 3;
	gpu.add(etch);

	const decal = new THREE.Mesh(new THREE.PlaneGeometry(size * 0.48, size * 0.48), mats.gpuDecal);
	decal.rotation.x = -Math.PI / 2;
	decal.rotation.z = Math.PI / 4;
	decal.position.y = 1.388;
	decal.renderOrder = 4;
	gpu.add(decal);

	// 封装基板上的去耦小件一圈
	const ringCount = 22;
	const pkgGeo = new THREE.BoxGeometry(0.24, 0.13, 0.17);
	const pkgSmd = new THREE.InstancedMesh(pkgGeo, mats.pkgSmd, ringCount + 8);
	const dummy = new THREE.Object3D();
	let idx = 0;
	for (let i = 0; i < ringCount; i++) {
		const a = (i / ringCount) * Math.PI * 2;
		const r = size * 0.43;
		dummy.position.set(Math.cos(a) * r, 0.57, Math.sin(a) * r);
		dummy.rotation.set(0, -a, 0);
		dummy.scale.set(1, 1, 1);
		dummy.updateMatrix();
		pkgSmd.setMatrixAt(idx++, dummy.matrix);
	}
	// 四角更大的片式电容
	for (const [sx, sz] of [
		[1, 1],
		[-1, 1],
		[1, -1],
		[-1, -1],
	]) {
		dummy.position.set(sx * size * 0.4, 0.6, sz * size * 0.4);
		dummy.rotation.set(0, 0, 0);
		dummy.scale.set(2.4, 1.6, 1.4);
		dummy.updateMatrix();
		pkgSmd.setMatrixAt(idx++, dummy.matrix);
	}
	pkgSmd.count = idx;
	pkgSmd.instanceMatrix.needsUpdate = true;
	gpu.add(pkgSmd);
	group.add(gpu);

	// --- CPU ---
	const cpu = new THREE.Group();
	cpu.name = 'cpu';
	cpu.position.set(layout.cpu.x, 0, layout.cpu.z);
	const cpuSize = layout.cpu.size;
	cpu.add(
		new THREE.Mesh(new RoundedBoxGeometry(cpuSize, 0.4, cpuSize, 2, 0.05), mats.gpuSubstrate).translateY(0.2),
	);
	const ihs = new THREE.Mesh(new RoundedBoxGeometry(cpuSize * 0.82, 0.57, cpuSize * 0.82, 2, 0.06), mats.cpuLid);
	ihs.position.y = 0.4 + 0.285;
	cpu.add(ihs);
	const cpuEtchMesh = new THREE.Mesh(new THREE.PlaneGeometry(cpuSize * 0.78, cpuSize * 0.78), mats.cpuEtch);
	cpuEtchMesh.rotation.x = -Math.PI / 2;
	cpuEtchMesh.position.y = 0.976;
	cpu.add(cpuEtchMesh);
	const cpuSmd = new THREE.InstancedMesh(new THREE.BoxGeometry(0.5, 0.24, 0.34), mats.pkgSmd, 4);
	for (let i = 0; i < 4; i++) {
		const sx = i % 2 === 0 ? -1 : 1;
		const sz = i < 2 ? -1 : 1;
		dummy.position.set(sx * cpuSize * 0.42, 0.52, sz * cpuSize * 0.42);
		dummy.rotation.set(0, 0, 0);
		dummy.scale.set(1, 1, 1);
		dummy.updateMatrix();
		cpuSmd.setMatrixAt(i, dummy.matrix);
	}
	cpuSmd.instanceMatrix.needsUpdate = true;
	cpu.add(cpuSmd);
	group.add(cpu);

	// --- 显存颗粒(实例化) ---
	const bodyGeo = new RoundedBoxGeometry(1, 1, 1, 2, 0.08);
	const bodies = new THREE.InstancedMesh(bodyGeo, mats.vramBody, layout.vram.length);
	const faces = new THREE.InstancedMesh(
		new RoundedBoxGeometry(1, 1, 1, 1, 0.05),
		mats.vramFace,
		layout.vram.length,
	);
	layout.vram.forEach((v, i) => {
		dummy.position.set(v.x, 0.35, v.z);
		dummy.rotation.set(0, 0, 0);
		dummy.scale.set(v.size, 0.7, v.size);
		dummy.updateMatrix();
		bodies.setMatrixAt(i, dummy.matrix);

		dummy.position.set(v.x, 0.78, v.z);
		dummy.scale.set(v.size * 0.84, 0.16, v.size * 0.84);
		dummy.updateMatrix();
		faces.setMatrixAt(i, dummy.matrix);
	});
	bodies.instanceMatrix.needsUpdate = true;
	faces.instanceMatrix.needsUpdate = true;
	group.add(bodies);
	group.add(faces);

	return group;
}
