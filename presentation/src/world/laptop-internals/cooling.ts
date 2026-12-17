import * as THREE from 'three';
import { RoundedBoxGeometry } from 'three/examples/jsm/geometries/RoundedBoxGeometry.js';
import type { FanSpec, LaptopLayout } from './layout';
import type { LaptopMaterials } from './materials';

/** 单个风扇的运行时状态 */
export interface FanRuntime {
	spec: FanSpec;
	rpm: number;
	angle: number;
	rotor: THREE.Group;
	ghosts: Array<{ mesh: THREE.InstancedMesh; offset: number }>;
	smear: THREE.Mesh;
}

export interface CoolingParts {
	group: THREE.Group;
	fans: FanRuntime[];
}

/** 后掠叶片: 径向 x 上下两条边的曲面片(双面渲染) */
function buildBladeGeometry(
	r0: number,
	r1: number,
	y0: number,
	h: number,
	sweep: number,
	twist: number,
	seg = 10,
): THREE.BufferGeometry {
	const positions: number[] = [];
	const wrap = (u: number): number => -sweep * Math.pow(u, 1.25);
	const point = (u: number, top: boolean): [number, number, number] => {
		const r = r0 + (r1 - r0) * u;
		const theta = wrap(u) - (top ? twist * u : 0);
		const rr = top ? r * 0.995 : r;
		return [Math.cos(theta) * rr, top ? y0 + h : y0, Math.sin(theta) * rr];
	};
	for (let i = 0; i < seg; i++) {
		const u0 = i / seg;
		const u1 = (i + 1) / seg;
		const b0 = point(u0, false);
		const t0 = point(u0, true);
		const b1 = point(u1, false);
		const t1 = point(u1, true);
		positions.push(...b0, ...t0, ...b1);
		positions.push(...t0, ...t1, ...b1);
	}
	const geo = new THREE.BufferGeometry();
	geo.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
	geo.computeVertexNormals();
	return geo;
}

function buildFan(spec: FanSpec, mats: LaptopMaterials): FanRuntime {
	const group = new THREE.Group();
	group.name = 'fan';
	group.position.set(spec.x, 0, spec.z);

	// 外壳: 旋转剖面(内壁/底板/外壁/上盖环/内缘唇)
	const hole = spec.shroudHoleR;
	const profile = [
		new THREE.Vector2(spec.hubR, 0.03),
		new THREE.Vector2(spec.hubR, spec.baseH),
		new THREE.Vector2(spec.r, spec.baseH),
		new THREE.Vector2(spec.r, spec.shroudTop),
		new THREE.Vector2(hole, spec.shroudTop),
		new THREE.Vector2(hole, spec.shroudTop - 0.14),
	];
	const housing = new THREE.Mesh(new THREE.LatheGeometry(profile, 56), mats.fanHousing);
	housing.name = 'fan-housing';
	group.add(housing);

	// 轮毂(锥筒 + 顶盖)
	const hub = new THREE.Mesh(
		new THREE.CylinderGeometry(spec.hubR * 0.72, spec.hubR * 0.98, 2.08, 24),
		mats.fanHousing,
	);
	hub.position.y = spec.baseH + 1.04;
	group.add(hub);
	const hubCap = new THREE.Mesh(
		new THREE.CylinderGeometry(spec.hubR * 0.52, spec.hubR * 0.72, 0.16, 24),
		mats.fanHousing,
	);
	hubCap.position.y = spec.baseH + 2.16;
	group.add(hubCap);

	// 叶片(实例化)
	const bladeGeo = buildBladeGeometry(spec.bladeR0, spec.bladeR1, spec.baseH + 0.02, spec.bladeH, 0.42, 0.3, 8);
	const rotor = new THREE.Group();
	rotor.position.y = 0;
	const bladeMatrices: THREE.Matrix4[] = [];
	const dummy = new THREE.Object3D();
	for (let i = 0; i < spec.blades; i++) {
		dummy.position.set(0, 0, 0);
		dummy.rotation.set(0, (i / spec.blades) * Math.PI * 2, 0);
		dummy.scale.set(1, 1, 1);
		dummy.updateMatrix();
		bladeMatrices.push(dummy.matrix.clone());
	}
	const blades = new THREE.InstancedMesh(bladeGeo, mats.fanBlade, spec.blades);
	bladeMatrices.forEach((m, i) => blades.setMatrixAt(i, m));
	blades.instanceMatrix.needsUpdate = true;
	blades.name = 'fan-blades';
	rotor.add(blades);
	group.add(rotor);

	// 运动残影(3 层叠加, 透明度随负载)
	const ghosts: Array<{ mesh: THREE.InstancedMesh; offset: number }> = [];
	for (let k = 0; k < 3; k++) {
		const ghost = new THREE.InstancedMesh(bladeGeo, mats.fanBladeGhost, spec.blades);
		ghost.name = 'fan-ghost';
		bladeMatrices.forEach((m, i) => ghost.setMatrixAt(i, m));
		ghost.instanceMatrix.needsUpdate = true;
		const pivot = new THREE.Group();
		pivot.rotation.y = -(k + 1) * 0.18;
		pivot.add(ghost);
		group.add(pivot);
		ghosts.push({ mesh: ghost, offset: -(k + 1) * 0.18 });
	}

	// 中心模糊盘(透过上盖开孔可见)
	const smear = new THREE.Mesh(new THREE.PlaneGeometry(7.6, 7.6), mats.fanSmear);
	smear.rotation.x = -Math.PI / 2;
	smear.position.y = spec.shroudTop + 0.08;
	smear.renderOrder = 4;
	group.add(smear);

	return {
		spec,
		rpm: 720,
		angle: 0.37 + spec.x * 0.11,
		rotor,
		ghosts,
		smear,
	};
}

