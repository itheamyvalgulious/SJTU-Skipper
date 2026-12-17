import * as THREE from 'three';
import type { FigureInstance, FigureStateName, SeatAnchor, TimelapseOptions } from './types';

export interface TimelapseDeps {
	seats: SeatAnchor[];
	getExitPath(seat: SeatAnchor): THREE.CatmullRomCurve3;
	getEnterPath(seat: SeatAnchor): THREE.CatmullRomCurve3;
}

interface Walker {
	seat: SeatAnchor;
	figure: FigureInstance;
	exit: THREE.CatmullRomCurve3;
	enter: THREE.CatmullRomCurve3;
	jitterOut: number;
	jitterIn: number;
	seatedState: FigureStateName;
	basePos: THREE.Vector3;
	baseYaw: number;
}

interface ResolvedOptions {
	cycles: number;
	startCycleDuration: number;
	endCycleDuration: number;
	phaseJitter: number;
}

const DEFAULTS: ResolvedOptions = {
	cycles: 5,
	startCycleDuration: 1.5,
	endCycleDuration: 0.42,
	phaseJitter: 0.1,
};

/** 单圈的阶段划分(归一化进度) */
// 出场最晚 0.08 + 0.33 = 0.41 < EXIT_END；进场最晚 0.47 + 0.08 + 0.33 = 0.88 < ENTER_END。
// 这样每圈末尾(含最后一圈)所有学生已沿进场路径自然走到座位并坐好，结束时无需瞬移归位。
const EXIT_END = 0.46;
const HIDDEN_END = 0.47;
const ENTER_END = 0.9;
const MOVE_SPAN = 0.33;
/** 相位抖动的硬上限：必须给进场收尾留出足够时间，避免圈末被截断瞬移 */
const MAX_JITTER = 0.08;

function mulberry32(seed: number): () => number {
	let a = seed >>> 0;
	return () => {
		a = (a + 0x6d2b79f5) >>> 0;
		let t = a;
		t = Math.imul(t ^ (t >>> 15), t | 1);
		t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
		return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
	};
}

const _pos = new THREE.Vector3();
const _tan = new THREE.Vector3();

function lerpAngle(a: number, b: number, t: number): number {
	const d = Math.atan2(Math.sin(b - a), Math.cos(b - a));
	return a + d * t;
}

function smoothstep01(x: number): number {
	const t = Math.min(1, Math.max(0, x));
	return t * t * (3 - 2 * t);
}

/**
 * 时间流逝走位: 所有在座学生(含主角)沿「座位 → 过道 → 门」自然走出再走进, 每圈加速。
 * 最后一圈所有人物沿进场路径走回并落座, 结束时不再瞬移归位。
 * 播放期间由本模块驱动 figure.object3D 的位置/朝向; stop() 强制中断时瞬时归位。
 */
export class Timelapse {
	playing = false;
	cycle = 0;
	private walkers: Walker[] = [];
	private elapsed = 0;
	private cycleIndex = 0;
	private cycleDur = 1;
	private opts: ResolvedOptions = DEFAULTS;
	private callbacks: TimelapseOptions = {};

	constructor(private readonly deps: TimelapseDeps) {}

	get walkerCount(): number {
		return this.walkers.length;
	}

	private buildWalkers(): Walker[] {
		const rand = mulberry32(0x7a11ce);
		const out: Walker[] = [];
		const jitter = Math.min(Math.max(0, this.opts.phaseJitter), MAX_JITTER);
		for (const seat of this.deps.seats) {
			if (!seat.occupant) continue;
			const fig = seat.occupant;
			const basePos = fig.object3D.position.clone();
			out.push({
				seat,
				figure: fig,
				exit: this.deps.getExitPath(seat),
				enter: this.deps.getEnterPath(seat),
				jitterOut: rand() * jitter,
				jitterIn: rand() * jitter,
				seatedState: seat.state && seat.state !== 'walk' ? seat.state : 'sit',
				basePos,
				baseYaw: fig.object3D.rotation.y,
			});
		}
		return out;
	}

	private cycleDuration(index: number): number {
		const { cycles, startCycleDuration, endCycleDuration } = this.opts;
		if (cycles <= 1) return endCycleDuration;
		const ratio = Math.pow(endCycleDuration / startCycleDuration, 1 / (cycles - 1));
		return startCycleDuration * Math.pow(ratio, index);
	}

