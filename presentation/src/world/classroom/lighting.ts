import * as THREE from 'three';
import type { ClassroomMaterials } from './materials';

interface TodKey {
	t: number;
	/** 主光方向(从太阳指向场景的单位向量) */
	sun: [number, number, number];
	sunColor: number;
	sunIntensity: number;
	hemiSky: number;
	hemiGround: number;
	hemiIntensity: number;
	/** 室内补光(夜晚天花灯亮起) */
	fill: number;
	sky: number;
	glass: number;
	glassEmissive: number;
	lamps: number;
	godRay: number;
	fogColor: number;
	fogNear: number;
	fogFar: number;
	exposureHint: number;
	/** 环境贴图强度倍率(0 = 完全关闭 IBL) */
	envScale: number;
	/** 天花灯地面光池 */
	pool: number;
	/** 侧窗光斑(右窗=白天 / 左窗=傍晚) */
	sunRight: number;
	sunLeft: number;
	/** 屏幕在桌面上的反光 */
	spill: number;
	/** 幕布光晕 */
	halo: number;
}

const KEYS: TodKey[] = [
	{
		// 清晨
		t: 0,
		sun: [0.82, 0.22, -0.42],
		sunColor: 0xd8e4f2,
		sunIntensity: 1.0,
		hemiSky: 0xd2dfec,
		hemiGround: 0xb0b8c0,
		hemiIntensity: 0.72,
		fill: 0.16,
		sky: 0xeaf2fa,
		glass: 0.2,
		glassEmissive: 0.12,
		lamps: 0.18,
		godRay: 0.1,
		fogColor: 0xd4dee8,
		fogNear: 10,
		fogFar: 50,
		exposureHint: 1.0,
		envScale: 0.9,
		pool: 0.16,
		sunRight: 0.62,
		sunLeft: 0,
		spill: 0.07,
		halo: 0.1,
	},
	{
		// 白天
		t: 0.25,
		sun: [0.72, 0.5, -0.48],
		sunColor: 0xf5f9fd,
		sunIntensity: 1.78,
		hemiSky: 0xdee8f3,
		hemiGround: 0xc4ccd4,
		hemiIntensity: 0.74,
		fill: 0.16,
		sky: 0xf8fbff,
		glass: 0.12,
		glassEmissive: 0.06,
		lamps: 0.0,
		godRay: 0.14,
		fogColor: 0xdde6ef,
		fogNear: 11,
		fogFar: 56,
		exposureHint: 1.0,
		envScale: 0.95,
		pool: 0,
		sunRight: 1.0,
		sunLeft: 0,
		spill: 0.07,
		halo: 0.12,
	},
	{
		// 傍晚
		t: 0.5,
		sun: [-0.85, 0.2, -0.35],
		sunColor: 0xecd0b4,
		sunIntensity: 0.62,
		hemiSky: 0xaebbcc,
		hemiGround: 0x838b93,
		hemiIntensity: 0.62,
		fill: 0.32,
		sky: 0xdae1e9,
		glass: 0.22,
		glassEmissive: 0.1,
		lamps: 0.45,
		godRay: 0.06,
		fogColor: 0xacb6c1,
		fogNear: 8,
		fogFar: 38,
		exposureHint: 1.02,
		envScale: 0.55,
		pool: 0.4,
		sunRight: 0.26,
		sunLeft: 0.6,
		spill: 0.1,
		halo: 0.1,
	},
	{
		// 夜幕(tod 0.62 起就进入深色, 因为演示的 timelapse 只走到 0.68)
		t: 0.62,
		sun: [-0.4, 0.6, 0.2],
		sunColor: 0x8ea4c4,
		sunIntensity: 0.1,
		hemiSky: 0x2b3646,
		hemiGround: 0x181d23,
		hemiIntensity: 0.2,
		fill: 0.34,
		sky: 0x0b1119,
		glass: 0.4,
		glassEmissive: 0.03,
		lamps: 0.85,
		godRay: 0,
		fogColor: 0x121820,
		fogNear: 5.5,
		fogFar: 24,
		exposureHint: 0.98,
		envScale: 0.05,
		pool: 0.8,
		sunRight: 0,
		sunLeft: 0,
		spill: 0.16,
		halo: 0.07,
	},
	{
		// 夜晚(亮灯)
		t: 0.7,
		sun: [-0.4, 0.6, 0.2],
		sunColor: 0x8ea4c4,
		sunIntensity: 0.04,
		hemiSky: 0x1f2937,
		hemiGround: 0x14181d,
		hemiIntensity: 0.1,
		fill: 0.4,
		sky: 0x080d14,
		glass: 0.46,
		glassEmissive: 0.02,
		lamps: 1.0,
		godRay: 0,
		fogColor: 0x0b0f15,
		fogNear: 5,
		fogFar: 22,
		exposureHint: 0.97,
		envScale: 0.035,
		pool: 1.0,
		sunRight: 0,
		sunLeft: 0,
		spill: 0.17,
		halo: 0.06,
	},
	{
		// 深夜(保持, 让 0.7~0.85 都是稳定夜色)
		t: 0.85,
		sun: [-0.4, 0.6, 0.2],
		sunColor: 0x8ea4c4,
		sunIntensity: 0.03,
		hemiSky: 0x1c2531,
		hemiGround: 0x13171c,
		hemiIntensity: 0.08,
		fill: 0.34,
		sky: 0x070c12,
		glass: 0.46,
		glassEmissive: 0.02,
		lamps: 1.0,
		godRay: 0,
		fogColor: 0x0a0e14,
		fogNear: 5,
		fogFar: 22,
		exposureHint: 0.96,
		envScale: 0.03,
		pool: 1.0,
		sunRight: 0,
		sunLeft: 0,
		spill: 0.17,
		halo: 0.06,
	},
];

