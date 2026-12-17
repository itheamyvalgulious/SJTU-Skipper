import * as THREE from 'three';
import { LAYOUT } from './layout';
import type { CameraPose, FlyPath, FlyPathPose, SeatAnchor } from './types';
import { getScreenFillPose } from './cameras';

export interface FlyPathContext {
	heroScreen: THREE.Object3D;
	heroScreenWidth: number;
	heroScreenHeight: number;
	frontScreen: THREE.Object3D;
	heroSeat: SeatAnchor;
}

interface Waypoint {
	position: THREE.Vector3;
	target: THREE.Vector3;
	up: THREE.Vector3;
	fov: number;
	label: string;
}

const Y_UP = new THREE.Vector3(0, 1, 0);

/**
 * 推荐长镜头: hero 屏幕铺满 → 拉远到肩后 → 升高后拉看全景 → 飞向前方幕布铺满。
 * 两端完全贴合对应屏幕机位(可无缝接 DOM 界面)。
 */
export function createFlyPath(ctx: FlyPathContext): FlyPath {
	const heroCenter = new THREE.Vector3();
	ctx.heroScreen.getWorldPosition(heroCenter);
	const heroQuat = new THREE.Quaternion();
	ctx.heroScreen.getWorldQuaternion(heroQuat);
	const heroNormal = new THREE.Vector3(0, 0, 1).applyQuaternion(heroQuat).normalize();
	const heroUp = new THREE.Vector3(0, 1, 0).applyQuaternion(heroQuat).normalize();

	const frontCenter = new THREE.Vector3();
	ctx.frontScreen.getWorldPosition(frontCenter);

	const heroFill: CameraPose = getScreenFillPose(ctx.heroScreen, ctx.heroScreenWidth, ctx.heroScreenHeight, 35, 16 / 9, 0);
	const frontFill: CameraPose = getScreenFillPose(ctx.frontScreen, LAYOUT.frontScreen.w, LAYOUT.frontScreen.h, 40, 16 / 9, 0);

	const waypoints: Waypoint[] = [
		{ position: heroFill.position.clone(), target: heroCenter.clone(), up: heroUp.clone(), fov: 35, label: 'heroScreen' },
		{
			position: heroFill.position.clone().addScaledVector(heroNormal, 0.85),
			target: heroCenter.clone(),
			up: heroUp.clone(),
			fov: 36,
			label: 'pullback',
		},
		{
			position: heroCenter.clone().addScaledVector(heroNormal, 1.55).addScaledVector(new THREE.Vector3(1, 0, 0), 0.52).addScaledVector(heroUp, 0.85),
			target: heroCenter.clone().add(new THREE.Vector3(0.08, 0.01, 0)),
			up: heroUp.clone(),
			fov: 40,
			label: 'overShoulder',
		},
		{
			position: new THREE.Vector3(0.4, 3.6, 3.4),
			target: new THREE.Vector3(0.15, 2.1, -3.2),
			up: Y_UP.clone(),
			fov: 45,
			label: 'rise',
		},
		{
			position: new THREE.Vector3(0, 4.3, 6.02),
			target: new THREE.Vector3(0, 2.45, -5.35),
			up: Y_UP.clone(),
			fov: 45,
			label: 'hallWide',
		},
		{
			position: new THREE.Vector3(0.5, 4.15, 0.5),
			target: new THREE.Vector3(0.05, 3.25, -6.4),
			up: Y_UP.clone(),
			fov: 44,
			label: 'pushIn',
		},
		{
			position: new THREE.Vector3(0.14, 3.6, -1.75),
			target: frontCenter.clone(),
			up: Y_UP.clone(),
			fov: 42,
			label: 'approach',
		},
		{ position: frontFill.position.clone(), target: frontCenter.clone(), up: Y_UP.clone(), fov: 40, label: 'frontScreen' },
	];

	const positionCurve = new THREE.CatmullRomCurve3(
		waypoints.map((w) => w.position.clone()),
		false,
		'catmullrom',
		0.5,
	);
	const targetCurve = new THREE.CatmullRomCurve3(
		waypoints.map((w) => w.target.clone()),
		false,
		'catmullrom',
		0.5,
	);
	const upCurve = new THREE.CatmullRomCurve3(
		waypoints.map((w) => w.up.clone()),
		false,
		'catmullrom',
		0.5,
	);

	positionCurve.arcLengthDivisions = 1200;
	targetCurve.arcLengthDivisions = 1200;
	upCurve.arcLengthDivisions = 1200;

	// 控制点在弧长参数上的位置(divisions = (N-1)*k → 每个控制点落在整格上)
	const divisions = (waypoints.length - 1) * 400;
	const lengths = positionCurve.getLengths(divisions);
	const total = lengths[lengths.length - 1] || 1;
	const waypointU = waypoints.map((w, i) => {
		const u = lengths[i * 400] / total;
		return { u: THREE.MathUtils.clamp(u, 0, 1), label: w.label };
	});
	// 端点强制精确
	waypointU[0].u = 0;
	waypointU[waypointU.length - 1].u = 1;

	const _m = new THREE.Matrix4();
	const _up = new THREE.Vector3();

	function interpolateFov(u: number): number {
		for (let i = 0; i < waypointU.length - 1; i++) {
			const a = waypointU[i];
			const b = waypointU[i + 1];
			if (u >= a.u && u <= b.u) {
				const span = Math.max(1e-5, b.u - a.u);
				const f = (u - a.u) / span;
				return THREE.MathUtils.lerp(waypoints[i].fov, waypoints[i + 1].fov, f);
			}
		}
		return waypoints[waypoints.length - 1].fov;
	}

	function getPoseAt(uRaw: number): FlyPathPose {
		const u = THREE.MathUtils.clamp(uRaw, 0, 1);
		const position = positionCurve.getPointAt(u, new THREE.Vector3());
		const target = targetCurve.getPointAt(u, new THREE.Vector3());
		upCurve.getPointAt(u, _up);
		if (_up.lengthSq() < 1e-8) _up.set(0, 1, 0);
		_up.normalize();
		_m.lookAt(position, target, _up);
		const quaternion = new THREE.Quaternion().setFromRotationMatrix(_m);
		return { position, quaternion, target, fov: interpolateFov(u), u };
	}

	return {
		positionCurve,
		targetCurve,
		waypoints: waypointU,
		getPoseAt,
	};
}
