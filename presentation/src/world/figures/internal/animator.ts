// Procedural animation core for one figure.
//
// - base poses are authored in character space (poses.ts) and compiled once;
// - state changes cross-fade in 0.3-0.6 s by slerping the absolute pose quats;
// - sitDown / standUp play a 3-key timeline (stand -> crouch -> sit);
// - over the pose we layer *additive character-space rotations* (breathing, sway,
//   nodding, typing, walking gait). They are pre-multiplied in the parent's posed
//   frame, so children follow naturally like a real FK rig;
// - audio level (speaker volume) drives restrained bobbing / typing energy with
//   per-figure phase, amplitude, attack/release and delay so a crowd never moves
//   in lockstep.
//
// Steady-state updates allocate nothing: all buffers are preallocated.

import { clamp, makeRng, quat, smoothstep, type Quat, type Vec3 } from './math';
import { basePoseSpecs, compilePose, type FigureState, type PoseSpec } from './poses';
import { BONE_NAMES, canonicalBody, type BoneDef, type BoneName } from './proportions';

export interface SkeletonLayout {
	bones: BoneDef[];
	index: Map<BoneName, number>;
	parent: Int32Array;
	restWorldQuat: Quat[];
	restWorldInv: Quat[];
	restLocalQuat: Quat[];
	restLocalPos: Vec3[];
	hipsRest: Vec3;
	boneCount: number;
}

const UP: Vec3 = [0, 1, 0];
const AXES: Record<'x' | 'y' | 'z', Vec3> = {
	x: [1, 0, 0],
	y: [0, 1, 0],
	z: [0, 0, 1],
};
const IDENT: Quat = [0, 0, 0, 1];

/** Build the local frame data used to convert character-space poses into bone locals. */
export function buildSkeletonLayout(bones: BoneDef[]): SkeletonLayout {
	const index = new Map<BoneName, number>();
	bones.forEach((b, i) => index.set(b.name, i));
	const n = bones.length;
	const parent = new Int32Array(n).fill(-1);
	const restLocalQuat: Quat[] = [];
	const restWorldQuat: Quat[] = [];
	const restWorldInv: Quat[] = [];
	const restLocalPos: Vec3[] = [];
	for (let i = 0; i < n; i++) {
		const b = bones[i];
		const p = b.parent === null ? -1 : (index.get(b.parent) ?? -1);
		parent[i] = p;
		const dirChar = normalize3([b.b[0] - b.a[0], b.b[1] - b.a[1], b.b[2] - b.a[2]]);
		// the local rest rotation maps +Y onto the bone direction expressed in the
		// PARENT's frame; composing along the chain then reproduces the character-space
		// direction exactly
		const dirLocal = p >= 0 ? quat.rotate(restWorldInv[p], dirChar) : dirChar;
		const lq = quat.fromUnitVectors(UP, dirLocal);
		restLocalQuat.push(lq);
		const wq = p >= 0 ? quat.mul(restWorldQuat[p], lq) : lq;
		restWorldQuat.push(wq);
		restWorldInv.push(quat.conj(wq));
		if (p >= 0) {
			const pa = bones[p].a;
			const rel: Vec3 = [b.a[0] - pa[0], b.a[1] - pa[1], b.a[2] - pa[2]];
			restLocalPos.push(quat.rotate(quat.conj(restWorldQuat[p]), rel));
		} else {
			restLocalPos.push([b.a[0], b.a[1], b.a[2]]);
		}
	}
	return {
		bones,
		index,
		parent,
		restWorldQuat,
		restWorldInv,
		restLocalQuat,
		restLocalPos,
		hipsRest: bones[0].a,
		boneCount: n,
	};
}

function normalize3(v: Vec3): Vec3 {
	const l = Math.hypot(v[0], v[1], v[2]) || 1;
	return [v[0] / l, v[1] / l, v[2] / l];
}

interface CompiledBase {
	delta: Quat[];
	hipsOffset: Vec3;
}

const BASE_POSES: Record<string, CompiledBase> = (() => {
	const bodyBones = canonicalBody().bones;
	const specs = basePoseSpecs();
	const out: Record<string, CompiledBase> = {};
	for (const key of Object.keys(specs) as Array<keyof typeof specs>) {
		const compiled = compilePose(specs[key] as PoseSpec, bodyBones);
		out[key] = { delta: compiled.delta, hipsOffset: compiled.hipsOffset };
	}
	return out;
})();

export const BONE_ID: Record<BoneName, number> = (() => {
	const out = {} as Record<BoneName, number>;
	BONE_NAMES.forEach((n, i) => {
		out[n] = i;
	});
	return out;
})();