/** 散热: 热管 + 鳞片组 + 两个涡轮风扇 */
export function buildCooling(layout: LaptopLayout, mats: LaptopMaterials): CoolingParts {
	const group = new THREE.Group();
	group.name = 'cooling';

	// --- 热管 ---
	for (const pipe of layout.heatpipes) {
		const curve = new THREE.CatmullRomCurve3(pipe.points, false, 'centripetal');
		const geo = new THREE.TubeGeometry(curve, 72, pipe.radius, 10, false);
		const mesh = new THREE.Mesh(geo, mats.heatpipe);
		mesh.name = 'heatpipe';
		group.add(mesh);
	}
	// 冷板(GPU 前后缘 + CPU)
	const plates: Array<[number, number, number, number, number]> = [
		[-5.4, 6.15, 2.4, 0.26, 1.3],
		[-4.0, -2.5, 2.4, 0.26, 1.3],
		[9.6, -6.3, 1.8, 0.22, 1.2],
	];
	for (const [x, z, w, h, d] of plates) {
		const plate = new THREE.Mesh(new RoundedBoxGeometry(w, h, d, 2, 0.06), mats.heatpipe);
		plate.position.set(x, 1.02, z);
		group.add(plate);
	}

	// --- 鳞片组 ---
	const totalFins = layout.stacks.reduce((acc, s) => acc + s.fins, 0);
	const fins = new THREE.InstancedMesh(new THREE.BoxGeometry(1, 1, 1), mats.fin, totalFins);
	const dummy = new THREE.Object3D();
	let finIndex = 0;
	for (const stack of layout.stacks) {
		const step = (stack.sx - 0.24) / Math.max(1, stack.fins - 1);
		for (let i = 0; i < stack.fins; i++) {
			const x = stack.x - (stack.sx - 0.24) / 2 + i * step;
			dummy.position.set(x, 0.4 + stack.sy / 2, stack.z);
			dummy.rotation.set(0, 0, 0);
			dummy.scale.set(0.075, stack.sy, stack.sz);
			dummy.updateMatrix();
			fins.setMatrixAt(finIndex++, dummy.matrix);
		}
		// 底部基板
		const base = new THREE.Mesh(new RoundedBoxGeometry(stack.sx + 0.15, 0.2, stack.sz + 0.15, 2, 0.06), mats.fin);
		base.position.set(stack.x, 0.3, stack.z);
		group.add(base);
		for (const dir of [-1, 1]) {
			const rail = new THREE.Mesh(new THREE.BoxGeometry(stack.sx, 0.12, 0.16), mats.fanHousing);
			rail.position.set(stack.x, 0.4 + stack.sy + 0.05, stack.z + dir * (stack.sz / 2 + 0.02));
			group.add(rail);
		}
	}
	fins.instanceMatrix.needsUpdate = true;
	fins.name = 'fins';
	group.add(fins);

	// --- 风扇 ---
	const fans = layout.fans.map((spec) => buildFan(spec, mats));
	for (const fan of fans) group.add(fan.rotor.parent as THREE.Object3D);

	return { group, fans };
}

/** 每帧推进风扇(转速由 GPU 负载决定, 外部传入 rpm 目标) */
export function updateFans(fans: FanRuntime[], dt: number, rpmTarget: number, load: number): void {
	for (const fan of fans) {
		fan.rpm += (rpmTarget - fan.rpm) * Math.min(1, dt * 2.2);
		fan.angle += (fan.rpm / 60) * Math.PI * 2 * dt * fan.spec.spin;
		fan.rotor.rotation.y = fan.angle;
		for (const ghost of fan.ghosts) {
			(ghost.mesh.parent as THREE.Group).rotation.y = fan.angle + ghost.offset * fan.spec.spin;
		}
		fan.smear.rotation.z = fan.angle * 0.4;
		(fan.smear.material as THREE.MeshBasicMaterial).opacity = 0.035 + load * 0.2;
	}
	const ghostOpacity = 0.03 + load * 0.22;
	for (const fan of fans) {
		for (const ghost of fan.ghosts) {
			(ghost.mesh.material as THREE.MeshBasicMaterial).opacity = ghostOpacity;
		}
	}
}
