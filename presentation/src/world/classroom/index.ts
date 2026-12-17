import * as THREE from 'three';
import { LAYOUT, SEAT_YAW } from './layout';
import { createMaterials, createWireframeMaterials, type ClassroomMaterials, type WireframeTier } from './materials';
import { buildShell, type ShellBuild } from './build/shell';
import { buildSeating, type HeroLaptop, type SeatingBuild } from './build/seating';
import { buildFixtures, type FixturesBuild } from './build/fixtures';
import { createLighting, type Lighting, type LightingContext } from './lighting';
import { createCameras, type Cameras } from './cameras';
import { createFlyPath, type FlyPathContext } from './flypath';
import { makeEnterPath, makeExitPath, type DoorChoice } from './paths';
import { SurfaceSampler } from './sampling';
import { Timelapse } from './timelapse';
import { createClassroomEnvironment } from './environment';
import {
	disposeTextures,
	makeContactShadowTexture,
	makeGodRayTexture,
	makeKeyboardTexture,
	makePlaceholderScreenTexture,
	makeScreenUiTexture,
	makeScreenVignetteTexture,
	makeSoftRadialTexture,
	makeSoftRectTexture,
} from './textures';
import type {
	CameraPose,
	CameraPresetName,
	ClassroomOptions,
	ClassroomUpdateParams,
	FigureCreateOptions,
	FigureFactoryLike,
	FigureInstance,
	FigureStateName,
	FlyPath,
	PopulateOptions,
	SamplePoints,
	SeatAnchor,
	TimelapseOptions,
} from './types';

export type * from './types';
export { LAYOUT, SEAT_YAW } from './layout';
export { createPlaceholderFigure, createPlaceholderFactory } from './placeholder';
export { SurfaceSampler } from './sampling';
export type { ClassroomMaterials } from './materials';
export type { CameraPose, CameraPresetName, FlyPath, SeatAnchor };

const SIT_STATES: FigureStateName[] = ['sit', 'sitType', 'sitListen', 'sitListen', 'sitType'];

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

function resolveCreateFigure(factory: FigureFactoryLike): (opts: FigureCreateOptions) => FigureInstance {
	if (typeof factory === 'function') return factory;
	if (factory && typeof factory.createFigure === 'function') return (opts) => (factory as { createFigure(o?: FigureCreateOptions): FigureInstance }).createFigure(opts);
	throw new Error('[classroom] populate(factory) 需要一个 createFigure(opts) 工厂(或裸函数)');
}

export interface Classroom {
	object3D: THREE.Group;
	materials: ClassroomMaterials;
	seats: SeatAnchor[];
	heroSeat: SeatAnchor;
	heroLaptop: HeroLaptop;
	heroScreen: THREE.Mesh;
	frontScreen: THREE.Mesh;
	lighting: Lighting;
	fog: THREE.Fog;
	cameras: Cameras;
	students: Array<{ seat: SeatAnchor; figure: FigureInstance }>;
	teacher: FigureInstance | null;
	readonly timelapsePlaying: boolean;
	update(dt: number, t: number, params?: ClassroomUpdateParams): void;
	populate(factory: FigureFactoryLike, opts?: PopulateOptions): void;
	setHeroScreen(texture: THREE.Texture | null): void;
	setFrontScreen(texture: THREE.Texture | null): void;
	setTimeOfDay(t: number): void;
	getExitPath(seat: SeatAnchor, door?: DoorChoice): THREE.CatmullRomCurve3;
	getEnterPath(seat: SeatAnchor, door?: DoorChoice): THREE.CatmullRomCurve3;
	createFlyPath(): FlyPath;
	getCameraPreset(name: CameraPresetName, fovDeg?: number, aspect?: number): CameraPose;
	playTimelapse(opts?: TimelapseOptions): void;
	stopTimelapse(): void;
	/**
	 * 教室整体「线框转化」进度：0 = 100% 纯净常态实体材质（零额外开销、保留硬件 Early-Z）；
	 * >0.001 时把全部教室/人物/笔记本网格热切换为半透明淡蓝线框（0–0.25 迅速显现至峰值，
	 * 0.25–0.85 随粒子原地挣脱优雅渐隐，>=0.85 完全淡隐）。只复用 4 个共享线框材质，不增 draw call。
	 */
	setWireframeTransition(progress: number): void;
	/**
	 * 兼容旧调用名：直接委托到 {@link setWireframeTransition}。
	 */
	setDissolve(progress: number): void;
	getSampleableMeshes(): THREE.Object3D[];
	sampleSurfacePoints(n: number, opts?: { seed?: number }): SamplePoints;
	setShadows(enabled: boolean): void;
	/** 手动刷新人物接触阴影(改动人物位置后调用) */
	updateFigureShadows(): void;
	/**
	 * 生成并应用中性环境贴图(IBL)。需要在渲染器就绪后调用一次;
	 * 与 scene.environment 二选一(重复设置只是覆盖同一个纹理)。
	 */
	enableEnvironment(renderer: THREE.WebGLRenderer, intensity?: number): THREE.Texture;
	dispose(): void;
}

