// Canonical figure proportions: skeleton joints + the SDF primitives that sculpt the
// body around them. One metre = one world unit. The figure faces +Z, its roots stands
// on y = 0 under the pelvis; left side is +X. Bind pose is a relaxed A-pose with the
// arms ~19 deg away from the body (kept apart from the torso so the smooth union
// leaves a clear armpit gap).
//
// All per-figure variety (height / build) is applied through bone + root scaling at
// runtime; every figure shares the exact same generated body mesh.

import type { Vec3 } from './math';
import type { Prim, BlendConfig } from './sdf';

export type BoneName =
	| 'hips'
	| 'spine'
	| 'chest'
	| 'neck'
	| 'head'
	| 'shoulderL'
	| 'upperArmL'
	| 'foreArmL'
	| 'handL'
	| 'shoulderR'
	| 'upperArmR'
	| 'foreArmR'
	| 'handR'
	| 'thighL'
	| 'shinL'
	| 'footL'
	| 'thighR'
	| 'shinR'
	| 'footR';

export interface BoneDef {
	name: BoneName;
	parent: BoneName | null;
	/** bind-pose start (joint) */
	a: Vec3;
	/** bind-pose end (next joint / tip) */
	b: Vec3;
}

export interface BodyDefinition {
	/** hierarchy order: parents before children */
	bones: BoneDef[];
	/** smooth-union body primitives */
	prims: Prim[];
	/** grouped smooth-union blend radii */
	blend: BlendConfig;
}

export const BONE_NAMES: readonly BoneName[] = [
	'hips',
	'spine',
	'chest',
	'neck',
	'head',
	'shoulderL',
	'upperArmL',
	'foreArmL',
	'handL',
	'shoulderR',
	'upperArmR',
	'foreArmR',
	'handR',
	'thighL',
	'shinL',
	'footL',
	'thighR',
	'shinR',
	'footR',
];

/** Joint positions shared by the mesh primitives and the skeleton. */
const J = {
	pelvis: [0, 0.95, 0] as Vec3,
	spineBase: [0, 1.06, 0] as Vec3,
	chestBase: [0, 1.185, 0] as Vec3,
	neckBase: [0, 1.36, 0] as Vec3,
	headBase: [0, 1.462, 0] as Vec3,
	headTip: [0, 1.64, 0] as Vec3,
	shoulderL: [0.152, 1.334, 0] as Vec3,
	elbowL: [0.248, 1.058, 0] as Vec3,
	wristL: [0.29, 0.798, 0] as Vec3,
	handTipL: [0.3, 0.703, 0] as Vec3,
	hipL: [0.093, 0.922, 0] as Vec3,
	kneeL: [0.097, 0.485, 0] as Vec3,
	ankleL: [0.0995, 0.082, 0] as Vec3,
	toeL: [0.101, 0.03, 0.135] as Vec3,
	clavicleL: [0.04, 1.318, 0] as Vec3,
};

function mirror(v: Vec3): Vec3 {
	return [-v[0], v[1], v[2]];
}

/** Capsule along a bone, extended past both joints so neighbouring segments overlap
 *  and the smooth union produces a clean joint instead of a crease ring. */
function limbCapsule(
	a: Vec3,
	b: Vec3,
	r0: number,
	r1: number,
	group: string,
	extend0 = 0.45,
	extend1 = 0.45,
): Prim {
	const dx = b[0] - a[0];
	const dy = b[1] - a[1];
	const dz = b[2] - a[2];
	const l = Math.hypot(dx, dy, dz) || 1;
	const ux = dx / l;
	const uy = dy / l;
	const uz = dz / l;
	const e0 = r0 * extend0;
	const e1 = r1 * extend1;
	return {
		kind: 'cone',
		a: [a[0] - ux * e0, a[1] - uy * e0, a[2] - uz * e0],
		b: [b[0] + ux * e1, b[1] + uy * e1, b[2] + uz * e1],
		r0,
		r1,
		group,
	};
}

