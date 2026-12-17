import * as THREE from 'three';
import type { BoxObstacle } from './layout';

/**
 * 飞行镜头: 从顶盖缝隙俯冲进入 → 低空掠过电容森林与走线 → 经过转动的风扇 → 停在 GPU 前。
 *
 * - 位置: CatmullRomCurve3 (centripetal), 控制点间距决定速度节奏(入场快、收尾缓);
 * - 朝向: 由"方位角/俯仰角关键帧"插值(单调三次 Hermite, C1 连续), 避免 lookAt 曲线的甩头尖峰;
 * - 时间映射: setFlyProgress 接受归一化时间 p∈[0,1], 内部做 ease-out(u = 1-(1-p)^1.55),
 *   入场俯冲速度最快, 收尾自然减速停稳。
 */

const NODE_POS: Array<[number, number, number]> = [
	[15.0, 18.5, -23.0], // 顶盖上方
	[9.4, 15.2, -17.8],
	[7.8, 12.9, -15.3], // 缝隙正上方
	[7.0, 8.4, -12.9], // 穿过缝隙, 机内
	[6.0, 4.4, -10.9],
	[5.0, 2.1, -8.1],
	[4.5, 1.34, -6.2], // 走廊入口(显存右列与电容森林之间)
	[4.5, 1.26, -4.0],
	[4.45, 1.26, -1.4], // 低空掠过
	[3.6, 1.7, 2.3],
	[1.2, 2.15, 6.0],
	[-1.0, 2.4, 8.1],
	[-3.6, 2.7, 10.4],
	[-5.3, 2.85, 11.7],
	[-7.0, 3.3, 13.0],
	[-9.2, 3.4, 14.1],
	[-11.4, 3.45, 15.2],
	[-16.4, 3.35, 15.9],
	[-21.6, 3.35, 16.6], // 掠过风扇 A 上空
	[-24.4, 4.2, 14.6],
	[-26.6, 3.6, 9.2],
	[-27.2, 3.0, 4.6],
	[-26.0, 2.75, 0.6],
	[-23.0, 2.7, -1.6],
	[-19.4, 2.62, -2.2],
	[-16.2, 2.55, -1.7],
	[-13.8, 2.5, -2.2], // 终点: GPU 左前方构图
];

/** 方位角(atan2(dx,dz), 0=+z / 90°=+x)与俯仰角关键帧, u 为曲线参数 */
const DIR_KEYS: Array<[number, number, number]> = [
	[0.0, -33.0, -42.0],
	[0.05, -22.0, -56.0],
	[0.1, -12.0, -50.0],
	[0.15, -6.0, -30.0],
	[0.21, -2.0, -12.0],
	[0.3, 2.0, -8.0],
	[0.38, -12.0, -7.0],
	[0.44, -30.0, -8.0],
	[0.48, -50.0, -9.0],
	[0.52, -72.0, -11.0],
	[0.56, -92.0, -18.0],
	[0.6, -108.0, -22.0],
	[0.65, -128.0, -24.0],
	[0.7, -148.0, -18.0],
	[0.75, -172.0, -13.0],
	[0.8, -200.0, -10.0],
	[0.86, -235.0, -8.0],
	[0.92, -268.0, -7.0],
	[0.97, -295.0, -3.0],
	[1.0, -310.0, -1.5],
];

