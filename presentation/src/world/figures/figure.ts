// createFigure: a single procedurally generated, smoothly skinned mannequin with a
// procedural animation state machine.
//
// Conventions
//  - 1 unit = 1 metre, +Y up, the figure faces +Z in its default orientation.
//  - object3D origin: the floor point directly below the pelvis. The standing bind
//    pose stands on y = 0. In the seated states the hips bone sits at y ≈ 0.628
//    (hip joints ~0.60) so the figure rests naturally on a 0.47 m seat with the
//    soles flat on the floor and the pelvis at x = z = 0 above the seat centre.
//  - update(): call once per frame with dt (seconds); `t` is accepted for interface
//    compatibility but the animator keeps its own time.
//  - params.audioLevel (0..1) drives the restrained bobbing / typing energy,
//    params.timeScale fast-forwards idle cycles and walk cadence (time-lapse shots).

import * as THREE from 'three';
import { getFigureAssets, type FigureAssets, type FigureLod } from './assets';
import { FigureAnimator, type FigureUpdateParams, type SkeletonLayout } from './internal/animator';
import type { FigureState } from './internal/poses';

export type { FigureState };
export type { FigureUpdateParams };

const SEATED_STATES: ReadonlySet<FigureState> = new Set<FigureState>([
	'sit',
	'sitType',
	'sitListen',
	'sitDown',
	'standUp',
]);

export interface FigureOptions {
	/** deterministic per-figure variation (pose phases, audio delay, height/build jitter) */
	seed?: number;
	/** target height in metres (default 1.75) */
	height?: number;
	/** body build multiplier applied to x/z (1 = canonical, <1 slimmer, >1 broader) */
	build?: number;
	/** material colour (default matte white #E8EBEE) */
	color?: THREE.ColorRepresentation;
	/**
	 * geometry LOD. Default: 'crowd' for the seeded states (they are used in bulk —
	 * a classroom of 80 must stay inside the triangle budget) and 'hero' otherwise.
	 * Pass explicitly when a seated figure is the close-up subject, or call
	 * `figure.setLod('hero')` later (instant, shares the skeleton).
	 */
	lod?: FigureLod;
	/** initial animation state (default 'stand') */
	state?: FigureState;
	/** extra uniform scale on top of `height` (matches the classroom's figure options) */
	scale?: number;
	/** whether the skinned mesh casts shadows (default false — the room uses fake contact shadows) */
	castShadow?: boolean;
}

export interface Figure {
	readonly object3D: THREE.Group;
	readonly mesh: THREE.SkinnedMesh;
	readonly skeleton: THREE.Skeleton;
	readonly bones: THREE.Bone[];
	readonly height: number;
	/** hips (pelvis) bone height in the seated states — seat reference for classroom placement */
	readonly seatHipsY: number;
	setState(state: FigureState, opts?: { blend?: number }): void;
	getState(): FigureState;
	/** swap the body geometry LOD at runtime (keeps bones, pose and material) */
	setLod(lod: FigureLod): void;
	getLod(): FigureLod;
	/** walk a polyline (Object3D-space positions), facing the tangent; resolves when done */
	walkTo(path: THREE.Vector3[], speed: number): Promise<void>;
	update(dt: number, t: number, params?: FigureUpdateParams): void;
	dispose(): void;
}

function createAnimator(assets: FigureAssets, lod: FigureLod, seed: number) {
	return new FigureAnimator(assets.lods[lod].layout, seed);
}

