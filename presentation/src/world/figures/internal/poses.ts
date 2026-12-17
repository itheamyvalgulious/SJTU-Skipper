// Pose library for the procedural figures.
//
// Poses are authored as *character-space aims*: for every bone you give the direction
// its axis (bind pose +Y along the bone) should point at in world space, plus an
// optional yaw / roll applied around character-space axes. That is converted into an
// absolute "world delta" quaternion per bone. The animator later turns those into
// local quaternions along the hierarchy, so a pose never depends on its parents.
//
// The library below is the taste layer: slim mannequin, restrained motion, no cartoon
// exaggeration. All numbers are metres / radians.

import { quat, vec3, type Quat, type Vec3 } from './math';
import type { BoneDef, BoneName } from './proportions';

export type FigureState =
	| 'sit'
	| 'sitType'
	| 'sitListen'
	| 'stand'
	| 'walk'
	| 'teacherTalk'
	| 'sitDown'
	| 'standUp';

export interface BoneAim {
	aim: Vec3;
	/** yaw around the character-space vertical axis (radians) */
	yaw?: number;
	/** roll around the character-space +Z axis (radians) */
	roll?: number;
}

export interface PoseSpec {
	bones: Partial<Record<BoneName, BoneAim>>;
	/** root/hips translation in character space */
	hipsOffset?: Vec3;
}

export interface CompiledPose {
	/** absolute character-space delta rotation per bone (rotation * rest = posed orientation) */
	delta: Quat[];
	hipsOffset: Vec3;
}

const UP: Vec3 = [0, 1, 0];

export function compilePose(spec: PoseSpec, bones: BoneDef[]): CompiledPose {
	const delta: Quat[] = [];
	const hipsOffset: Vec3 = spec.hipsOffset ? [...spec.hipsOffset] : [0, 0, 0];
	for (const b of bones) {
		const restDir = vec3.normalize(vec3.sub(b.b, b.a));
		const a = spec.bones[b.name];
		let q = quat.identity();
		if (a) {
			const aim = vec3.normalize(a.aim);
			const qAim = quat.fromUnitVectors(restDir, aim);
			let qExtra = quat.identity();
			if (a.roll) qExtra = quat.mul(quat.fromAxisAngle([0, 0, 1], a.roll), qExtra);
			if (a.yaw) qExtra = quat.mul(quat.fromAxisAngle(UP, a.yaw), qExtra);
			q = quat.mul(qExtra, qAim);
		}
		delta.push(q);
	}
	return { delta, hipsOffset };
}

/** Aim directions only need to express pose; values get normalised. */
const A = (aim: Vec3, yaw = 0, roll = 0): BoneAim => ({ aim, yaw, roll });

/** relaxed standing, arms hanging with a small gap from the body */
export function poseStand(): PoseSpec {
	return {
		bones: {
			head: A([0, 1, 0.03]),
			upperArmL: A([0.03, -1, 0.015]),
			foreArmL: A([0.0, -1, 0.03]),
			handL: A([-0.02, -1, 0.04]),
			upperArmR: A([-0.03, -1, 0.015]),
			foreArmR: A([0.0, -1, 0.03]),
			handR: A([0.02, -1, 0.04]),
			thighL: A([0.004, -1, 0.006]),
			thighR: A([-0.004, -1, 0.006]),
			shinL: A([0, -1, -0.01]),
			shinR: A([0, -1, -0.01]),
		},
	};
}

/**
 * Seated pose shared by sit / sitType / sitListen.
 * Pelvis reference: hips bone at y = 0.628 above the floor, i.e. the hip joints sit at
 * ~0.60 m; thighs slope down to the knees (~0.48), shins vertical, soles on the floor.
 * With the standard 0.47 m seat top the glutes rest right on the cushion.
 */
export function poseSit(overrides: Partial<Record<BoneName, BoneAim>> = {}): PoseSpec {
	return {
		hipsOffset: [0, -0.322, 0],
		bones: {
			hips: A([0, 1, -0.11]),
			spine: A([0, 1, -0.08]),
			chest: A([0, 1, 0.02]),
			neck: A([0, 1, 0.04]),
			head: A([0, 1, 0.08]),
			thighL: A([0.006, -0.273, 0.962]),
			thighR: A([-0.006, -0.273, 0.962]),
			shinL: A([0, -0.998, -0.06]),
			shinR: A([0, -0.998, -0.06]),
			footL: A([0.01, -0.335, 0.942]),
			footR: A([-0.01, -0.335, 0.942]),
			upperArmL: A([0.25, -0.9, 0.35]),
			foreArmL: A([-0.42, -0.45, 0.79]),
			handL: A([-0.18, -0.48, 0.86]),
			upperArmR: A([-0.25, -0.9, 0.35]),
			foreArmR: A([0.42, -0.45, 0.79]),
			handR: A([0.18, -0.48, 0.86]),
			...overrides,
		},
	};
}