/** 单调三次 Hermite (PCHIP) 插值: C1 连续且无过冲 */
function pchip(xs: number[], ys: number[], x: number): number {
	const n = xs.length;
	if (x <= xs[0]) return ys[0];
	if (x >= xs[n - 1]) return ys[n - 1];
	let i = 0;
	while (i < n - 2 && xs[i + 1] < x) i++;
	const h = xs[i + 1] - xs[i];
	const t = (x - xs[i]) / h;
	// 端点斜率(用相邻差商代替), 内部用 Fritsch-Carlson 限幅
	const d: number[] = [];
	for (let k = 0; k < n - 1; k++) d.push((ys[k + 1] - ys[k]) / (xs[k + 1] - xs[k]));
	const m: number[] = [];
	for (let k = 0; k < n; k++) {
		if (k === 0) m.push(d[0]);
		else if (k === n - 1) m.push(d[n - 2]);
		else {
			const d0 = d[k - 1];
			const d1 = d[k];
			if (d0 * d1 <= 0) m.push(0);
			else {
				const w0 = 2 * (xs[k + 1] - xs[k]) + (xs[k] - xs[k - 1]);
				const w1 = (xs[k + 1] - xs[k]) + 2 * (xs[k] - xs[k - 1]);
				m.push((w0 + w1) / (w0 / d0 + w1 / d1));
			}
		}
	}
	const h00 = 2 * t * t * t - 3 * t * t + 1;
	const h10 = t * t * t - 2 * t * t + t;
	const h01 = -2 * t * t * t + 3 * t * t;
	const h11 = t * t * t - t * t;
	return h00 * ys[i] + h10 * h * m[i] + h01 * ys[i + 1] + h11 * h * m[i + 1];
}

const KEY_U = DIR_KEYS.map((k) => k[0]);
const KEY_AZ = DIR_KEYS.map((k) => k[1]);
const KEY_PITCH = DIR_KEYS.map((k) => k[2]);

function dirAt(u: number, out: THREE.Vector3): THREE.Vector3 {
	const az = (pchip(KEY_U, KEY_AZ, u) * Math.PI) / 180;
	const pitch = (pchip(KEY_U, KEY_PITCH, u) * Math.PI) / 180;
	const cp = Math.cos(pitch);
	out.set(Math.sin(az) * cp, Math.sin(pitch), Math.cos(az) * cp);
	return out;
}

export interface FlyPathData {
	/** 位置曲线(centripetal CatmullRom) */
	position: THREE.CatmullRomCurve3;
	/** lookAt 目标曲线(由朝向关键帧采样得到) */
	target: THREE.CatmullRomCurve3;
	/** 默认时长(秒) */
	duration: number;
	/** 终点机位(供 DOM 叠层对齐) */
	endPose: { position: THREE.Vector3; target: THREE.Vector3; fov: number };
}

export function createFlyPathData(baseFov = 45): FlyPathData {
	const position = new THREE.CatmullRomCurve3(
		NODE_POS.map(([x, y, z]) => new THREE.Vector3(x, y, z)),
		false,
		'centripetal',
	);
	// 朝向 → 目标点曲线(采样后仍为平滑曲线, 参数 u 与位置曲线一致)
	const samples = 160;
	const targetPoints: THREE.Vector3[] = [];
	const pos = new THREE.Vector3();
	const dir = new THREE.Vector3();
	for (let i = 0; i <= samples; i++) {
		const u = i / samples;
		position.getPoint(u, pos);
		dirAt(u, dir);
		targetPoints.push(pos.clone().addScaledVector(dir, 22));
	}
	const target = new THREE.CatmullRomCurve3(targetPoints, false, 'centripetal');
	position.getPoint(1, pos);
	const endTarget = pos.clone().addScaledVector(dirAt(1, dir), 22);
	return {
		position,
		target,
		duration: 3.9,
		endPose: { position: pos.clone(), target: endTarget, fov: baseFov },
	};
}

/** 归一化时间 → 曲线参数(快入场、缓收尾) */
export function flyTimeWarp(p: number): number {
	const q = Math.max(0, Math.min(1, p));
	return 1 - Math.pow(1 - q, 1.55);
}

export interface FlyPlayOptions {
	duration?: number;
	onDone?: () => void;
	/** 是否叠加轻微手持抖动(入场段), 默认 true */
	shake?: boolean;
}

/** 播放状态机(由 update(dt) 推进) */
export class FlyPlayer {
	readonly path: FlyPathData;
	private active = false;
	private t = 0;
	private duration: number;
	private onDone: (() => void) | null = null;
	private camera: THREE.PerspectiveCamera | null = null;
	private baseFov = 45;
	private shake = true;

