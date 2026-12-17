import * as THREE from 'three';
import { buildBoard } from './board';
import { buildChips } from './chips';
import { buildCooling, updateFans, type CoolingParts } from './cooling';
import { buildDust } from './dust';
import { createFlyPathData, FlyPlayer, sampleClearance, type FlyPathData, type FlyPlayOptions } from './fly';
import { buildLayout, type LaptopLayout } from './layout';
import { createMaterials, PALETTE, type LaptopMaterials } from './materials';
import { buildParts } from './parts';
import { buildShell } from './shell';

export type { FlyPathData, FlyPlayOptions } from './fly';
export type { LaptopLayout } from './layout';

/**
 * world/laptop-internals — 笔记本内部世界(主板城市)。
 *
 * ```ts
 * const laptop = createLaptopInternals();
 * stage 切到 laptop.scene(自带雾/环境/光照), 或把 laptop.object3D 挂进自己的场景;
 * // 每帧
 * laptop.update(dt, t, { gpuLoad });
 * // 飞行镜头(3~4 秒)
 * laptop.playFly(camera, { duration: 3.9, onDone: () => {} });
 * // 或由外部 timeline 驱动进度
 * laptop.setFlyProgress(camera, p);
 * ```
 *
 * 尺度: 主板 60 x 36 单位(1 单位 ≈ 5mm), 顶面 y=0, 顶盖内表面 y≈9.55。
 */
export interface LaptopInternals {
	/** 根节点(含全部内容与光照; 挂到别的场景时请自行复制雾/背景/环境) */
	object3D: THREE.Group;
	/** 独立场景(含雾、环境贴图与环绕光照), 建议直接交给 stage 渲染 */
	scene: THREE.Scene;
	/** 把相机放到飞行路径的归一化时间 p∈[0,1] 处(含时间缓动) */
	setFlyProgress(camera: THREE.PerspectiveCamera, p: number): void;
	/** 取飞行路径(位置曲线 / 朝向曲线 / 终点机位), 供外部 timeline 使用 */
	getFlyPath(): FlyPathData;
	/** 播放一次飞行镜头(内部由 update(dt) 推进) */
	playFly(camera: THREE.PerspectiveCamera, options?: FlyPlayOptions): void;
	/** GPU 负载 0..1: 风扇加速、信号脉冲变密、GPU 发光增强(内部平滑过渡) */
	setGpuLoad(x: number): void;
	/** 显示/隐藏顶盖(首帧入场用; 也会影响净空诊断以外的取景) */
	setShellVisible(visible: boolean): void;
	update(dt: number, t: number, params?: { gpuLoad?: number }): void;
	dispose(): void;
	/** 调试信息(布局 / 净空诊断), 不参与演示逻辑 */
	readonly __debug: {
		layout: LaptopLayout;
		path: FlyPathData;
		sampleClearance(): { minClearance: number; at: number; label: string; position: THREE.Vector3 };
		setShellVisible(visible: boolean): void;
	};
}

export interface CreateLaptopInternalsOptions {
	seed?: number;
	/** 环境贴图强度(默认 0.75) */
	envIntensity?: number;
}

const FAN_RPM_IDLE = 430;
const FAN_RPM_LOAD = 4300;

