import * as THREE from 'three';

/**
 * world/laptop-internals — 布局(单一事实来源)。
 *
 * 尺度: 1 单位 ≈ 5mm 实物尺度。主板 60 x 36 单位(约 30cm x 18cm), 顶面 y = 0。
 * 所有元件按真实相对位置摆放(风格化放大), 供几何、贴图、飞行路径净空检查共用。
 */

/** 板面尺寸与板厚(向下) */
export const BOARD = { w: 60, d: 36, thickness: 1.4 } as const;

/** 顶盖(C 面): 入场上盖缝隙位于键盘区与转轴盖板之间 */
export const SHELL = {
	panelBottom: 9.55,
	panelTop: 10.1,
	slitZ: -13.6,
	slitHalf: 0.45,
	deckHalfW: 29.8,
	deckBackZ: -18.4,
	deckFrontZ: 18.4,
} as const;

export interface BoxObstacle {
	label: string;
	minX: number;
	maxX: number;
	minZ: number;
	maxZ: number;
	/** 顶面高度(净空检查用) */
	top: number;
}

export interface CapSpec {
	x: number;
	z: number;
	r: number;
	h: number;
	big: boolean;
}

export interface SmdSpec {
	x: number;
	z: number;
	sx: number;
	sz: number;
	h: number;
	yaw: number;
	/** true = 钽电容/电源小方块(更亮更厚) */
	bright: boolean;
}

export interface InductorSpec {
	x: number;
	z: number;
	s: number;
	h: number;
}

export interface MosfetSpec {
	x: number;
	z: number;
	sx: number;
	sz: number;
	h: number;
}

export interface FanSpec {
	x: number;
	z: number;
	r: number;
	baseH: number;
	shroudTop: number;
	bladeH: number;
	bladeR0: number;
	bladeR1: number;
	blades: number;
	hubR: number;
	/** 顶盖上进气开口半径(叶片从上方可见) */
	shroudHoleR: number;
	/** 默认转向: 1 = 顺时针(俯视), -1 = 逆时针 */
	spin: number;
}

export interface StackSpec {
	x: number;
	z: number;
	sx: number;
	sy: number;
	sz: number;
	fins: number;
}

export interface PackageSpec {
	x: number;
	z: number;
	size: number;
	top: number;
}

export interface HeatPipeSpec {
	points: THREE.Vector3[];
	radius: number;
}

export interface RouteSpec {
	points: Array<[number, number]>;
	width: number;
	seed: number;
}

export interface LaptopLayout {
	gpu: PackageSpec;
	cpu: PackageSpec;
	vram: PackageSpec[];
	fans: FanSpec[];
	stacks: StackSpec[];
	heatpipes: HeatPipeSpec[];
	caps: CapSpec[];
	inductors: InductorSpec[];
	mosfets: MosfetSpec[];
	smds: SmdSpec[];
	vias: Array<[number, number]>;
	routes: RouteSpec[];
	battery: { x: number; z: number; w: number; d: number };
	ssd: { x: number; z: number; w: number; d: number };
	dimmSlots: Array<{ x: number; z: number; w: number }>;
	connectors: Array<{ x: number; z: number; w: number; d: number; h: number }>;
	screwPoints: Array<[number, number]>;
	obstacles: BoxObstacle[];
}

export function mulberry32(seed: number): () => number {
	let a = seed >>> 0;
	return () => {
		a = (a + 0x6d2b79f5) >>> 0;
		let t = a;
		t = Math.imul(t ^ (t >>> 15), t | 1);
		t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
		return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
	};
}

const lerp = (a: number, b: number, k: number): number => a + (b - a) * k;

function rectRoute(
	a: [number, number],
	b: [number, number],
	mode: 'hv' | 'vh',
	channel: number,
): Array<[number, number]> {
	// 曼哈顿折线: hv = 先沿 x 到 channel, 再沿 z, 最后沿 x 到终点
	if (mode === 'hv') {
		return [
			[a[0], a[1]],
			[channel, a[1]],
			[channel, b[1]],
			[b[0], b[1]],
		];
	}
	return [
		[a[0], a[1]],
		[a[0], channel],
		[b[0], channel],
		[b[0], b[1]],
	];
}