	play(options: TimelapseOptions = {}): void {
		this.callbacks = options;
		this.opts = {
			cycles: options.cycles ?? DEFAULTS.cycles,
			startCycleDuration: options.startCycleDuration ?? DEFAULTS.startCycleDuration,
			endCycleDuration: options.endCycleDuration ?? DEFAULTS.endCycleDuration,
			phaseJitter: options.phaseJitter ?? DEFAULTS.phaseJitter,
		};
		this.walkers = this.buildWalkers();
		this.elapsed = 0;
		this.cycleIndex = 0;
		this.cycle = 0;
		this.cycleDur = this.cycleDuration(0);
		this.playing = true;
		this.callbacks.onCycle?.(0, this.opts.cycles);
		this.apply(0);
		this.callbacks.onProgress?.(0, 0, this.opts.cycles);
	}

	stop(): void {
		if (!this.playing && this.walkers.length === 0) return;
		this.playing = false;
		this.restoreAll();
	}

	update(dt: number): void {
		if (!this.playing) return;
		this.elapsed += dt;
		let p = this.elapsed / this.cycleDur;
		while (p >= 1) {
			this.elapsed -= this.cycleDur;
			this.cycleIndex++;
			if (this.cycleIndex >= this.opts.cycles) {
				this.playing = false;
				// 末圈末尾 walkers 已经全部走回座位并落座；这里只做幂等的最终确认，
				// 不再把仍在路上的学生瞬移回座位。
				this.apply(1);
				this.callbacks.onProgress?.(1, this.opts.cycles - 1, this.opts.cycles);
				this.walkers = [];
				this.callbacks.onDone?.();
				return;
			}
			this.cycle = this.cycleIndex;
			this.cycleDur = this.cycleDuration(this.cycleIndex);
			this.callbacks.onCycle?.(this.cycleIndex, this.opts.cycles);
			p = this.elapsed / Math.max(1e-4, this.cycleDur);
		}
		this.apply(p);
		this.callbacks.onProgress?.(p, this.cycleIndex, this.opts.cycles);
	}

	private restoreAll(): void {
		for (const w of this.walkers) {
			w.figure.object3D.visible = true;
			w.figure.object3D.position.copy(w.basePos);
			w.figure.object3D.rotation.set(0, w.baseYaw, 0);
			w.figure.setState?.(w.seatedState);
			w.seat.state = w.seatedState;
		}
		this.walkers = [];
	}

	private applySeatPose(w: Walker): void {
		w.figure.object3D.visible = true;
		w.figure.object3D.position.copy(w.basePos);
		w.figure.object3D.rotation.set(0, w.baseYaw, 0);
	}

	private applyWalk(w: Walker, curve: THREE.CatmullRomCurve3, u: number, yawBlend: 'in' | 'out' | null = null): void {
		w.figure.object3D.visible = true;
		curve.getPointAt(Math.min(1, Math.max(0, u)), _pos);
		w.figure.object3D.position.copy(_pos);
		curve.getTangentAt(Math.min(0.999, Math.max(0.001, u)), _tan);
		if (_tan.lengthSq() > 1e-6) {
			let yaw = Math.atan2(_tan.x, _tan.z);
			// 起步/落座前平滑转回座位朝向，避免 root.rotation 在座位处硬跳。
			if (yawBlend === 'out' && u < 0.16) {
				const t = smoothstep01(u / 0.16);
				yaw = lerpAngle(w.baseYaw, yaw, t);
			} else if (yawBlend === 'in' && u > 0.84) {
				const t = smoothstep01((u - 0.84) / 0.16);
				yaw = lerpAngle(yaw, w.baseYaw, t);
			}
			w.figure.object3D.rotation.set(0, yaw, 0);
		}
		w.figure.setState?.('walk');
	}

	private hide(w: Walker): void {
		w.figure.object3D.visible = false;
	}

	private apply(p: number): void {
		for (const w of this.walkers) {
			if (p < EXIT_END) {
				const u = (p - w.jitterOut) / MOVE_SPAN;
				if (u <= 0) {
					this.applySeatPose(w);
					w.figure.setState?.(w.seatedState);
				} else if (u >= 1) {
					this.hide(w);
				} else {
					this.applyWalk(w, w.exit, u, 'out');
				}
			} else if (p < HIDDEN_END) {
				this.hide(w);
			} else if (p < ENTER_END) {
				const u = (p - HIDDEN_END - w.jitterIn) / MOVE_SPAN;
				if (u <= 0) {
					this.hide(w);
				} else if (u >= 1) {
					this.applySeatPose(w);
					w.figure.setState?.(w.seatedState);
				} else {
					this.applyWalk(w, w.enter, u, 'in');
				}
			} else {
				this.applySeatPose(w);
				w.figure.setState?.(w.seatedState);
			}
		}
	}
}