export function createLaptopInternals(options: CreateLaptopInternalsOptions = {}): LaptopInternals {
	const layout = buildLayout(options.seed ?? 20261217);
	const mats: LaptopMaterials = createMaterials(layout);
	if (options.envIntensity !== undefined) {
		// 统一调整环境反射强度
		const visited = new Set<THREE.Material>();
		const stack: THREE.Material[] = Object.values(mats) as THREE.Material[];
		while (stack.length > 0) {
			const m = stack.pop() as THREE.Material;
			if (!m || visited.has(m)) continue;
			visited.add(m);
			if ('envMapIntensity' in m) {
				(m as THREE.MeshStandardMaterial).envMapIntensity = options.envIntensity;
			}
		}
	}

	// --- 场景 / 雾 / 环境 ---
	const scene = new THREE.Scene();
	scene.background = new THREE.Color(0x070a0d);
	scene.fog = new THREE.FogExp2(PALETTE.fog, 0.0115);
	scene.environment = mats.env;

	const root = new THREE.Group();
	root.name = 'laptop-internals';
	scene.add(root);

	// --- 光照(冷色工业; 全场景不开阴影) ---
	const hemi = new THREE.HemisphereLight(0x9fb4cc, 0x05070a, 0.92);
	root.add(hemi);
	const key = new THREE.DirectionalLight(0xd7e4ff, 4.0);
	key.position.set(24, 30, 16);
	root.add(key);
	const rim = new THREE.DirectionalLight(0x7c90ac, 1.2);
	rim.position.set(-26, 14, -18);
	root.add(rim);
	const downlight = new THREE.DirectionalLight(0xcfe0f5, 1.9);
	downlight.position.set(4, 40, -10);
	root.add(downlight);
	// 从使用者方向补一层很弱的冷光, 抬一点暗面
	const frontFill = new THREE.DirectionalLight(0x93a7bd, 0.78);
	frontFill.position.set(6, 6, 40);
	root.add(frontFill);
	// 风扇低位补光(让叶片在暗场里可读)
	for (const fan of layout.fans) {
		const fanLight = new THREE.PointLight(0x8fa8c4, 1.05, 12, 2);
		fanLight.position.set(fan.x, 3.4, fan.z);
		root.add(fanLight);
	}
	// GPU 蓝色辉光(随负载增强)
	const glowA = new THREE.PointLight(PALETTE.accentBright, 3.6, 24, 2);
	glowA.position.set(layout.gpu.x, 2.1, layout.gpu.z);
	root.add(glowA);
	const glowB = new THREE.PointLight(PALETTE.accentGlow, 2.0, 15, 2);
	glowB.position.set(layout.gpu.x + 2.2, 1.4, layout.gpu.z - 2.0);
	root.add(glowB);

	// --- 内容 ---
	root.add(buildBoard(layout, mats));
	root.add(buildChips(layout, mats));
	root.add(buildParts(layout, mats));
	const cooling: CoolingParts = buildCooling(layout, mats);
	root.add(cooling.group);
	const shell = buildShell(mats);
	root.add(shell.group);
	const dust = buildDust(mats);
	root.add(dust);

	// --- 镜头 ---
	const path = createFlyPathData();
	const player = new FlyPlayer(path);

	// --- 负载状态 ---
	let loadTarget = 0;
	let load = 0;

	const applyLoad = (k: number): void => {
		const traceMat = mats.trace;
		traceMat.uniforms.uIntensity.value = 0.85 + 1.15 * k;
		traceMat.uniforms.uDensity.value = 1.0 + 1.7 * k;
		traceMat.uniforms.uSpeed.value = 0.9 + 1.1 * k;
		mats.gpuDecal.opacity = 0.6 + 0.6 * k;
		mats.gpuRim.opacity = 0.16 + 0.34 * k;
		const g = 0.85 + 0.55 * k;
		mats.gpuDecal.color.setRGB(g, g, g);
		glowA.intensity = 3.6 + 11.0 * k;
		glowB.intensity = 2.0 + 5.0 * k;
		mats.dust.uniforms.uOpacity.value = 0.2 + 0.14 * k;
	};

	applyLoad(0);

	let disposed = false;
	const geometries = new Set<THREE.BufferGeometry>();

	const setGpuLoad = (x: number): void => {
		loadTarget = Math.max(0, Math.min(1, x));
	};

	return {
		object3D: root,
		scene,
		setFlyProgress(camera: THREE.PerspectiveCamera, p: number): void {
			player.setProgress(camera, p);
		},
		getFlyPath(): FlyPathData {
			return path;
		},
		playFly(camera: THREE.PerspectiveCamera, playOptions: FlyPlayOptions = {}): void {
			player.play(camera, playOptions);
		},
		setGpuLoad,
		setShellVisible(visible: boolean): void {
			shell.setVisible(visible);
		},
		update(dt: number, t: number, params?: { gpuLoad?: number }): void {
			if (disposed) return;
			if (params && typeof params.gpuLoad === 'number') setGpuLoad(params.gpuLoad);
			load += (loadTarget - load) * Math.min(1, dt * 2.4);
			applyLoad(load);
			mats.trace.uniforms.uTime.value = t;
			mats.dust.uniforms.uTime.value = t;
			const rpm = FAN_RPM_IDLE + (FAN_RPM_LOAD - FAN_RPM_IDLE) * load;
			updateFans(cooling.fans, dt, rpm, load);
			player.update(dt);
		},
		dispose(): void {
			if (disposed) return;
			disposed = true;
			root.traverse((obj) => {
				const mesh = obj as THREE.Mesh;
				if (mesh.isMesh || (obj as THREE.Points).isPoints) {
					const geo = (mesh.geometry ?? (obj as unknown as THREE.Points).geometry) as THREE.BufferGeometry | undefined;
					if (geo) geometries.add(geo);
				}
			});
			for (const geo of geometries) geo.dispose();
			geometries.clear();
			root.clear();
			scene.remove(root);
			scene.environment = null;
			mats.dispose();
		},
		__debug: {
			layout,
			path,
			sampleClearance(): { minClearance: number; at: number; label: string; position: THREE.Vector3 } {
				return sampleClearance(path, layout.obstacles);
			},
			setShellVisible(visible: boolean): void {
				shell.setVisible(visible);
			},
		},
	};
}