interface OscLayer {
	bone: BoneName;
	axis: 'x' | 'y' | 'z';
	freq: number;
	amp: number;
	audio: number;
	kind?: 'sin' | 'nervous';
}

/** Restrained motion layers per state (radians). */
const OSC: Record<string, OscLayer[]> = {
	stand: [
		{ bone: 'chest', axis: 'x', freq: 0.22, amp: 0.011, audio: 0.03 },
		{ bone: 'head', axis: 'x', freq: 0.19, amp: 0.008, audio: 0.028 },
		{ bone: 'spine', axis: 'z', freq: 0.11, amp: 0.008, audio: 0.01 },
	],
	sit: [
		{ bone: 'chest', axis: 'x', freq: 0.26, amp: 0.012, audio: 0.035 },
		{ bone: 'head', axis: 'x', freq: 0.22, amp: 0.009, audio: 0.03 },
		{ bone: 'spine', axis: 'z', freq: 0.13, amp: 0.009, audio: 0.012 },
	],
	sitType: [
		{ bone: 'chest', axis: 'x', freq: 0.3, amp: 0.01, audio: 0.03 },
		{ bone: 'head', axis: 'x', freq: 0.24, amp: 0.008, audio: 0.025 },
		{ bone: 'foreArmL', axis: 'x', freq: 3.3, amp: 0.03, audio: 0.05, kind: 'nervous' },
		{ bone: 'foreArmR', axis: 'x', freq: 3.7, amp: 0.03, audio: 0.05, kind: 'nervous' },
		{ bone: 'handL', axis: 'x', freq: 3.9, amp: 0.045, audio: 0.08, kind: 'nervous' },
		{ bone: 'handR', axis: 'x', freq: 4.3, amp: 0.045, audio: 0.08, kind: 'nervous' },
	],
	sitListen: [
		{ bone: 'head', axis: 'x', freq: 0.16, amp: 0.016, audio: 0.045 },
		{ bone: 'neck', axis: 'x', freq: 0.16, amp: 0.01, audio: 0.02 },
		{ bone: 'chest', axis: 'x', freq: 0.2, amp: 0.007, audio: 0.025 },
		{ bone: 'spine', axis: 'z', freq: 0.09, amp: 0.01, audio: 0.008 },
	],
	teacherTalk: [
		{ bone: 'upperArmR', axis: 'x', freq: 0.13, amp: 0.075, audio: 0.16 },
		{ bone: 'upperArmR', axis: 'z', freq: 0.09, amp: 0.055, audio: 0.1 },
		{ bone: 'foreArmR', axis: 'x', freq: 0.17, amp: 0.09, audio: 0.14 },
		{ bone: 'chest', axis: 'y', freq: 0.07, amp: 0.04, audio: 0.02 },
		{ bone: 'chest', axis: 'x', freq: 0.2, amp: 0.012, audio: 0.03 },
		{ bone: 'head', axis: 'y', freq: 0.08, amp: 0.09, audio: 0.02 },
		{ bone: 'head', axis: 'x', freq: 0.22, amp: 0.01, audio: 0.03 },
		{ bone: 'spine', axis: 'z', freq: 0.06, amp: 0.014, audio: 0.01 },
	],
	walk: [{ bone: 'chest', axis: 'x', freq: 0.9, amp: 0.01, audio: 0.02 }],
	sitDown: [],
	standUp: [],
};

const SIT_DOWN_DUR = 1.05;
const STAND_UP_DUR = 0.95;

const DEFAULT_BLEND: Record<FigureState, number> = {
	stand: 0.45,
	walk: 0.35,
	sit: 0.5,
	sitType: 0.45,
	sitListen: 0.45,
	teacherTalk: 0.55,
	sitDown: 0.15,
	standUp: 0.15,
};

interface OscInstance {
	boneIdx: number;
	axis: 0 | 1 | 2;
	freq: number;
	amp: number;
	audio: number;
	phase: number;
	kind: 'sin' | 'nervous';
	secondaryPhase: number;
}

export interface FigureUpdateParams {
	audioLevel?: number;
	timeScale?: number;
	/** walk cadence in Hz */
	walkCadence?: number;
}