/** 折线倒角: 90° 拐角切成 45° 短斜边, 视觉上更像真实布线 */
export function chamferPolyline(
	points: Array<[number, number]>,
	c = 0.55,
): Array<[number, number]> {
	if (points.length < 3) return points.map((p) => [p[0], p[1]]);
	const out: Array<[number, number]> = [points[0]];
	for (let i = 1; i < points.length - 1; i++) {
		const prev = points[i - 1];
		const cur = points[i];
		const next = points[i + 1];
		const d1 = Math.hypot(cur[0] - prev[0], cur[1] - prev[1]);
		const d2 = Math.hypot(next[0] - cur[0], next[1] - cur[1]);
		const k1 = Math.min(c, d1 * 0.45) / (d1 || 1);
		const k2 = Math.min(c, d2 * 0.45) / (d2 || 1);
		out.push([cur[0] + (prev[0] - cur[0]) * k1, cur[1] + (prev[1] - cur[1]) * k1]);
		out.push([cur[0] + (next[0] - cur[0]) * k2, cur[1] + (next[1] - cur[1]) * k2]);
	}
	out.push(points[points.length - 1]);
	return out;
}

/** 平行偏移折线(miter 连接), 用于总线多根并行走线 */
export function offsetPolyline(
	points: Array<[number, number]>,
	dist: number,
): Array<[number, number]> {
	const n = points.length;
	const normals: Array<[number, number]> = [];
	for (let i = 0; i < n - 1; i++) {
		const dx = points[i + 1][0] - points[i][0];
		const dz = points[i + 1][1] - points[i][1];
		const len = Math.hypot(dx, dz) || 1;
		// 左法线
		normals.push([-dz / len, dx / len]);
	}
	const out: Array<[number, number]> = [];
	for (let i = 0; i < n; i++) {
		const n0 = normals[Math.max(0, i - 1)];
		const n1 = normals[Math.min(normals.length - 1, i)];
		let mx = n0[0] + n1[0];
		let mz = n0[1] + n1[1];
		const ml = Math.hypot(mx, mz) || 1;
		mx /= ml;
		mz /= ml;
		const dot = mx * n0[0] + mz * n0[1];
		const scale = Math.min(2.5, 1 / Math.max(0.4, dot));
		out.push([points[i][0] + mx * dist * scale, points[i][1] + mz * dist * scale]);
	}
	return out;
}

