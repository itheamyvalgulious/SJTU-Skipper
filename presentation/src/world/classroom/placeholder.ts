import * as THREE from 'three';
import { PALETTE } from './materials';
import type {
	FigureCreateOptions,
	FigureFactory,
	FigureInstance,
	FigureStateName,
	FigureUpdateParams,
} from './types';

/**
 * 占位人物: 胶囊 + 小球。仅用于 figures 模块未就绪时的调试页与早期集成。
 * 正式演示请注入 world/figures 的工厂。
 */

let capsuleGeo: THREE.CapsuleGeometry | null = null;
let sphereGeo: THREE.SphereGeometry | null = null;
let mat: THREE.MeshStandardMaterial | null = null;

function ensureAssets(): void {
	if (capsuleGeo) return;
	capsuleGeo = new THREE.CapsuleGeometry(0.1, 0.36, 2, 8);
	sphereGeo = new THREE.SphereGeometry(0.105, 10, 8);
	mat = new THREE.MeshStandardMaterial({ color: PALETTE.figure, roughness: 0.88, metalness: 0 });
}

export interface PlaceholderFigure extends FigureInstance {
	setState(state: FigureStateName): void;
	update(dt: number, t: number, params?: FigureUpdateParams): void;
}

/** 建立一个占位人物(胶囊人), 原点在脚下 */
export function createPlaceholderFigure(options: FigureCreateOptions = {}): PlaceholderFigure {
	ensureAssets();
	const group = new THREE.Group();
	group.name = 'placeholderFigure';
	const material = (mat as THREE.MeshStandardMaterial).clone();
	const torso = new THREE.Mesh(capsuleGeo as THREE.CapsuleGeometry, material);
	torso.name = 'torso';
	torso.castShadow = true;
	const head = new THREE.Mesh(sphereGeo as THREE.SphereGeometry, material);
	head.name = 'head';
	head.castShadow = true;
	const legs = new THREE.Group();
	legs.name = 'legs';
	const legGeoL = new THREE.CapsuleGeometry(0.062, 0.34, 2, 6);
	const legL = new THREE.Mesh(legGeoL, material);
	const legR = new THREE.Mesh(legGeoL, material);
	legL.position.set(-0.085, 0.24, 0);
	legR.position.set(0.085, 0.24, 0);
	legL.castShadow = true;
	legR.castShadow = true;
	legs.add(legL, legR);
	group.add(torso, head, legs);

	let state: FigureStateName = options.state ?? 'sit';
	let seed = options.seed ?? Math.random() * 1000;
	let bob = 0;

	function applyPose(): void {
		const seated = state === 'sit' || state === 'sitType' || state === 'sitListen';
		const typing = state === 'sitType';
		if (seated) {
			legs.visible = true;
			legL.rotation.x = -Math.PI / 2;
			legR.rotation.x = -Math.PI / 2;
			legL.position.set(-0.085, 0.47, 0.17);
			legR.position.set(0.085, 0.47, 0.17);
			torso.position.set(0, 0.78, 0.02);
			torso.scale.set(1, 0.72, 1);
			torso.rotation.x = typing ? 0.1 : 0.02;
			head.position.set(0, 1.02, typing ? 0.09 : 0.04);
			head.rotation.x = typing ? 0.18 : 0;
		} else {
			legs.visible = true;
			legL.rotation.x = 0;
			legR.rotation.x = 0;
			legL.position.set(-0.085, 0.24, 0);
			legR.position.set(0.085, 0.24, 0);
			torso.position.set(0, 0.86, 0);
			torso.scale.set(1, 1, 1);
			torso.rotation.x = 0;
			head.position.set(0, 1.22, 0);
			head.rotation.x = 0;
		}
	}

	applyPose();

	const obj = new THREE.Group();
	obj.add(group);
	obj.name = 'placeholderFigureRoot';

	return {
		object3D: obj,
		setState(next: FigureStateName) {
			state = next;
			applyPose();
		},
		update(dt: number, t: number, params: FigureUpdateParams = {}) {
			bob += dt * (state === 'walk' ? 7 : 1.6);
			const audio = params.audioLevel ?? 0;
			const moving = state === 'walk';
			const amp = moving ? 0.035 : 0.012 + audio * 0.03;
			group.position.y = Math.sin(bob + seed) * amp;
			group.rotation.z = moving ? Math.sin(bob * 0.5 + seed) * 0.03 : 0;
			head.rotation.y = Math.sin(t * 0.7 + seed) * 0.08;
			torso.rotation.x = (state === 'sitType' ? 0.1 : 0.02) + audio * 0.04 * Math.sin(t * 2.3 + seed);
		},
		dispose() {
			legGeoL.dispose();
			material.dispose();
		},
	};
}

/** 占位人物工厂, 可直接传给 classroom.populate(factory) */
export function createPlaceholderFactory(): FigureFactory {
	return {
		createFigure: (opts?: FigureCreateOptions) => createPlaceholderFigure(opts),
	};
}