export class FigureAnimator {
	readonly layout: SkeletonLayout;
	private state: FigureState;
	private blendDur = 0;
	private blendT = 1;
	private simT = 0;
	private stateT0 = 0;
	private audio = 0;
	private fromDelta: Quat[];
	private fromHips: Vec3 = [0, 0, 0];
	private poseOut: CompiledBase;
	private fromScratch: CompiledBase;
	private oscByState: Record<string, OscInstance[]> = {};
	private audioRing = new Float32Array(64);
	private audioRingIdx = 0;
	private audioDelayFrames: number;
	private audioAttack: number;
	private audioRelease: number;
	private walkPhase = 0;
	private walkCadence: number;
	private gx = new Float32Array(19);
	private gy = new Float32Array(19);
	private gz = new Float32Array(19);

	constructor(layout: SkeletonLayout, seed: number) {
		this.layout = layout;
		const rng = makeRng(seed);
		this.state = 'stand';
		this.audioDelayFrames = Math.floor(rng() * 6);
		this.audioAttack = 0.05 + rng() * 0.08;
		this.audioRelease = 0.22 + rng() * 0.26;
		this.walkCadence = 1.7 + rng() * 0.25;
		const n = layout.boneCount;
		this.poseOut = { delta: [], hipsOffset: [0, 0, 0] };
		for (let i = 0; i < n; i++) this.poseOut.delta.push([0, 0, 0, 1]);
		this.fromScratch = { delta: [], hipsOffset: [0, 0, 0] };
		for (let i = 0; i < n; i++) this.fromScratch.delta.push([0, 0, 0, 1]);
		this.fromDelta = BASE_POSES.stand.delta.map((q) => [...q] as Quat);
		for (const st of Object.keys(OSC)) {
			const inst: OscInstance[] = [];
			for (const layer of OSC[st]) {
				const idx = BONE_ID[layer.bone];
				if (idx === undefined) continue;
				inst.push({
					boneIdx: idx,
					axis: layer.axis === 'x' ? 0 : layer.axis === 'y' ? 1 : 2,
					freq: layer.freq * (0.85 + rng() * 0.3),
					amp: layer.amp * (0.7 + rng() * 0.6),
					audio: layer.audio * (0.7 + rng() * 0.6),
					phase: rng() * Math.PI * 2,
					kind: layer.kind ?? 'sin',
					secondaryPhase: rng() * Math.PI * 2,
				});
			}
			this.oscByState[st] = inst;
		}
	}

	getState(): FigureState {
		return this.state;
	}

	getSimTime(): number {
		return this.simT;
	}

	/** jump to the stable pose of `state` (initial setup / teleports) */
	warpTo(state: FigureState): void {
		this.state = state;
		this.blendT = 1;
		this.blendDur = 0;
		this.stateT0 = this.simT;
	}

	setState(state: FigureState, opts?: { blend?: number }): void {
		if (state === this.state) return;
		this.resolvePose(this.state, this.simT - this.stateT0, this.fromScratch);
		for (let i = 0; i < this.fromScratch.delta.length; i++) {
			const s = this.fromScratch.delta[i];
			const d = this.fromDelta[i];
			d[0] = s[0];
			d[1] = s[1];
			d[2] = s[2];
			d[3] = s[3];
		}
		this.fromHips = [...this.fromScratch.hipsOffset] as Vec3;
		this.state = state;
		this.blendDur = Math.max(0.001, opts?.blend ?? DEFAULT_BLEND[state]);
		this.blendT = 0;
		this.stateT0 = this.simT;
	}

	/** Fill `out` with the pose of `state` at its own elapsed time. */
	private resolvePose(state: FigureState, elapsed: number, out: CompiledBase): void {
		if (state === 'sitDown' || state === 'standUp') {
			const keys =
				state === 'sitDown'
					? [BASE_POSES.stand, BASE_POSES.crouch, BASE_POSES.sit]
					: [BASE_POSES.sit, BASE_POSES.crouch, BASE_POSES.stand];
			const dur = state === 'sitDown' ? SIT_DOWN_DUR : STAND_UP_DUR;
			const p = clamp(elapsed / dur, 0, 1);
			const u = p < 0.5 ? smoothstep(p * 2) : smoothstep((p - 0.5) * 2);
			const a = p < 0.5 ? keys[0] : keys[1];
			const b = p < 0.5 ? keys[1] : keys[2];
			for (let i = 0; i < a.delta.length; i++) {
				const q = quat.slerp(a.delta[i], b.delta[i], u);
				const d = out.delta[i];
				d[0] = q[0];
				d[1] = q[1];
				d[2] = q[2];
				d[3] = q[3];
			}
			out.hipsOffset[0] = a.hipsOffset[0] + (b.hipsOffset[0] - a.hipsOffset[0]) * u;
			out.hipsOffset[1] = a.hipsOffset[1] + (b.hipsOffset[1] - a.hipsOffset[1]) * u;
			out.hipsOffset[2] = a.hipsOffset[2] + (b.hipsOffset[2] - a.hipsOffset[2]) * u;
			return;
		}
		const base = BASE_POSES[state] ?? BASE_POSES.stand;
		for (let i = 0; i < base.delta.length; i++) {
			const s = base.delta[i];
			const d = out.delta[i];
			d[0] = s[0];
			d[1] = s[1];
			d[2] = s[2];
			d[3] = s[3];
		}
		out.hipsOffset[0] = base.hipsOffset[0];
		out.hipsOffset[1] = base.hipsOffset[1];
		out.hipsOffset[2] = base.hipsOffset[2];
	}