/** 与 `Classroom` 等价的契约别名（供粒子化/解体侧类型引用） */
export type ClassroomScene = Classroom;

/**
 * 阶梯大教室(纯库, 不自建 renderer)。
 * 坐标系: 讲台/幕布在 -Z, 学生席向 +Z 逐排抬高, 1 单位 = 1 米。
 */
export function createClassroom(options: ClassroomOptions = {}): Classroom {
	const name = options.name ?? 'classroom';
	const root = new THREE.Group();
	root.name = name;

	// --- 贴图与材质 ---
	const godRayTex = makeGodRayTexture();
	const vignetteTex = makeScreenVignetteTexture();
	const keyboardTex = makeKeyboardTexture();
	const placeholderHero = makePlaceholderScreenTexture('hero');
	const placeholderProjector = makePlaceholderScreenTexture('projector');
	const screenUiTextures = [makeScreenUiTexture(0), makeScreenUiTexture(1), makeScreenUiTexture(2), makeScreenUiTexture(3)];
	const softRadialTex = makeSoftRadialTexture(0.5);
	const softRectTex = makeSoftRectTexture(0.16, 0.44, 0);
	const softRectDiagonalTex = makeSoftRectTexture(0.1, 0.5, 0.26);
	const contactShadowTex = makeContactShadowTexture();

	const mats = createMaterials({
		godRayTexture: godRayTex,
		screenPlaceholder: placeholderProjector,
		keyboardTexture: keyboardTex,
		screenUiTextures,
		screenVignette: vignetteTex,
		softRadial: softRadialTex,
		softRect: softRectTex,
		softRectDiagonal: softRectDiagonalTex,
		contactShadowTexture: contactShadowTex,
	});

	// --- 结构 / 家具 / 讲台 ---
	const shell: ShellBuild = buildShell(mats, options.godRaysPerSide ?? 3);
	const fixtures: FixturesBuild = buildFixtures(mats);
	const seating: SeatingBuild = buildSeating(mats);

	for (const m of [...shell.meshes, ...fixtures.meshes]) root.add(m);
	root.add(
		shell.lightPools,
		shell.sunPatchRight,
		shell.sunPatchLeft,
		seating.deskShadows,
		seating.chairShadows,
		seating.desks,
		seating.deskPanels,
		seating.chairs,
		seating.laptopBodies,
		...seating.laptopScreens,
		seating.screenSpills,
	);
	root.add(seating.heroLaptop.group);

	// hero 屏幕使用独立材质(不污染 projector)；常态保持纯净，溶解时走双材质热切换
	const heroMat = seating.heroLaptop.screen.material as THREE.MeshBasicMaterial;
	heroMat.map = placeholderHero;
	heroMat.needsUpdate = true;

	// --- 灯光 ---
	const fog = new THREE.Fog(0xc4ced8, 9, 40);
	let litCtx: LightingContext;
	const heroGlowPos = new THREE.Vector3();
	seating.heroLaptop.screen.getWorldPosition(heroGlowPos);
	const lighting = createLighting(
		(litCtx = { materials: mats, godRays: shell.godRays, fog, envBase: 0 }),
		{
			shadows: options.shadows ?? true,
			shadowMapSize: options.shadowMapSize ?? 1024,
			timeOfDay: options.timeOfDay ?? 0.25,
		},
	);
	const heroGlow = lighting.heroGlow;
	heroGlow.position.copy(heroGlowPos).addScaledVector(new THREE.Vector3(0, 0.25, 0.97), 0.18);
	root.add(lighting.hemi, lighting.key, lighting.key.target, lighting.fill, lighting.fill.target, heroGlow);

	root.updateMatrixWorld(true);

	// --- 相机 / 路径 ---
	const cameras = createCameras({
		heroScreen: seating.heroLaptop.screen,
		heroScreenWidth: seating.heroLaptop.screenWidth,
		heroScreenHeight: seating.heroLaptop.screenHeight,
		frontScreen: fixtures.frontScreen,
		heroSeat: seating.heroSeat,
	});
	const flyCtx: FlyPathContext = {
		heroScreen: seating.heroLaptop.screen,
		heroScreenWidth: seating.heroLaptop.screenWidth,
		heroScreenHeight: seating.heroLaptop.screenHeight,
		frontScreen: fixtures.frontScreen,
		heroSeat: seating.heroSeat,
	};

	// --- 人物 ---
	const students: Array<{ seat: SeatAnchor; figure: FigureInstance }> = [];
	let teacher: FigureInstance | null = null;
	let yawOffset = 0;
	let envBase = 0;

	// --- 线框热切换：常态零开销，仅 setWireframeTransition(>0.001) 时切到按材质去重缓存的共享线框材质 ---
	interface WireframeBinding {
		mesh: THREE.Mesh;
		normal: THREE.Material | THREE.Material[];
		wire: THREE.Material | THREE.Material[] | null;
	}
	const meshBindings = new Map<THREE.Mesh, WireframeBinding>();
	const wireMats = createWireframeMaterials();
	const wireMatSet = new Set<THREE.Material>(wireMats.all);
	const matsSet = new Set<THREE.Material>(mats.all);
	const effectMaterials = new Set<THREE.Material>([
		mats.godRay,
		mats.lightPool,
		mats.sunPatchRight,
		mats.sunPatchLeft,
		mats.screenSpill,
		mats.screenHalo,
		mats.projectorVignette,
		mats.contactShadow,
		mats.glass,
		mats.sky,
		mats.corridor,
	]);
	const accentMaterials = new Set<THREE.Material>([
		mats.heroBody,
		mats.heroKey,
		mats.heroScreen,
		mats.projector,
		mats.board,
		...mats.laptopScreens,
	]);
	const structureMaterials = new Set<THREE.Material>([
		mats.wall,
		mats.panel,
		mats.skirt,
		mats.floor,
		mats.tier,
		mats.ceiling,
		mats.stage,
		mats.screenWall,
		mats.door,
	]);
	const EFFECT_MESH_NAME =
		/godRay|lightPool|sunPatch|screenSpill|screenHalo|Vignette|shadow|figureShadows|windowGlass|classroom_sky_|classroom_corridor_/i;
	const ACCENT_MESH_NAME =
		/heroLaptop|heroScreen|classroom_laptop|laptopScreens?|frontScreen(?!Wall)|whiteboards?/i;
	let wireframeActive = false;

	function wireTierFor(mesh: THREE.Mesh, material: THREE.Material): WireframeTier {
		const name = mesh.name ?? '';
		if (effectMaterials.has(material) || EFFECT_MESH_NAME.test(name)) return 'effect';
		if ((mesh as { isSkinnedMesh?: boolean }).isSkinnedMesh) return 'accent';
		if (material.name === 'heroScreenMaterial') return 'accent';
		if (accentMaterials.has(material)) return 'accent';
		if (ACCENT_MESH_NAME.test(name)) return 'accent';
		if (structureMaterials.has(material)) return 'structure';
		// 不在教室材质表里的网格（人物共享/克隆材质等外部主体）提亮为 accent
		if (!matsSet.has(material)) return 'accent';
		return 'furniture';
	}

	function wireMaterialFor(mesh: THREE.Mesh, material: THREE.Material): THREE.Material {
		switch (wireTierFor(mesh, material)) {
			case 'effect':
				return wireMats.effect;
			case 'accent':
				return wireMats.accent;
			case 'structure':
				return wireMats.structure;
			default:
				return wireMats.furniture;
		}
	}

	function resolveBindingWire(binding: WireframeBinding): THREE.Material | THREE.Material[] {
		if (!binding.wire) {
			binding.wire = Array.isArray(binding.normal)
				? binding.normal.map((m) => wireMaterialFor(binding.mesh, m))
				: wireMaterialFor(binding.mesh, binding.normal);
		}
		return binding.wire;
	}

	function registerMesh(mesh: THREE.Mesh): void {
		if (meshBindings.has(mesh)) return;
		const binding: WireframeBinding = { mesh, normal: mesh.material, wire: null };
		meshBindings.set(mesh, binding);
		if (wireframeActive) mesh.material = resolveBindingWire(binding);
	}

	function registerTree(object: THREE.Object3D): void {
		object.traverse((o) => {
			const mesh = o as THREE.Mesh;
			if (mesh.isMesh) registerMesh(mesh);
		});
	}

	function unregisterTree(object: THREE.Object3D): void {
		object.traverse((o) => {
			const mesh = o as THREE.Mesh;
			if (mesh.isMesh) meshBindings.delete(mesh);
		});
	}

	const timelapse = new Timelapse({
		seats: seating.seats,
		getExitPath: (seat) => makeExitPath(seat, 'auto'),
		getEnterPath: (seat) => makeEnterPath(seat, 'auto'),
	});

	// 人物接触阴影(随人物走位更新)
	const figureShadows = new THREE.InstancedMesh(
		new THREE.PlaneGeometry(1, 1).rotateX(-Math.PI / 2),
		mats.contactShadow,
		LAYOUT.seating.rows * LAYOUT.seating.cols + 1,
	);
	figureShadows.name = 'classroom_figureShadows';
	figureShadows.renderOrder = 1;
	figureShadows.frustumCulled = false;
	figureShadows.instanceMatrix.setUsage(THREE.DynamicDrawUsage);
	figureShadows.count = 0;
	root.add(figureShadows);

	const _shadowM = new THREE.Matrix4();
	const _shadowQ = new THREE.Quaternion();
	const _shadowP = new THREE.Vector3();
	const _shadowS = new THREE.Vector3(0.74, 1, 0.66);

	function updateFigureShadows(): void {
		let i = 0;
		for (const entry of students) {
			if (!entry.figure.object3D.visible) continue;
			_shadowP.copy(entry.figure.object3D.position);
			_shadowP.y += 0.006;
			_shadowM.compose(_shadowP, _shadowQ, _shadowS);
			figureShadows.setMatrixAt(i++, _shadowM);
		}
		if (teacher && teacher.object3D.visible) {
			_shadowP.copy(teacher.object3D.position);
			_shadowP.y += 0.006;
			_shadowM.compose(_shadowP, _shadowQ, _shadowS);
			figureShadows.setMatrixAt(i++, _shadowM);
		}
		figureShadows.count = i;
		figureShadows.instanceMatrix.needsUpdate = true;
	}

	const sampler = new SurfaceSampler(() => getSampleableMeshes(), { seed: 0x1c1a55 });

	function clearFigures(): void {
		for (const entry of students) {
			unregisterTree(entry.figure.object3D);
			entry.figure.object3D.removeFromParent();
			entry.figure.dispose?.();
			entry.seat.occupant = null;
			entry.seat.state = null;
		}
		students.length = 0;
		if (teacher) {
			unregisterTree(teacher.object3D);
			teacher.object3D.removeFromParent();
			teacher.dispose?.();
			teacher = null;
		}
	}

	function populate(factory: FigureFactoryLike, opts: PopulateOptions = {}): void {
		clearFigures();
		const create = resolveCreateFigure(factory);
		const rand = mulberry32(opts.seed ?? 0x20260417);
		const occupancy = THREE.MathUtils.clamp(opts.occupancy ?? 0.78, 0, 1);
		yawOffset = opts.yawOffset ?? 0;
		const scaleFigure = opts.scale ?? 1;

		for (const seat of seating.seats) {
			const occupied = seat.isHero ? true : rand() < occupancy;
			if (!occupied) continue;
			// 一致性约束：没有笔记本的座位严禁进入 sitType(打字)状态，避免对着空桌子敲键盘。
			let state: FigureStateName;
			if (seat.isHero) state = 'sitListen';
			else if (!seat.hasLaptop) state = rand() < 0.45 ? 'sit' : 'sitListen';
			else state = SIT_STATES[Math.floor(rand() * SIT_STATES.length)];
			const figure = create({ state, seed: seat.index * 37 + 11 });
			figure.object3D.position.copy(seat.position);
			figure.object3D.rotation.set(0, seat.yaw + yawOffset, 0);
			if (scaleFigure !== 1) figure.object3D.scale.setScalar(scaleFigure);
			figure.setState?.(state);
			root.add(figure.object3D);
			registerTree(figure.object3D);
			seat.occupant = figure;
			seat.state = state;
			students.push({ seat, figure });
		}

		if (opts.withTeacher !== false) {
			const figure = create({ state: 'teacherTalk', seed: 4242 });
			figure.object3D.position.set(LAYOUT.teacher.x, LAYOUT.stage.h, LAYOUT.teacher.z);
			figure.object3D.rotation.set(0, 0, 0);
			if (scaleFigure !== 1) figure.object3D.scale.setScalar(scaleFigure);
			figure.setState?.('teacherTalk');
			root.add(figure.object3D);
			registerTree(figure.object3D);
			teacher = figure;
		}
		root.updateMatrixWorld(true);
		updateFigureShadows();
	}

	function update(dt: number, t: number, params: ClassroomUpdateParams = {}): void {
		const audioLevel = params.audioLevel ?? 0;
		const timeScale = params.timeScale ?? 1;
		for (const entry of students) {
			entry.figure.update?.(dt, t, { audioLevel, timeScale });
		}
		teacher?.update?.(dt, t, { audioLevel, timeScale });
		// 时间流逝走位在人物自身更新之后应用, 保证位置/朝向由本模块接管
		const wasTimeLapsePlaying = timelapse.playing;
		timelapse.update(dt);
		if (wasTimeLapsePlaying || timelapse.playing) updateFigureShadows();
		lighting.update(dt, t, audioLevel);
	}

	function setHeroScreen(texture: THREE.Texture | null): void {
		if (texture) texture.colorSpace = THREE.SRGBColorSpace;
		heroMat.map = texture ?? placeholderHero;
		heroMat.needsUpdate = true;
	}

	function setFrontScreen(texture: THREE.Texture | null): void {
		if (texture) texture.colorSpace = THREE.SRGBColorSpace;
		mats.projector.map = texture ?? placeholderProjector;
		mats.projector.needsUpdate = true;
	}

	function setShadows(enabled: boolean): void {
		lighting.key.castShadow = enabled;
		root.traverse((o) => {
			const mesh = o as THREE.Mesh;
			if (!mesh.isMesh) return;
			const material = mesh.material;
			if (Array.isArray(material)) material.forEach((m) => (m.needsUpdate = true));
			else if (material) material.needsUpdate = true;
		});
	}

	function enableEnvironment(renderer: THREE.WebGLRenderer, intensity?: number): THREE.Texture {
		const texture = createClassroomEnvironment(renderer, intensity ?? 0.32);
		const value = (texture.userData.classroomEnvIntensity as number | undefined) ?? intensity ?? 0.32;
		envBase = value;
		litCtx.envBase = value;
		for (const material of mats.all) {
			const withEnv = material as THREE.MeshStandardMaterial;
			if ('envMap' in withEnv) {
				withEnv.envMap = texture;
				withEnv.envMapIntensity = value;
				withEnv.needsUpdate = true;
			}
		}
		// 让 lighting 立刻按当前昼夜重算一次
		lighting.setTimeOfDay(lighting.timeOfDay);
		return texture;
	}

	function getSampleableMeshes(): THREE.Object3D[] {
		root.updateMatrixWorld(true);
		const list: THREE.Object3D[] = [
			...shell.sampleMeshes,
			...fixtures.sampleMeshes,
			fixtures.whiteboards,
			seating.desks,
			seating.deskPanels,
			seating.chairs,
			seating.laptopBodies,
			...seating.laptopScreens,
			shell.panels,
			shell.skirting,
			shell.walls,
			shell.ceiling,
			shell.tiers,
			shell.stage,
		];
		seating.heroLaptop.group.traverse((o) => {
			const mesh = o as THREE.Mesh;
			if (mesh.isMesh) list.push(mesh);
		});
		const addFigureMeshes = (figure: FigureInstance): void => {
			figure.object3D.traverse((o) => {
				const mesh = o as THREE.Mesh;
				if (mesh.isMesh) list.push(mesh);
			});
		};
		for (const entry of students) addFigureMeshes(entry.figure);
		if (teacher) addFigureMeshes(teacher);
		const seen = new Set<THREE.Object3D>();
		return list.filter((o) => {
			if (!o || seen.has(o)) return false;
			seen.add(o);
			return true;
		});
	}

	function setWireframeTransition(progress: number): void {
		const p = Number.isFinite(progress) ? Math.min(1, Math.max(0, progress)) : 0;
		const wantActive = p > 0.001;
		if (wantActive !== wireframeActive) {
			wireframeActive = wantActive;
			for (const binding of meshBindings.values()) {
				binding.mesh.material = wireframeActive ? resolveBindingWire(binding) : binding.normal;
			}
		}
		wireMats.apply(p);
	}

	/** 兼容旧名：直接委托线框转化。 */
	function setDissolve(progress: number): void {
		setWireframeTransition(progress);
	}

	function dispose(): void {
		clearFigures();
		timelapse.stop();
		sampler.dispose();
		root.traverse((o) => {
			const mesh = o as THREE.Mesh;
			if (!mesh.isMesh) return;
			mesh.geometry?.dispose?.();
		});
		const seen = new Set<THREE.Material>();
		const addMat = (m: THREE.Material | null | undefined): void => {
			if (m) seen.add(m);
		};
		root.traverse((o) => {
			const mesh = o as THREE.Mesh;
			if (!mesh.isMesh) return;
			const material = mesh.material;
			const list = Array.isArray(material) ? material : [material];
			for (const m of list) if (!wireMatSet.has(m)) addMat(m);
		});
		for (const binding of meshBindings.values()) {
			for (const m of Array.isArray(binding.normal) ? binding.normal : [binding.normal]) addMat(m);
			if (binding.wire) {
				for (const m of Array.isArray(binding.wire) ? binding.wire : [binding.wire]) {
					if (!wireMatSet.has(m)) addMat(m);
				}
			}
		}
		for (const m of seen) m.dispose();
		wireMats.dispose();
		meshBindings.clear();
		wireframeActive = false;
		mats.dispose();
		disposeTextures(
			godRayTex,
			vignetteTex,
			keyboardTex,
			placeholderHero,
			placeholderProjector,
			softRadialTex,
			softRectTex,
			softRectDiagonalTex,
			contactShadowTex,
			...screenUiTextures,
		);
		lighting.dispose();
		root.removeFromParent();
		root.clear();
	}

	const classroom: Classroom = {
		object3D: root,
		materials: mats,
		seats: seating.seats,
		heroSeat: seating.heroSeat,
		heroLaptop: seating.heroLaptop,
		heroScreen: seating.heroLaptop.screen,
		frontScreen: fixtures.frontScreen,
		lighting,
		fog,
		cameras,
		students,
		get teacher() {
			return teacher;
		},
		get timelapsePlaying() {
			return timelapse.playing;
		},
		update,
		populate,
		setHeroScreen,
		setFrontScreen,
		setTimeOfDay: (t: number) => lighting.setTimeOfDay(t),
		getExitPath: (seat, door) => makeExitPath(seat, door ?? 'auto'),
		getEnterPath: (seat, door) => makeEnterPath(seat, door ?? 'auto'),
		createFlyPath: () => createFlyPath(flyCtx),
		getCameraPreset: (presetName, fov, aspect) => cameras.getCameraPreset(presetName, fov, aspect),
		playTimelapse: (opts) => timelapse.play(opts),
		stopTimelapse: () => timelapse.stop(),
		setWireframeTransition,
		setDissolve,
		getSampleableMeshes,
		sampleSurfacePoints: (n, opts) => sampler.sample(n, opts?.seed),
		setShadows,
		updateFigureShadows,
		enableEnvironment,
		dispose,
	};

	// 注册全部静态网格（此时图中尚无人物，populate 时再动态注册人物网格）
	registerTree(root);

	// 默认贴图(可被 setHeroScreen / setFrontScreen 覆盖)
	setFrontScreen(null);
	root.name = name;
	return classroom;
}

export default createClassroom;
