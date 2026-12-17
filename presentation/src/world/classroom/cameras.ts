import * as THREE from 'three';
import { LAYOUT } from './layout';
import type { CameraPose, CameraPresetName, SeatAnchor } from './types';

const _p = new THREE.Vector3();
const _n = new THREE.Vector3();
const _up = new THREE.Vector3();
const _m = new THREE.Matrix4();

/**
 * 让屏幕平面刚好铺满 fov/aspect 画布的机位。
 * 相机贴回屏幕法线方向, 姿态与屏幕完全对齐(用于 DOM 界面 → 3D 无缝切换)。
 */
export function getScreenFillPose(
	screen: THREE.Object3D,
	widthM: number,
	heightM: number,
	fovDeg: number,
	aspect: number,
	backOff = 0,
): CameraPose {
	screen.updateWorldMatrix(true, false);
	screen.getWorldPosition(_p);
	const quat = new THREE.Quaternion();
	screen.getWorldQuaternion(quat);
	_n.set(0, 0, 1).applyQuaternion(quat).normalize();
	const tanV = Math.tan(THREE.MathUtils.degToRad(fovDeg) / 2);
	const dH = heightM / 2 / tanV;
	const dW = widthM / 2 / (tanV * Math.max(0.01, aspect));
	const d = Math.max(dH, dW) + backOff;
	return {
		position: _p.clone().addScaledVector(_n, d),
		quaternion: quat.clone(),
		target: _p.clone(),
		fov: fovDeg,
	};
}

function lookPose(eye: THREE.Vector3, target: THREE.Vector3, fov: number, up?: THREE.Vector3): CameraPose {
	_up.copy(up ?? new THREE.Vector3(0, 1, 0));
	_m.lookAt(eye, target, _up);
	const q = new THREE.Quaternion().setFromRotationMatrix(_m);
	return { position: eye.clone(), quaternion: q, target: target.clone(), fov };
}

export interface CameraContext {
	heroScreen: THREE.Object3D;
	heroScreenWidth: number;
	heroScreenHeight: number;
	frontScreen: THREE.Object3D;
	heroSeat: SeatAnchor;
}

export interface Cameras {
	getHeroScreenCameraPose(fovDeg?: number, aspect?: number, backOff?: number): CameraPose;
	getFrontScreenCameraPose(fovDeg?: number, aspect?: number, backOff?: number): CameraPose;
	getCameraPreset(name: CameraPresetName, fovDeg?: number, aspect?: number): CameraPose;
	cameraPresets: Record<CameraPresetName, CameraPose>;
	/** 主角头顶点(肩后机位参考) */
	heroHeadPosition: THREE.Vector3;
}

export function createCameras(ctx: CameraContext): Cameras {
	const heroScreenCenter = new THREE.Vector3();
	ctx.heroScreen.getWorldPosition(heroScreenCenter);
	const heroQuat = new THREE.Quaternion();
	ctx.heroScreen.getWorldQuaternion(heroQuat);
	const heroNormal = new THREE.Vector3(0, 0, 1).applyQuaternion(heroQuat).normalize();
	const heroRight = new THREE.Vector3(1, 0, 0).applyQuaternion(heroQuat).normalize();
	const heroUp = new THREE.Vector3(0, 1, 0).applyQuaternion(heroQuat).normalize();

	const frontScreenCenter = new THREE.Vector3();
	ctx.frontScreen.getWorldPosition(frontScreenCenter);

	const seat = ctx.heroSeat;
	const heroHead = new THREE.Vector3(seat.position.x, seat.tierY + 1.18, seat.position.z + 0.06);

	function getHeroScreenCameraPose(fovDeg = 35, aspect = 16 / 9, backOff = 0): CameraPose {
		return getScreenFillPose(ctx.heroScreen, ctx.heroScreenWidth, ctx.heroScreenHeight, fovDeg, aspect, backOff);
	}

	function getFrontScreenCameraPose(fovDeg = 40, aspect = 16 / 9, backOff = 0): CameraPose {
		return getScreenFillPose(ctx.frontScreen, LAYOUT.frontScreen.w, LAYOUT.frontScreen.h, fovDeg, aspect, backOff);
	}

	/** 主角肩后: 稍微偏右上方, 越过主角肩头看屏幕 */
	const overShoulderEye = heroScreenCenter
		.clone()
		.addScaledVector(heroNormal, 0.92)
		.addScaledVector(heroRight, 0.34)
		.addScaledVector(heroUp, 0.36);
	const overShoulderTarget = heroScreenCenter.clone().addScaledVector(heroRight, 0.04);

	/** 后上方俯瞰全场(尽量高、尽量靠后, 能看到阶梯感与居中幕布) */
	const hallWideEye = new THREE.Vector3(0, 4.32, 6.14);
	const hallWideTarget = new THREE.Vector3(0, 2.4, -5.4);

	/** 讲台视角(老师眼睛高度朝学生) */
	const fromTeacherEye = new THREE.Vector3(LAYOUT.teacher.x, LAYOUT.stage.h + 1.62, LAYOUT.teacher.z);
	const fromTeacherTarget = new THREE.Vector3(0.35, 1.45, 2.4);

	const presets: Record<CameraPresetName, CameraPose> = {
		heroScreen: getHeroScreenCameraPose(35, 16 / 9),
		overShoulder: lookPose(overShoulderEye, overShoulderTarget, 40),
		hallWide: lookPose(hallWideEye, hallWideTarget, 45),
		frontScreen: getFrontScreenCameraPose(40, 16 / 9),
		fromTeacher: lookPose(fromTeacherEye, fromTeacherTarget, 55),
	};

	function getCameraPreset(name: CameraPresetName, fovDeg?: number, aspect?: number): CameraPose {
		switch (name) {
			case 'heroScreen':
				return getHeroScreenCameraPose(fovDeg ?? 35, aspect ?? 16 / 9);
			case 'frontScreen':
				return getFrontScreenCameraPose(fovDeg ?? 40, aspect ?? 16 / 9);
			case 'overShoulder': {
				const p = presets.overShoulder;
				return lookPose(p.position.clone(), heroScreenCenter.clone().addScaledVector(heroRight, 0.04), fovDeg ?? p.fov);
			}
			case 'hallWide': {
				const p = presets.hallWide;
				return lookPose(hallWideEye.clone(), hallWideTarget.clone(), fovDeg ?? p.fov);
			}
			case 'fromTeacher': {
				const p = presets.fromTeacher;
				return lookPose(fromTeacherEye.clone(), fromTeacherTarget.clone(), fovDeg ?? p.fov);
			}
			default:
				return presets[name];
		}
	}

	return {
		getHeroScreenCameraPose,
		getFrontScreenCameraPose,
		getCameraPreset,
		cameraPresets: presets,
		heroHeadPosition: heroHead,
	};
}