	private updateAudio(realDt: number, level: number): void {
		this.audioRing[this.audioRingIdx] = clamp(level, 0, 1);
		this.audioRingIdx = (this.audioRingIdx + 1) % this.audioRing.length;
		const readIdx =
			(this.audioRingIdx - 1 - this.audioDelayFrames + this.audioRing.length * 2) %
			this.audioRing.length;
		const delayed = this.audioRing[readIdx];
		const tau = delayed > this.audio ? this.audioAttack : this.audioRelease;
		const k = 1 - Math.exp(-realDt / Math.max(1e-4, tau));
		this.audio += (delayed - this.audio) * k;
	}

	/**
	 * Advance the animator and write 4 local quaternion floats per bone into outLocal,
	 * plus the hips position into outHips.
	 */
	write(
		dt: number,
		params: FigureUpdateParams | undefined,
		outLocal: Float64Array,
		outHips: Float64Array,
	): void {
		const ts = params?.timeScale ?? 1;
		const realDt = Math.max(0, dt);
		this.simT += realDt * ts;
		this.updateAudio(realDt, params?.audioLevel ?? 0);

		// transient states finish and hand over to their stable pose
		if (this.state === 'sitDown' && this.simT - this.stateT0 >= SIT_DOWN_DUR) {
			this.warpTo('sit');
		} else if (this.state === 'standUp' && this.simT - this.stateT0 >= STAND_UP_DUR) {
			this.warpTo('stand');
		}

		if (this.blendT < 1) {
			this.blendT = Math.min(1, this.blendT + (realDt * ts) / this.blendDur);
		}

		// target pose
		this.resolvePose(this.state, this.simT - this.stateT0, this.poseOut);
		const cur = this.poseOut;
		const delta = cur.delta;
		let hipsX = cur.hipsOffset[0];
		let hipsY = cur.hipsOffset[1];
		let hipsZ = cur.hipsOffset[2];
		if (this.blendT < 1) {
			const w = smoothstep(this.blendT);
			for (let i = 0; i < delta.length; i++) {
				const q = quat.slerp(this.fromDelta[i], delta[i], w);
				const d = delta[i];
				d[0] = q[0];
				d[1] = q[1];
				d[2] = q[2];
				d[3] = q[3];
			}
			hipsX = this.fromHips[0] + (hipsX - this.fromHips[0]) * w;
			hipsY = this.fromHips[1] + (hipsY - this.fromHips[1]) * w;
			hipsZ = this.fromHips[2] + (hipsZ - this.fromHips[2]) * w;
		}

		// additive character-space angles per bone
		this.gx.fill(0);
		this.gy.fill(0);
		this.gz.fill(0);
		const cadence = params?.walkCadence ?? this.walkCadence;
		if (this.state === 'walk') {
			this.walkPhase += realDt * ts * cadence * Math.PI * 2;
			const ph = this.walkPhase;
			const swing = Math.sin(ph);
			const swingB = Math.sin(ph + Math.PI);
			const gaitAmp = 0.4;
			const thighL = gaitAmp * swing;
			const thighR = gaitAmp * swingB;
			const kneeL = Math.max(0, 0.85 * Math.sin(ph + 2.4));
			const kneeR = Math.max(0, 0.85 * Math.sin(ph + Math.PI + 2.4));
			this.gx[BONE_ID.thighL] += thighL;
			this.gx[BONE_ID.thighR] += thighR;
			this.gx[BONE_ID.shinL] += kneeL;
			this.gx[BONE_ID.shinR] += kneeR;
			this.gx[BONE_ID.footL] += -0.7 * (thighL + kneeL);
			this.gx[BONE_ID.footR] += -0.7 * (thighR + kneeR);
			this.gx[BONE_ID.upperArmL] += -0.3 * swing;
			this.gx[BONE_ID.upperArmR] += -0.3 * swingB;
			this.gx[BONE_ID.foreArmL] += 0.16 + 0.08 * Math.max(0, swing);
			this.gx[BONE_ID.foreArmR] += 0.16 + 0.08 * Math.max(0, swingB);
			this.gy[BONE_ID.chest] += 0.06 * swing;
			this.gy[BONE_ID.hips] += -0.04 * swing;
			this.gz[BONE_ID.hips] += 0.03 * swing;
		}

		const layers = this.oscByState[this.state] ?? [];
		const t = this.simT;
		for (let li = 0; li < layers.length; li++) {
			const L = layers[li];
			let angle: number;
			if (L.kind === 'nervous') {
				const n1 = Math.sin(t * 1.7 + L.secondaryPhase) * Math.sin(t * 2.31 + L.phase);
				const bursty = 0.35 + 0.65 * n1 * n1;
				angle = Math.sin(t * L.freq * Math.PI * 2 + L.phase) * L.amp * bursty;
			} else {
				angle = Math.sin(t * L.freq * Math.PI * 2 + L.phase) * L.amp;
			}
			const a = angle + L.audio * this.audio * Math.sin(t * L.freq * 1.37 * Math.PI * 2 + L.phase * 1.7);
			if (L.axis === 0) this.gx[L.boneIdx] += a;
			else if (L.axis === 1) this.gy[L.boneIdx] += a;
			else this.gz[L.boneIdx] += a;
		}

		// character-space deltas -> bone locals (+ additive rotations, pre-multiplied in
		// the posed parent frame so children follow)
		const layout = this.layout;
		const n = layout.boneCount;
		for (let i = 0; i < n; i++) {
			const p = layout.parent[i];
			const Ap = p < 0 ? IDENT : delta[p];
			const Rp = p < 0 ? IDENT : layout.restWorldQuat[p];
			const Pp = p < 0 ? IDENT : quat.mul(Ap, Rp);
			const Pi = quat.mul(delta[i], layout.restWorldQuat[i]);
			let local = p < 0 ? Pi : quat.mul(quat.conj(Pp), Pi);
			const sa = this.gx[i];
			const sb = this.gy[i];
			const sc = this.gz[i];
			if (sa !== 0 || sb !== 0 || sc !== 0) {
				let qOsc = quat.identity();
				if (sc !== 0) qOsc = quat.fromAxisAngle(AXES.z, sc);
				if (sb !== 0) qOsc = quat.mul(quat.fromAxisAngle(AXES.y, sb), qOsc);
				if (sa !== 0) qOsc = quat.mul(quat.fromAxisAngle(AXES.x, sa), qOsc);
				local = quat.mul(quat.mul(quat.conj(Pp), quat.mul(qOsc, Pp)), local);
			}
			outLocal[i * 4] = local[0];
			outLocal[i * 4 + 1] = local[1];
			outLocal[i * 4 + 2] = local[2];
			outLocal[i * 4 + 3] = local[3];
		}

		let bob = 0;
		if (this.state === 'walk') {
			// natural in-place walk: the pelvis drops as the legs split (double support)
			// so whichever leg is near the ground keeps its foot on the floor
			const swingAngle = 0.4 * Math.sin(this.walkPhase);
			bob = -0.78 * (1 - Math.cos(swingAngle));
		}
		outHips[0] = layout.hipsRest[0] + hipsX;
		outHips[1] = layout.hipsRest[1] + hipsY + bob;
		outHips[2] = layout.hipsRest[2] + hipsZ;
	}
}

/** Forward kinematics helper (debug / tests): bone world positions for a local pose. */
export function forwardKinematics(
	layout: SkeletonLayout,
	localQuats: ArrayLike<number>,
	hipsPos: Vec3,
): Vec3[] {
	const n = layout.boneCount;
	const worldPos: Vec3[] = [];
	const worldQuat: Quat[] = [];
	for (let i = 0; i < n; i++) {
		const lq: Quat = [
			localQuats[i * 4],
			localQuats[i * 4 + 1],
			localQuats[i * 4 + 2],
			localQuats[i * 4 + 3],
		];
		const p = layout.parent[i];
		const lp: Vec3 =
			i === 0 ? [hipsPos[0], hipsPos[1], hipsPos[2]] : layout.restLocalPos[i];
		if (p < 0) {
			worldPos.push([lp[0], lp[1], lp[2]]);
			worldQuat.push(lq);
		} else {
			const wp = worldPos[p];
			const wq = worldQuat[p];
			const off = quat.rotate(wq, lp);
			worldPos.push([wp[0] + off[0], wp[1] + off[1], wp[2] + off[2]]);
			worldQuat.push(quat.mul(wq, lq));
		}
	}
	return worldPos;
}