	constructor(path: FlyPathData) {
		this.path = path;
		this.duration = path.duration;
	}

	get playing(): boolean {
		return this.active;
	}

	/** 设置镜头位置/朝向(供外部 timeline 驱动); p 为归一化时间 */
	setProgress(cam: THREE.PerspectiveCamera, p: number): void {
		const q = Math.max(0, Math.min(1, p));
		const u = flyTimeWarp(q);
		const pos = this.path.position.getPoint(u);
		const tgt = this.path.target.getPoint(u);
		// 入场段的轻微手持抖动(以 p 为函数的确定性扰动, 方便截图复现)
		if (this.shake) {
			const env = Math.exp(-Math.pow((q - 0.09) / 0.1, 2)) * 0.06 + Math.exp(-Math.pow((q - 0.22) / 0.08, 2)) * 0.025;
			pos.x += Math.sin(q * 97.0) * env;
			pos.y += Math.sin(q * 131.0 + 1.7) * env;
			pos.z += Math.cos(q * 83.0 + 0.4) * env;
		}
		cam.position.copy(pos);
		cam.up.set(0, 1, 0);
		cam.lookAt(tgt);
	}

	/** 播放 3~4 秒飞行(内部用 update(dt) 推进) */
	play(cam: THREE.PerspectiveCamera, opts: FlyPlayOptions = {}): void {
		this.active = true;
		this.t = 0;
		this.duration = Math.max(0.2, opts.duration ?? this.path.duration);
		this.onDone = opts.onDone ?? null;
		this.camera = cam;
		this.baseFov = cam.fov;
		this.shake = opts.shake ?? true;
		this.setProgress(cam, 0);
	}

	/** 直接落到终点构图 */
	stop(cam: THREE.PerspectiveCamera | null = this.camera): void {
		this.active = false;
		this.onDone = null;
		if (cam) {
			this.setProgress(cam, 1);
			cam.fov = this.baseFov;
			cam.updateProjectionMatrix();
		}
	}

	update(dt: number): void {
		if (!this.active || !this.camera) return;
		// 防止卡顿/切标签页造成的大 dt 让镜头瞬移
		this.t += Math.min(dt, 0.1);
		const p = Math.min(1, this.t / this.duration);
		this.setProgress(this.camera, p);
		// 速度感: 中段轻微拉大 fov, 收尾回正
		const bell = Math.sin(Math.PI * Math.pow(Math.max(0, Math.min(1, (p - 0.03) / 0.8)), 1.15));
		this.camera.fov = this.baseFov + 5.5 * bell;
		this.camera.updateProjectionMatrix();
		if (p >= 1) {
			this.active = false;
			this.camera.fov = this.baseFov;
			this.camera.updateProjectionMatrix();
			const cb = this.onDone;
			this.onDone = null;
			if (cb) cb();
		}
	}
}

/** 路径净空诊断(调试用): 返回最小间距及其位置 */
export function sampleClearance(
	path: FlyPathData,
	obstacles: BoxObstacle[],
	samples = 900,
): { minClearance: number; at: number; label: string; position: THREE.Vector3 } {
	let min = { minClearance: Infinity, at: 0, label: '', position: new THREE.Vector3() };
	for (let i = 0; i <= samples; i++) {
		const p = i / samples;
		const pos = path.position.getPoint(flyTimeWarp(p));
		for (const o of obstacles) {
			const dx = Math.max(o.minX - pos.x, 0, pos.x - o.maxX);
			const dz = Math.max(o.minZ - pos.z, 0, pos.z - o.maxZ);
			const dy = Math.max(0, pos.y - o.top);
			const d = Math.sqrt(dx * dx + dy * dy + dz * dz);
			if (d < min.minClearance) {
				min = { minClearance: d, at: p, label: o.label, position: pos.clone() };
			}
		}
	}
	return min;
}