export function canonicalBody(): BodyDefinition {
	const bones: BoneDef[] = [
		{ name: 'hips', parent: null, a: J.pelvis, b: J.spineBase },
		{ name: 'spine', parent: 'hips', a: J.spineBase, b: J.chestBase },
		{ name: 'chest', parent: 'spine', a: J.chestBase, b: J.neckBase },
		{ name: 'neck', parent: 'chest', a: J.neckBase, b: J.headBase },
		{ name: 'head', parent: 'neck', a: J.headBase, b: J.headTip },
		{ name: 'shoulderL', parent: 'chest', a: J.clavicleL, b: J.shoulderL },
		{ name: 'upperArmL', parent: 'shoulderL', a: J.shoulderL, b: J.elbowL },
		{ name: 'foreArmL', parent: 'upperArmL', a: J.elbowL, b: J.wristL },
		{ name: 'handL', parent: 'foreArmL', a: J.wristL, b: J.handTipL },
		{ name: 'shoulderR', parent: 'chest', a: mirror(J.clavicleL), b: mirror(J.shoulderL) },
		{ name: 'upperArmR', parent: 'shoulderR', a: mirror(J.shoulderL), b: mirror(J.elbowL) },
		{ name: 'foreArmR', parent: 'upperArmR', a: mirror(J.elbowL), b: mirror(J.wristL) },
		{ name: 'handR', parent: 'foreArmR', a: mirror(J.wristL), b: mirror(J.handTipL) },
		{ name: 'thighL', parent: 'hips', a: J.hipL, b: J.kneeL },
		{ name: 'shinL', parent: 'thighL', a: J.kneeL, b: J.ankleL },
		{ name: 'footL', parent: 'shinL', a: [J.ankleL[0], 0.078, 0], b: J.toeL },
		{ name: 'thighR', parent: 'hips', a: mirror(J.hipL), b: mirror(J.kneeL) },
		{ name: 'shinR', parent: 'thighR', a: mirror(J.kneeL), b: mirror(J.ankleL) },
		{ name: 'footR', parent: 'shinR', a: [-J.ankleL[0], 0.078, 0], b: mirror(J.toeL) },
	];

	const prims: Prim[] = [
		// ---- torso core: one deeply overlapped chain, generous blend radius ----
		// pelvis / glutes
		{ kind: 'cone', a: [0, 0.898, 0], b: [0, 0.958, 0], r0: 0.104, r1: 0.104, sx: 1.26, sz: 0.94 },
		{ kind: 'ell', c: [0.058, 0.902, -0.042], r: [0.073, 0.068, 0.05] },
		{ kind: 'ell', c: [-0.058, 0.902, -0.042], r: [0.073, 0.068, 0.05] },
		// waist (slight taper) -> chest (wider), deeply overlapping
		{ kind: 'cone', a: [0, 0.985, 0], b: [0, 1.115, 0], r0: 0.0845, r1: 0.089, sx: 1.18, sz: 0.87 },
		{ kind: 'cone', a: [0, 1.09, 0], b: [0, 1.33, 0], r0: 0.096, r1: 0.106, sx: 1.24, sz: 0.9 },
		// clavicle yoke
		{ kind: 'cone', a: [-0.095, 1.331, 0], b: [0.095, 1.331, 0], r0: 0.052, r1: 0.052, sz: 0.92 },
		// neck / head (egg, no features)
		{ kind: 'cone', a: [0, 1.35, 0], b: [0, 1.462, 0], r0: 0.045, r1: 0.048 },
		{ kind: 'ell', c: [0, 1.622, 0.004], r: [0.079, 0.108, 0.088] },
		{ kind: 'ell', c: [0, 1.562, 0.022], r: [0.051, 0.06, 0.056] },
		// ---- arms (own groups) ----
		{ kind: 'ell', c: [0.152, 1.332, 0], r: [0.054, 0.05, 0.047], group: 'armL' },
		limbCapsule(J.shoulderL, J.elbowL, 0.038, 0.0295, 'armL'),
		limbCapsule(J.elbowL, J.wristL, 0.029, 0.0225, 'armL'),
		limbCapsule(J.wristL, J.handTipL, 0.0245, 0.019, 'armL', 0.6, 0.5),
		{ kind: 'ell', c: [-0.152, 1.332, 0], r: [0.054, 0.05, 0.047], group: 'armR' },
		limbCapsule(mirror(J.shoulderL), mirror(J.elbowL), 0.038, 0.0295, 'armR'),
		limbCapsule(mirror(J.elbowL), mirror(J.wristL), 0.029, 0.0225, 'armR'),
		limbCapsule(mirror(J.wristL), mirror(J.handTipL), 0.0245, 0.019, 'armR', 0.6, 0.5),
		// ---- legs (own groups) ----
		limbCapsule(J.hipL, J.kneeL, 0.077, 0.054, 'legL', 0.5, 0.5),
		limbCapsule(J.kneeL, J.ankleL, 0.0515, 0.0305, 'legL', 0.5, 0.5),
		limbCapsule([J.ankleL[0], 0.078, 0], J.toeL, 0.033, 0.0225, 'legL', 0.5, 0.4),
		{ kind: 'ell', c: [0.0995, 0.045, -0.03], r: [0.035, 0.042, 0.037], group: 'legL' },
		limbCapsule(mirror(J.hipL), mirror(J.kneeL), 0.077, 0.054, 'legR', 0.5, 0.5),
		limbCapsule(mirror(J.kneeL), mirror(J.ankleL), 0.0515, 0.0305, 'legR', 0.5, 0.5),
		limbCapsule([-J.ankleL[0], 0.078, 0], mirror(J.toeL), 0.033, 0.0225, 'legR', 0.5, 0.4),
		{ kind: 'ell', c: [-0.0995, 0.045, -0.03], r: [0.035, 0.042, 0.037], group: 'legR' },
	];

	return {
		bones,
		prims,
		blend: { coreK: 0.05, limbK: 0.02, attachK: 0.033 },
	};
}