export function createFigure(opts: FigureOptions = {}): Figure {
	const assets = getFigureAssets();
	const seed = opts.seed ?? ((Math.random() * 0xffffffff) >>> 0);
	const initialStateForLod: FigureState = opts.state ?? 'stand';
	const lod: FigureLod = opts.lod ?? (SEATED_STATES.has(initialStateForLod) ? 'crowd' : 'hero');
	const asset = assets.lods[lod];

	// stable per-figure randomness (independent from animator noise)
	let s = seed >>> 0;
	const rand = () => {
		s = (Math.imul(s ^ (s >>> 15), 0x2c1b3c6d) + 0x9e3779b9) >>> 0;
		return (s >>> 8) / 0x1000000;
	};
	const height = opts.height ?? 1.75 * (0.94 + rand() * 0.12);
	const build = opts.build ?? 0.94 + rand() * 0.12;
	const scale = opts.scale ?? 1;

	const root = new THREE.Group();
	root.name = 'figure';

	// ---- bone hierarchy (bind pose) ----
	const layout: SkeletonLayout = asset.layout;
	const boneCount = layout.boneCount;
	const bones: THREE.Bone[] = [];
	for (let i = 0; i < boneCount; i++) {
		const bone = new THREE.Bone();
		bone.name = asset.data.boneNames[i];
		const lp = layout.restLocalPos[i];
		bone.position.set(lp[0], lp[1], lp[2]);
		const lq = layout.restLocalQuat[i];
		bone.quaternion.set(lq[0], lq[1], lq[2], lq[3]);
		bones.push(bone);
		const p = layout.parent[i];
		if (p >= 0) bones[p].add(bone);
		else root.add(bone);
	}
	root.updateMatrixWorld(true);
	const skeleton = new THREE.Skeleton(bones);

	const material = opts.color === undefined ? assets.material : assets.material.clone();
	if (opts.color !== undefined) {
		material.color.set(opts.color);
		// keep the shared fresnel rim on per-figure material clones
		material.onBeforeCompile = assets.material.onBeforeCompile;
		material.customProgramCacheKey = assets.material.customProgramCacheKey;
		material.needsUpdate = true;
	}

	const mesh = new THREE.SkinnedMesh(asset.geometry, material);
	mesh.name = 'figureBody';
	mesh.castShadow = opts.castShadow ?? false;
	mesh.receiveShadow = false;
	root.add(mesh);
	mesh.bind(skeleton);

	// ---- proportions / variation ----
	// Root scale carries only the uniform user `scale`, so the pelvis origin, feet,
	// shoulders and both hands stay centred on the seat/laptop axis. `height` must NOT
	// scale the legs (seated references have to stay exact), so height variation
	// stretches the spine chain; `build` widens only the torso bones (spine x/z) and
	// cancels the inherited x/z scale at the shoulders so the arm/hand chain keeps its
	// canonical reach — hands stay on the keyboard instead of drifting sideways.
	const heightScale = Math.max(0.7, Math.min(1.4, height / asset.data.height));
	root.scale.setScalar(scale);
	const spineIdx = layout.index.get('spine');
	if (spineIdx !== undefined) {
		const spine = bones[spineIdx];
		if (Math.abs(heightScale - 1) > 1e-4) spine.scale.set(1, heightScale, 1);
		if (Math.abs(build - 1) > 1e-4) {
			spine.scale.x *= build;
			spine.scale.z *= build;
			for (const name of ['shoulderL', 'shoulderR'] as const) {
				const si = layout.index.get(name);
				if (si === undefined) continue;
				const shoulder = bones[si];
				shoulder.position.x /= build;
				shoulder.position.z /= build;
				shoulder.scale.x /= build;
				shoulder.scale.z /= build;
			}
		}
	}

	// ---- animation ----
	const animator = createAnimator(assets, lod, seed ^ 0x9e3779b9);
	const outLocal = new Float64Array(boneCount * 4);
	const outHips = new Float64Array(3);
	const initialState: FigureState = opts.state ?? 'stand';
	animator.warpTo(initialState);

	let disposed = false;
	let currentLod: FigureLod = lod;
	let walk: { path: THREE.Vector3[]; speed: number; seg: number; t: number; resolve: () => void } | null = null;

	const figure: Figure = {
		object3D: root,
		mesh,
		skeleton,
		bones,
		height,
		seatHipsY: layout.hipsRest[1] - 0.322,
		setState(state, o) {
			if (disposed) return;
			animator.setState(state, o);
		},
		getState() {
			return animator.getState();
		},
		setLod(next) {
			if (disposed || next === currentLod) return;
			mesh.geometry = assets.lods[next].geometry;
			currentLod = next;
		},
		getLod() {
			return currentLod;
		},
		walkTo(path, speed) {
			return new Promise<void>((resolve) => {
				if (path.length < 2 || speed <= 0) {
					resolve();
					return;
				}
				walk = { path, speed, seg: 0, t: 0, resolve };
				animator.setState('walk');
			});
		},
		update(dt, _t, params) {
			if (disposed) return;
			const p: FigureUpdateParams = {
				audioLevel: params?.audioLevel,
				timeScale: params?.timeScale,
				walkCadence: params?.walkCadence,
			};
			if (walk) {
				const step = walk.speed * dt * (params?.timeScale ?? 1);
				let remain = step;
				while (remain > 0 && walk.seg < walk.path.length - 1) {
					const a = walk.path[walk.seg];
					const b = walk.path[walk.seg + 1];
					const segLen = a.distanceTo(b);
					if (segLen < 1e-6) {
						walk.seg++;
						continue;
					}
					const left = segLen - walk.t;
					if (remain < left) {
						walk.t += remain;
						remain = 0;
					} else {
						remain -= left;
						walk.seg++;
						walk.t = 0;
					}
				}
				const done = walk.seg >= walk.path.length - 1;
				const a = walk.path[Math.min(walk.seg, walk.path.length - 2)];
				const b = walk.path[Math.min(walk.seg + 1, walk.path.length - 1)];
				const segLen = Math.max(1e-6, a.distanceTo(b));
				const u = walk.t / segLen;
				root.position.set(
					a.x + (b.x - a.x) * u,
					a.y + (b.y - a.y) * u,
					a.z + (b.z - a.z) * u,
				);
				const yaw = Math.atan2(b.x - a.x, b.z - a.z);
				root.rotation.set(0, yaw, 0);
				// stride length ~0.78 m per cycle (2 steps)
				p.walkCadence = Math.max(0.7, walk.speed / 0.78);
				const resolve = walk.resolve;
				if (done) {
					walk = null;
					root.position.copy(b);
					animator.setState('stand');
					resolve();
				}
			}
			animator.write(dt, p, outLocal, outHips);
			for (let i = 0; i < boneCount; i++) {
				bones[i].quaternion.set(outLocal[i * 4], outLocal[i * 4 + 1], outLocal[i * 4 + 2], outLocal[i * 4 + 3]);
			}
			bones[0].position.set(outHips[0], outHips[1], outHips[2]);
		},
		dispose() {
			if (disposed) return;
			disposed = true;
			walk = null;
			root.removeFromParent();
			root.clear();
			skeleton.dispose();
			if (material !== assets.material) material.dispose();
		},
	};

	return figure;
}