export function buildLayout(seed = 20261217): LaptopLayout {
	const rng = mulberry32(seed);
	const caps: CapSpec[] = [];
	const inductors: InductorSpec[] = [];
	const mosfets: MosfetSpec[] = [];
	const smds: SmdSpec[] = [];
	const vias: Array<[number, number]> = [];
	const routes: RouteSpec[] = [];
	const obstacles: BoxObstacle[] = [];

	const gpu: PackageSpec = { x: -4.0, z: 2.0, size: 9.6, top: 1.42 };
	const cpu: PackageSpec = { x: 13.0, z: -3.5, size: 7.2, top: 0.97 };

	// --- 显存颗粒: 左右两列, 环绕 GPU ---
	const vram: PackageSpec[] = [];
	const vramZs = [-1.5, 1.1, 3.7, 6.3, 8.9];
	for (const z of vramZs) {
		vram.push({ x: -11.0, z, size: 2.4, top: 0.88 });
		vram.push({ x: 2.4, z, size: 2.4, top: 0.88 });
	}

	// --- 风扇(流体力涡轮)与散热鳞片 ---
	const fans: FanSpec[] = [
		{
			x: -20.5,
			z: 11.0,
			r: 4.6,
			baseH: 0.3,
			shroudTop: 2.65,
			bladeH: 2.3,
			bladeR0: 1.45,
			bladeR1: 4.3,
			blades: 11,
			hubR: 1.35,
			shroudHoleR: 4.1,
			spin: 1,
		},
		{
			x: 20.5,
			z: -10.5,
			r: 4.6,
			baseH: 0.3,
			shroudTop: 2.65,
			bladeH: 2.3,
			bladeR0: 1.45,
			bladeR1: 4.3,
			blades: 11,
			hubR: 1.35,
			shroudHoleR: 4.1,
			spin: -1,
		},
	];

	const stacks: StackSpec[] = [
		{ x: -11.9, z: 11.0, sx: 7.6, sy: 2.45, sz: 4.4, fins: 30 },
		{ x: 11.8, z: -10.5, sx: 7.6, sy: 2.45, sz: 4.4, fins: 30 },
	];

	// --- 热管: GPU/CPU → 两处散热鳞片(走线压过显存上方, 与真实机型一致) ---
	const heatpipes: HeatPipeSpec[] = [
		{
			radius: 0.25,
			points: [
				new THREE.Vector3(-5.4, 1.12, 6.3),
				new THREE.Vector3(-7.0, 1.34, 9.0),
				new THREE.Vector3(-10.2, 1.5, 10.5),
				new THREE.Vector3(-12.6, 1.56, 10.95),
				new THREE.Vector3(-14.6, 1.5, 11.0),
			],
		},
		{
			radius: 0.25,
			points: [
				new THREE.Vector3(-4.0, 1.12, -2.55),
				new THREE.Vector3(-4.6, 1.3, -5.6),
				new THREE.Vector3(-1.4, 1.42, -9.6),
				new THREE.Vector3(5.2, 1.5, -9.9),
				new THREE.Vector3(9.6, 1.5, -9.95),
				new THREE.Vector3(11.8, 1.56, -10.4),
			],
		},
		{
			radius: 0.2,
			points: [
				new THREE.Vector3(9.65, 0.95, -6.4),
				new THREE.Vector3(10.3, 1.2, -8.3),
				new THREE.Vector3(11.5, 1.5, -10.2),
				new THREE.Vector3(11.8, 1.56, -10.6),
			],
		},
	];

	// --- 电容森林 ---
	const pushCap = (x: number, z: number, r: number, h: number, big = false): void => {
		caps.push({ x, z, r, h, big });
	};

	// F_east: 显存右列与 CPU 之间的窄条(飞行走廊右侧)
	for (const x of [5.8, 7.1]) {
		for (let z = -9.0; z <= -1.1; z += 1.3) {
			if (rng() < 0.86) pushCap(x + (rng() - 0.5) * 0.12, z + (rng() - 0.5) * 0.12, lerp(0.45, 0.62, rng()), lerp(1.05, 1.45, rng()));
		}
	}
	// F_south: GPU 正前方西侧(走廊后方), 中间留出最终机位前景的空档
	for (const x of [-7.5, -6.2, -2.3, -1.0]) {
		for (const z of [-8.4, -7.1]) {
			if (rng() < 0.9) pushCap(x + (rng() - 0.5) * 0.1, z + (rng() - 0.5) * 0.1, lerp(0.5, 0.64, rng()), lerp(1.05, 1.5, rng()));
		}
	}
	// F2: 前中部大森林(DOM 卡片区下方), 中景层次
	for (let x = -5.0; x <= 7.2; x += 1.35) {
		for (let z = 9.3; z <= 14.6; z += 1.3) {
			if (rng() < 0.62) pushCap(x + (rng() - 0.5) * 0.14, z + (rng() - 0.5) * 0.14, lerp(0.45, 0.6, rng()), lerp(1.0, 1.45, rng()));
		}
	}
	// F2w: 鳞片 A 与 F2 之间的补充
	for (const x of [-7.2, -5.9, -4.6]) {
		for (let z = 9.6; z <= 13.6; z += 1.3) {
			if (rng() < 0.72) pushCap(x + (rng() - 0.5) * 0.12, z + (rng() - 0.5) * 0.12, lerp(0.42, 0.58, rng()), lerp(0.95, 1.35, rng()));
		}
	}
	// F_eastnorth: 电池仓西侧
	for (const x of [10.6, 12.0, 13.4]) {
		for (const z of [5.4, 6.8, 8.2]) {
			if (rng() < 0.8) pushCap(x + (rng() - 0.5) * 0.12, z + (rng() - 0.5) * 0.12, lerp(0.44, 0.6, rng()), lerp(1.0, 1.4, rng()));
		}
	}
	// 南侧条带(转轴前方)两排小电容
	for (let x = 0; x <= 10; x += 1.45) {
		for (const z of [-15.0, -13.7]) {
			if (rng() < 0.7) pushCap(x + (rng() - 0.5) * 0.14, z + (rng() - 0.5) * 0.14, lerp(0.42, 0.56, rng()), lerp(0.9, 1.25, rng()));
		}
	}
	// 东侧散点(电池仓以南)
	for (let i = 0; i < 10; i++) {
		pushCap(lerp(12.5, 27.5, rng()), lerp(-3.6, 3.6, rng()), lerp(0.45, 0.7, rng()), lerp(0.9, 1.35, rng()));
	}
	// 大地标电容(8 颗)
	const bigCapSpots: Array<[number, number, number, number]> = [
		[-27.2, -16.2, 1.25, 3.1],
		[-27.2, 15.6, 1.15, 2.7],
		[28.0, -16.6, 1.2, 2.9],
		[-10.8, -3.4, 1.05, 2.4],
		[9.8, 16.2, 1.05, 2.3],
		[-18.6, 1.2, 1.3, 3.2],
		[23.6, 1.8, 1.1, 2.5],
		[-16.2, -3.6, 1.0, 2.3],
	];
	for (const [x, z, r, h] of bigCapSpots) pushCap(x, z, r, h, true);

	// --- 供电级: 电感 + DrMOS + 滤波电容 ---
	const powerXs = [-16.5, -14.0, -11.5, -9.0];
	for (const x of powerXs) {
		inductors.push({ x, z: -13.3, s: 1.5, h: 1.0 });
		mosfets.push({ x, z: -12.05, sx: 0.85, sz: 0.8, h: 0.3 });
		mosfets.push({ x, z: -14.75, sx: 0.85, sz: 0.8, h: 0.3 });
	}
	for (const x of [-18.3, -15.2, -12.7, -10.2, -7.7]) {
		pushCap(x, -10.6, lerp(0.5, 0.66, rng()), lerp(1.1, 1.55, rng()));
		pushCap(x, -15.9, lerp(0.5, 0.66, rng()), lerp(1.1, 1.55, rng()));
	}

	// --- SMD 小元件矩阵 / 过孔(自由区域填充 + 元件底面剔除) ---
	const zones: Array<[number, number, number, number, number]> = [
		// [x0, x1, z0, z1, keep]
		[-25.5, -19.5, -16.4, -11.2, 0.5],
		[-6.5, 10.0, -12.6, -9.8, 0.45],
		[17.0, 28.5, -4.6, 4.6, 0.44],
		[11.0, 16.6, 0.6, 4.6, 0.38],
		[-10.0, 13.0, 15.5, 17.2, 0.5],
		[9.6, 14.6, 9.2, 14.6, 0.42],
		[-27.0, -19.0, -9.0, -5.0, 0.42],
	];
	const occupied = (x: number, z: number, pad: number): boolean => {
		if (Math.abs(x) > BOARD.w / 2 - 1.2 || Math.abs(z) > BOARD.d / 2 - 1.2) return true;
		for (const o of obstacles) {
			if (x > o.minX - pad && x < o.maxX + pad && z > o.minZ - pad && z < o.maxZ + pad) return true;
		}
		for (const c of caps) {
			if (Math.hypot(x - c.x, z - c.z) < c.r + pad) return true;
		}
		for (const ind of inductors) {
			if (Math.abs(x - ind.x) < ind.s / 2 + pad && Math.abs(z - ind.z) < ind.s / 2 + pad) return true;
		}
		for (const m of mosfets) {
			if (Math.abs(x - m.x) < m.sx / 2 + pad && Math.abs(z - m.z) < m.sz / 2 + pad) return true;
		}
		return false;
	};

	// 先把大件记入障碍底面, 供 SMD 避让(随后统一转成净空障碍)
	const footprint: Array<{ x: number; z: number; w: number; d: number }> = [
		{ x: gpu.x, z: gpu.z, w: gpu.size, d: gpu.size },
		{ x: cpu.x, z: cpu.z, w: cpu.size, d: cpu.size },
		...vram.map((v) => ({ x: v.x, z: v.z, w: v.size, d: v.size })),
		...fans.map((f) => ({ x: f.x, z: f.z, w: f.r * 2, d: f.r * 2 })),
		...stacks.map((s) => ({ x: s.x, z: s.z, w: s.sx, d: s.sz })),
	];
	for (const f of footprint) {
		obstacles.push({
			label: 'pkg',
			minX: f.x - f.w / 2,
			maxX: f.x + f.w / 2,
			minZ: f.z - f.d / 2,
			maxZ: f.z + f.d / 2,
			top: 1.5,
		});
	}

	for (const [x0, x1, z0, z1, keep] of zones) {
		for (let x = x0; x <= x1; x += 0.8) {
			for (let z = z0; z <= z1; z += 0.8) {
				const px = x + (rng() - 0.5) * 0.5;
				const pz = z + (rng() - 0.5) * 0.5;
				if (occupied(px, pz, 0.42)) continue;
				if (rng() < keep) {
					const bright = rng() < 0.07;
					const size = bright ? 0.6 : lerp(0.3, 0.52, rng());
					smds.push({
						x: px,
						z: pz,
						sx: size,
						sz: bright ? 0.6 : size * lerp(1.2, 1.9, rng()),
						h: bright ? 0.28 : lerp(0.14, 0.24, rng()),
						yaw: rng() < 0.5 ? 0 : Math.PI / 2,
						bright,
					});
				} else if (rng() < 0.3) {
					vias.push([px, pz]);
				}
			}
		}
	}
	// 额外过孔散点
	for (let i = 0; i < 160; i++) {
		const x = lerp(-28, 28, rng());
		const z = lerp(-17, 17, rng());
		if (!occupied(x, z, 0.3)) vias.push([x, z]);
	}

	// --- 关键走线(信号总线) ---
	const addBus = (
		base: Array<[number, number]>,
		count: number,
		pitch: number,
		width: number,
	): void => {
		for (let i = 0; i < count; i++) {
			const off = (i - (count - 1) / 2) * pitch;
			routes.push({
				points: offsetPolyline(chamferPolyline(base), off),
				width,
				seed: rng(),
			});
		}
	};

	// GPU 左缘 → 走廊 → 鳞片 A(4 根)
	addBus(
		rectRoute([-8.75, 0.2], [-11.6, 10.9], 'vh', -9.35),
		4,
		0.3,
		0.17,
	);
	// GPU 右缘 → CPU(3 根)
	addBus(
		rectRoute([0.85, -1.6], [9.35, -4.6], 'hv', -5.2).map(([x, z]) => [x, z]),
		3,
		0.3,
		0.17,
	);
	// 供电级 → GPU 前缘(4 根)
	addBus(
		rectRoute([-8.2, -12.6], [-4.6, -2.85], 'hv', -6.9),
		4,
		0.29,
		0.18,
	);
	// GPU 右缘 → 电池连接器(3 根)
	addBus(rectRoute([0.85, 4.6], [15.6, 3.3], 'hv', 4.4), 3, 0.29, 0.16);
	// DIMM → CPU(3 根)
	addBus(rectRoute([6.0, -15.6], [10.8, -7.4], 'hv', 10.0), 3, 0.29, 0.16);
	// GPU → SSD(4 根, 绕西侧)
	addBus(
		[
			[-6.6, -2.85],
			[-6.6, -10.4],
			[-20.0, -10.4],
			[-20.0, -6.0],
			[-27.6, -6.0],
			[-27.6, 12.0],
			[-25.0, 14.2],
		],
		4,
		0.3,
		0.16,
	);
	// CPU → 鳞片 B(3 根)
	addBus(rectRoute([10.0, -7.0], [11.6, -10.3], 'vh', -9.6), 3, 0.28, 0.16);
	// DIMM → GPU 前缘(3 根)
	addBus(rectRoute([-2.0, -15.6], [-1.4, -2.9], 'vh', -11.2), 3, 0.29, 0.16);
	// 显存右列 → 东侧(每颗一条水平数据线, 穿过显存下方)
	for (const z of vramZs) {
		routes.push({
			points: [
				[0.85, z],
				[4.35, z],
			],
			width: 0.15,
			seed: rng(),
		});
	}
	// 显存左列 → 西侧
	for (const z of vramZs) {
		routes.push({
			points: [
				[-8.75, z],
				[-12.6, z],
			],
			width: 0.15,
			seed: rng(),
		});
	}
	// 前中部森林 → 电池仓 主干(3 根)
	addBus(rectRoute([-4.0, 8.6], [15.2, 6.2], 'hv', 2.4), 3, 0.3, 0.17);
	// 电源环: 供电级 → 东侧
	addBus(rectRoute([-8.4, -12.0], [14.5, -6.0], 'hv', 1.0), 3, 0.3, 0.16);
	// SSD → GPU 侧向回线(2 根)
	addBus(rectRoute([-19.5, 13.0], [-19.0, 3.6], 'vh', 6.0), 2, 0.3, 0.15);
	// GPU 前后两条长总线(终点构图里横穿画面, 让信号脉冲在静止镜头也可见)
	addBus([[-14.5, -4.8], [-9.5, -4.8], [-6.0, -4.6], [1.5, -4.6], [5.6, -6.2]], 3, 0.32, 0.19);
	addBus([[-13.5, 7.6], [-6.0, 7.6], [-1.5, 8.0], [4.0, 8.0], [7.6, 9.4]], 3, 0.32, 0.19);
	// 风扇 A 周边地环(1 根粗)
	routes.push({ points: [[-15.2, 15.0], [-11.0, 15.6], [-2.0, 16.2]], width: 0.26, seed: rng() });
	// CPU → 鳞片 B 回线(2 根)
	addBus(rectRoute([16.2, -6.6], [14.6, -10.0], 'vh', -9.0), 2, 0.28, 0.15);

	// --- 电池仓 / SSD / 内存插槽 / 连接器 ---
	const battery = { x: 22.0, z: 10.5, w: 13.5, d: 11.0 };
	const ssd = { x: -23.0, z: 14.4, w: 11.0, d: 2.4 };
	const dimmSlots = [
		{ x: 1.0, z: -16.3, w: 15.0 },
		{ x: -14.0, z: -16.3, w: 12.0 },
	];
	const connectors = [
		{ x: 14.2, z: -13.2, w: 3.0, d: 1.2, h: 0.55 }, // 屏幕/键盘排线 ZIF
		{ x: -2.0, z: -13.4, w: 2.2, d: 1.0, h: 0.45 }, // 触控板排线
		{ x: 16.4, z: 4.35, w: 1.8, d: 1.5, h: 0.7 }, // 电池连接器
	];

	const screwPoints: Array<[number, number]> = [
		[-27.6, -15.6],
		[-27.6, 15.6],
		[27.6, -15.6],
		[27.6, 15.6],
		[-13.2, -0.6],
		[19.6, 5.9],
	];

	// --- 净空障碍(飞行路径检查用) ---
	obstacles.length = 0;
	const addObstacle = (label: string, x: number, z: number, w: number, d: number, top: number): void => {
		obstacles.push({ label, minX: x - w / 2, maxX: x + w / 2, minZ: z - d / 2, maxZ: z + d / 2, top });
	};
	addObstacle('gpu', gpu.x, gpu.z, gpu.size, gpu.size, gpu.top);
	addObstacle('cpu', cpu.x, cpu.z, cpu.size, cpu.size, cpu.top);
	for (const v of vram) addObstacle('vram', v.x, v.z, v.size, v.size, v.top);
	for (const f of fans) addObstacle('fan', f.x, f.z, f.r * 2, f.r * 2, f.shroudTop);
	for (const s of stacks) addObstacle('stack', s.x, s.z, s.sx, s.sz, 0.4 + s.sy);
	addObstacle('battery', battery.x, battery.z, battery.w, battery.d, 1.6);
	addObstacle('ssd', ssd.x, ssd.z, ssd.w, ssd.d, 0.9);
	addObstacle('dimm0', dimmSlots[0].x, dimmSlots[0].z, dimmSlots[0].w, 1.2, 1.2);
	addObstacle('dimm1', dimmSlots[1].x, dimmSlots[1].z, dimmSlots[1].w, 1.2, 1.2);
	for (const ind of inductors) addObstacle('inductor', ind.x, ind.z, ind.s, ind.s, ind.h);
	for (const c of caps) addObstacle('cap', c.x, c.z, c.r * 2, c.r * 2, c.h);
	for (const c of connectors) addObstacle('connector', c.x, c.z, c.w, c.d, c.h);

	return {
		gpu,
		cpu,
		vram,
		fans,
		stacks,
		heatpipes,
		caps,
		inductors,
		mosfets,
		smds,
		vias,
		routes,
		battery,
		ssd,
		dimmSlots,
		connectors,
		screwPoints,
		obstacles,
	};
}