/** seated, typing on the laptop: torso slightly forward, elbows out, wrists above keys */
export function poseSitType(): PoseSpec {
	return poseSit({
		spine: A([0, 0.98, 0.2]),
		chest: A([0, 0.99, 0.13]),
		neck: A([0, 0.995, 0.09]),
		head: A([0, 0.985, 0.16]),
		upperArmL: A([0.2, -0.88, 0.42]),
		foreArmL: A([-0.45, 0.19, 0.87]),
		handL: A([-0.06, -0.45, 0.89]),
		upperArmR: A([-0.2, -0.88, 0.42]),
		foreArmR: A([0.45, 0.19, 0.87]),
		handR: A([0.06, -0.45, 0.89]),
	});
}

/** seated, listening: upright, chin up towards the lecturer, hands resting on thighs */
export function poseSitListen(): PoseSpec {
	return poseSit({
		spine: A([0, 1, -0.03]),
		chest: A([0, 1, 0.02]),
		neck: A([0, 0.995, 0.1]),
		head: A([0, 0.985, 0.17]),
		upperArmL: A([0.28, -0.9, 0.32]),
		foreArmL: A([-0.38, -0.42, 0.82]),
		handL: A([-0.2, -0.5, 0.84]),
		upperArmR: A([-0.28, -0.9, 0.32]),
		foreArmR: A([0.38, -0.42, 0.82]),
		handR: A([0.2, -0.5, 0.84]),
	});
}

/** crouch key pose used by the sitDown / standUp timelines */
export function poseCrouch(): PoseSpec {
	return {
		hipsOffset: [0, -0.16, -0.06],
		bones: {
			hips: A([0, 1, 0.1]),
			spine: A([0, 0.97, 0.24]),
			chest: A([0, 0.98, 0.2]),
			neck: A([0, 0.99, 0.14]),
			head: A([0, 0.99, 0.14]),
			thighL: A([0.01, -0.6, 0.8]),
			thighR: A([-0.01, -0.6, 0.8]),
			shinL: A([0, -0.94, -0.34]),
			shinR: A([0, -0.94, -0.34]),
			footL: A([0.01, -0.335, 0.942]),
			footR: A([-0.01, -0.335, 0.942]),
			upperArmL: A([0.25, -0.95, 0.2]),
			foreArmL: A([-0.1, -0.75, 0.65]),
			handL: A([-0.05, -0.85, 0.52]),
			upperArmR: A([-0.25, -0.95, 0.2]),
			foreArmR: A([0.1, -0.75, 0.65]),
			handR: A([0.05, -0.85, 0.52]),
		},
	};
}

/**
 * Teacher at the lectern: weight on one leg, torso slightly open to the class, the
 * right arm lifted mid-gesture towards the slides, left hand resting on the lectern.
 */
export function poseTeacherTalk(): PoseSpec {
	return {
		bones: {
			hips: A([0, 1, 0.02], -0.06),
			spine: A([0, 1, 0.03], 0.05),
			chest: A([0, 1, 0.06], 0.1),
			neck: A([0, 0.995, 0.1], 0.05),
			head: A([0, 0.99, 0.12], 0.12),
			shoulderR: A([-1, 0.12, 0.1]),
			upperArmR: A([-0.3, -0.72, 0.62]),
			foreArmR: A([-0.12, 0.5, 0.86]),
			handR: A([-0.02, 0.22, 0.97]),
			upperArmL: A([0.16, -0.98, 0.12]),
			foreArmL: A([0.02, -0.82, 0.57]),
			handL: A([-0.1, -0.55, 0.83]),
			thighL: A([0.03, -1, 0.04]),
			thighR: A([-0.02, -1, -0.03]),
			shinL: A([0, -1, 0.02]),
			shinR: A([0, -1, -0.05]),
			footL: A([0.01, -0.335, 0.942], 0.1),
			footR: A([-0.01, -0.335, 0.942], -0.12),
		},
	};
}

/** All static base poses, compiled once by the animator. */
export function basePoseSpecs(): Record<
	'sit' | 'sitType' | 'sitListen' | 'stand' | 'walk' | 'teacherTalk' | 'crouch',
	PoseSpec
> {
	return {
		stand: poseStand(),
		walk: poseStand(),
		sit: poseSit(),
		sitType: poseSitType(),
		sitListen: poseSitListen(),
		teacherTalk: poseTeacherTalk(),
		crouch: poseCrouch(),
	};
}