const _cA = new THREE.Color();
const _cB = new THREE.Color();
const _lerp = (a: number, b: number, f: number): number => a + (b - a) * f;

function lerpColor(out: THREE.Color, a: number, b: number, f: number): THREE.Color {
	_cA.setHex(a);
	_cB.setHex(b);
	return out.copy(_cA).lerp(_cB, f);
}

export interface LightingContext {
	materials: ClassroomMaterials;
	godRays: THREE.Mesh;
	fog: THREE.Fog;
	/** 已应用的环境贴图基础强度(未启用 IBL 时为 0) */
	envBase?: number;
}

export interface Lighting {
	hemi: THREE.HemisphereLight;
	key: THREE.DirectionalLight;
	fill: THREE.DirectionalLight;
	heroGlow: THREE.PointLight;
	fog: THREE.Fog;
	/** 当前昼夜参数 */
	timeOfDay: number;
	/** 当前建议曝光(供渲染器参考) */
	exposureHint: number;
	/** 0 = 白天(关灯), 1 = 夜晚(全开灯) */
	nightness: number;
	/** 当前环境贴图强度 */
	envIntensity: number;
	setTimeOfDay(t: number): void;
	update(dt: number, t: number, audioLevel: number): void;
	dispose(): void;
}

export function createLighting(
	ctx: LightingContext,
	opts: { shadows: boolean; shadowMapSize: number; timeOfDay: number },
): Lighting {
	const hemi = new THREE.HemisphereLight(0xd2dce8, 0x4c5259, 0.95);
	hemi.name = 'classroom_hemi';
	const key = new THREE.DirectionalLight(0xeef3f9, 2.1);
	key.name = 'classroom_key';
	key.position.set(14, 18, -8);
	key.target.position.set(0, 1.2, 0.5);
	if (opts.shadows) {
		key.castShadow = true;
		key.shadow.mapSize.set(opts.shadowMapSize, opts.shadowMapSize);
		key.shadow.camera.near = 1;
		key.shadow.camera.far = 60;
		key.shadow.camera.left = -10;
		key.shadow.camera.right = 10;
		key.shadow.camera.top = 12;
		key.shadow.camera.bottom = -8;
		key.shadow.bias = -0.0007;
		key.shadow.normalBias = 0.03;
		key.shadow.radius = 2;
	}
	const fill = new THREE.DirectionalLight(0xdfe8f4, 0.2);
	fill.name = 'classroom_fill';
	fill.position.set(-3, 12, 4);
	fill.target.position.set(0, 0, 0.5);

	const heroGlow = new THREE.PointLight(0x4285f4, 0.12, 1.6, 2);
	heroGlow.name = 'classroom_heroGlow';

	const envBaseRef = (): number => ctx.envBase ?? 0;
	const state = {
		hemi,
		key,
		fill,
		heroGlow,
		fog: ctx.fog,
		timeOfDay: opts.timeOfDay,
		exposureHint: 1,
		nightness: 0,
		envIntensity: ctx.envBase ?? 0,
		setTimeOfDay,
		update,
		dispose,
	};

	const sunDir = new THREE.Vector3();
	const sunPos = new THREE.Vector3();

	function lerpKey(idxA: number, idxB: number, f: number): void {
		const a = KEYS[idxA];
		const b = KEYS[idxB];
		state.nightness = THREE.MathUtils.clamp(_lerp(a.lamps, b.lamps, f), 0, 1);
		sunDir.set(_lerp(a.sun[0], b.sun[0], f), _lerp(a.sun[1], b.sun[1], f), _lerp(a.sun[2], b.sun[2], f)).normalize();
		key.position.copy(sunDir).multiplyScalar(26).add(key.target.position);
		lerpColor(key.color, a.sunColor, b.sunColor, f);
		key.intensity = _lerp(a.sunIntensity, b.sunIntensity, f);
		lerpColor(hemi.color, a.hemiSky, b.hemiSky, f);
		lerpColor(hemi.groundColor, a.hemiGround, b.hemiGround, f);
		hemi.intensity = _lerp(a.hemiIntensity, b.hemiIntensity, f);
		fill.intensity = _lerp(a.fill, b.fill, f);
		lerpColor(ctx.materials.sky.color, a.sky, b.sky, f);
		lerpColor(ctx.materials.corridor.color, a.sky, b.sky, f).multiplyScalar(0.82);
		ctx.materials.glass.opacity = _lerp(a.glass, b.glass, f);
		lerpColor(ctx.materials.glass.emissive, a.glassEmissive, b.glassEmissive, f);
		ctx.materials.glass.emissiveIntensity = _lerp(a.glassEmissive, b.glassEmissive, f);
		ctx.materials.ceilingLight.emissiveIntensity = 0.06 + _lerp(a.lamps, b.lamps, f) * 2.8;
		ctx.materials.ceiling.emissiveIntensity = 0.12 * (1 - state.nightness * 0.86);
		ctx.materials.godRay.opacity = _lerp(a.godRay, b.godRay, f);
		ctx.materials.lightPool.opacity = _lerp(a.pool, b.pool, f) * 0.42;
		ctx.materials.sunPatchRight.opacity = _lerp(a.sunRight, b.sunRight, f) * 1.15;
		ctx.materials.sunPatchLeft.opacity = _lerp(a.sunLeft, b.sunLeft, f) * 0.8;
		ctx.materials.screenSpill.opacity = _lerp(a.spill, b.spill, f);
		ctx.materials.screenHalo.opacity = _lerp(a.halo, b.halo, f);
		lerpColor(ctx.fog.color, a.fogColor, b.fogColor, f);
		ctx.fog.near = _lerp(a.fogNear, b.fogNear, f);
		ctx.fog.far = _lerp(a.fogFar, b.fogFar, f);
		state.exposureHint = _lerp(a.exposureHint, b.exposureHint, f);
		state.envIntensity = envBaseRef() * _lerp(a.envScale, b.envScale, f);
		for (const material of ctx.materials.all) {
			const withEnv = material as THREE.MeshStandardMaterial;
			if (withEnv.envMap) withEnv.envMapIntensity = state.envIntensity;
		}
		// 夜晚笔记本屏幕的亮光更明显(浅色界面变体 vs 深色)
		ctx.materials.laptopScreens.forEach((mat, i) => {
			mat.emissiveIntensity = i === 3 ? 0.5 + state.nightness * 0.25 : 0.3 + state.nightness * 0.5;
		});
		heroGlow.intensity = 0.06 + state.nightness * 0.16;
	}

	function setTimeOfDay(tRaw: number): void {
		let t = tRaw % 1;
		if (t < 0) t += 1;
		state.timeOfDay = t;
		let i = KEYS.length - 1;
		for (let k = 0; k < KEYS.length; k++) {
			if (KEYS[k].t <= t + 1e-6) i = k;
		}
		const a = KEYS[i];
		const b = KEYS[(i + 1) % KEYS.length];
		const span = (b.t > a.t ? b.t : b.t + 1) - a.t;
		const f = span > 1e-6 ? (t - a.t) / span : 0;
		lerpKey(i, (i + 1) % KEYS.length, THREE.MathUtils.clamp(f, 0, 1));
	}

	let pulseSeed = 0;
	function update(dt: number, t: number, audioLevel: number): void {
		pulseSeed += dt;
		// 屏幕发光随音频轻微脉动(极克制)
		const pulse = 1 + Math.sin(pulseSeed * 2.1) * 0.03 + Math.sin(t * 3.7) * 0.015;
		const nightness = state.nightness;
		ctx.materials.laptopScreens.forEach((mat, i) => {
			const base = i === 3 ? 0.5 + nightness * 0.25 : 0.3 + nightness * 0.5;
			mat.emissiveIntensity = base * pulse + audioLevel * 0.08;
		});
		heroGlow.intensity = (0.06 + nightness * 0.16) * pulse + audioLevel * 0.06;
	}

	function dispose(): void {
		hemi.dispose();
		key.dispose();
		fill.dispose();
		heroGlow.dispose();
		if (key.shadow.map) key.shadow.map.dispose();
	}

	setTimeOfDay(opts.timeOfDay);
	void sunPos;

	return state as Lighting;
}
