import * as THREE from 'three';

/**
 * 冷灰白调色板。唯一强调色为 Skipper 蓝 #0B57D0（亮部 #1A73E8 / #4285F4），
 * 只用于屏幕发光等极少处。
 */
export const PALETTE = {
	wall: 0xe4e9ef,
	wallShade: 0xd5dbe2,
	panel: 0xdce2e9,
	skirt: 0xd2d8df,
	floor: 0x8f97a0,
	tier: 0x8a929b,
	ceiling: 0xe8ecf0,
	desk: 0x7b838c,
	deskPanel: 0x68707a,
	chair: 0x727a84,
	frame: 0x47505a,
	metal: 0xc3c9d0,
	stage: 0x939ba4,
	/** 幕布身后的衬托墙面(略深于墙, 让白底幕布轮廓清晰) */
	screenWall: 0xbcc5cf,
	door: 0x3f454c,
	board: 0xf1f4f7,
	screenOff: 0x0e141b,
	accent: 0x0b57d0,
	accentBright: 0x1a73e8,
	accentLight: 0x4285f4,
	windowSky: 0xeef3f9,
	figure: 0xe8ebee,
} as const;

export interface ClassroomMaterials {
	wall: THREE.MeshStandardMaterial;
	panel: THREE.MeshStandardMaterial;
	skirt: THREE.MeshStandardMaterial;
	floor: THREE.MeshStandardMaterial;
	tier: THREE.MeshStandardMaterial;
	ceiling: THREE.MeshStandardMaterial;
	desk: THREE.MeshStandardMaterial;
	deskPanel: THREE.MeshStandardMaterial;
	chair: THREE.MeshStandardMaterial;
	frame: THREE.MeshStandardMaterial;
	metal: THREE.MeshStandardMaterial;
	stage: THREE.MeshStandardMaterial;
	/** 幕布身后衬托墙 */
	screenWall: THREE.MeshStandardMaterial;
	door: THREE.MeshStandardMaterial;
	board: THREE.MeshStandardMaterial;
	/** 笔记本屏幕(每种程序化界面一张材质) */
	laptopScreens: THREE.MeshStandardMaterial[];
	/** 投影幕布内容面 */
	projector: THREE.MeshBasicMaterial;
	/** 幕布亮度衰减叠加层 */
	projectorVignette: THREE.MeshBasicMaterial;
	/** 幕布周围的投影光晕 */
	screenHalo: THREE.MeshBasicMaterial;
	/** 屏幕在桌面上的假反光贴片 */
	screenSpill: THREE.MeshBasicMaterial;
	/** 天花灯带在地面的光池(夜) */
	lightPool: THREE.MeshBasicMaterial;
	/** 窗光在地面/台阶上的斜光斑(白天 / 傍晚) */
	sunPatchRight: THREE.MeshBasicMaterial;
	sunPatchLeft: THREE.MeshBasicMaterial;
	/** 接触阴影(人物/家具底部) */
	contactShadow: THREE.MeshBasicMaterial;
	/** 主角笔记本机身/键帽 */
	heroBody: THREE.MeshStandardMaterial;
	heroKey: THREE.MeshStandardMaterial;
	/** 主角屏幕(自发光, 不受雾影响, toneMapped=false) */
	heroScreen: THREE.MeshBasicMaterial;
	/** 窗玻璃 */
	glass: THREE.MeshStandardMaterial;
	/** 窗外背景(亮片) */
	sky: THREE.MeshBasicMaterial;
	/** 天花长条灯发光面 */
	ceilingLight: THREE.MeshStandardMaterial;
	/** 门洞外的走廊背景 */
	corridor: THREE.MeshBasicMaterial;
	/** 假体积光片 */
	godRay: THREE.MeshBasicMaterial;
	all: THREE.Material[];
	dispose(): void;
}

/** 线框转化配色：暗部结构用沉静冰蓝，人物/电脑提亮一档 #90D4FF。 */
export const WIREFRAME_COLORS = {
	structure: 0x6ec0ff,
	furniture: 0x78c8ff,
	accent: 0x90d4ff,
} as const;

export type WireframeTier = 'structure' | 'furniture' | 'accent' | 'effect';

export interface WireframeMaterialSet {
	structure: THREE.MeshBasicMaterial;
	furniture: THREE.MeshBasicMaterial;
	accent: THREE.MeshBasicMaterial;
	/** 特效片/氛围片（光柱、光斑、接触阴影、玻璃、天空等）：线框态直接不绘制 */
	effect: THREE.MeshBasicMaterial;
	all: THREE.MeshBasicMaterial[];
	/** 按 0..1 过渡进度刷新分级透明度（0 = 实体态，>0 = 线框显现→渐隐） */
	apply(progress: number): void;
	dispose(): void;
}

/** 线框层级峰值不透明度倍率（基于基础曲线峰值 0.38）。 */
export const WIREFRAME_PEAK = {
	structure: 0.38 * 0.55, // ≈ 0.21：大墙/天花/地面克制不杂乱
	furniture: 0.38 * 0.86, // ≈ 0.33：课桌/椅子/窗框
	accent: 0.38 * 1.16, // ≈ 0.44：人物/笔记本/幕布/白板
	base: 0.38,
} as const;

/**
 * 线框基础不透明度曲线（0..1 输入，返回 0..0.38）：
 * - 0.00 → 0.25：迅速清晰显现为半透明淡蓝线框（0.38 峰值，起步略快避免闪黑）；
 * - 0.25 → 0.85：随粒子原地挣脱飞散优雅渐隐到 0；
 * - >= 0.85：完全淡隐，无残影。
 */
export function wireframeOpacityAt(progress: number): number {
	const p = Number.isFinite(progress) ? Math.min(1, Math.max(0, progress)) : 0;
	if (p <= 0.25) {
		const t = p / 0.25;
		// 起步偏快（0.6 次幂）：刚越过 0.001 就有淡淡全息轮廓，不会闪黑一帧
		return WIREFRAME_PEAK.base * Math.pow(t, 0.6);
	}
	if (p < 0.85) {
		const t = (p - 0.25) / 0.6;
		const fade = 1 - t * t * (3 - 2 * t);
		return WIREFRAME_PEAK.base * fade;
	}
	return 0;
}

/**
 * 创建一套共享的半透明淡蓝线框材质（无光照 MeshBasicMaterial，自发光冰蓝感）。
 * 4 个材质覆写全教室/人物网格：常态不增加任何 draw call / 状态变更，
 * 只在 setWireframeTransition(>0.001) 时热切换材质引用。
 */
export function createWireframeMaterials(): WireframeMaterialSet {
	const make = (color: number): THREE.MeshBasicMaterial =>
		new THREE.MeshBasicMaterial({
			color,
			wireframe: true,
			transparent: true,
			opacity: 0,
			depthWrite: false,
			depthTest: true,
			side: THREE.DoubleSide,
			toneMapped: false,
			fog: false,
		});
	const structure = make(WIREFRAME_COLORS.structure);
	const furniture = make(WIREFRAME_COLORS.furniture);
	const accent = make(WIREFRAME_COLORS.accent);
	const effect = make(WIREFRAME_COLORS.structure);
	effect.visible = false;
	structure.name = 'wireframe_structure';
	furniture.name = 'wireframe_furniture';
	accent.name = 'wireframe_accent';
	effect.name = 'wireframe_effect';
	const all = [structure, furniture, accent, effect];

	return {
		structure,
		furniture,
		accent,
		effect,
		all,
		apply(progress: number) {
			const base = wireframeOpacityAt(progress);
			const show = base > 0.0005;
			structure.visible = show;
			furniture.visible = show;
			accent.visible = show;
			effect.visible = false;
			structure.opacity = base * 0.55;
			furniture.opacity = base * 0.86;
			accent.opacity = Math.min(1, base * 1.16);
			effect.opacity = 0;
		},
		dispose() {
			for (const m of all) m.dispose();
		},
	};
}

export interface MaterialOptions {
	godRayTexture?: THREE.Texture;
	screenPlaceholder?: THREE.Texture;
	keyboardTexture?: THREE.Texture;
	screenUiTextures?: THREE.Texture[];
	screenVignette?: THREE.Texture;
	softRadial?: THREE.Texture;
	softRect?: THREE.Texture;
	softRectDiagonal?: THREE.Texture;
	contactShadowTexture?: THREE.Texture;
}

export function createMaterials(opts: MaterialOptions = {}): ClassroomMaterials {
	const all: THREE.Material[] = [];
	const track = <T extends THREE.Material>(m: T): T => {
		all.push(m);
		return m;
	};

	// --- 建筑面 ---
	const wall = track(
		new THREE.MeshStandardMaterial({
			color: PALETTE.wall,
			roughness: 0.96,
			metalness: 0,
			side: THREE.DoubleSide,
			vertexColors: true,
		}),
	);
	const panel = track(
		new THREE.MeshStandardMaterial({
			color: PALETTE.panel,
			roughness: 0.9,
			metalness: 0,
			side: THREE.DoubleSide,
		}),
	);
	const skirt = track(
		new THREE.MeshStandardMaterial({ color: PALETTE.skirt, roughness: 0.75, metalness: 0.05, side: THREE.DoubleSide }),
	);
	const floor = track(
		new THREE.MeshStandardMaterial({ color: PALETTE.floor, roughness: 0.6, metalness: 0.06, vertexColors: true }),
	);
	const tier = track(
		new THREE.MeshStandardMaterial({ color: PALETTE.tier, roughness: 0.68, metalness: 0.04, vertexColors: true }),
	);
	const ceiling = track(
		new THREE.MeshStandardMaterial({
			color: PALETTE.ceiling,
			roughness: 0.95,
			metalness: 0,
			emissive: new THREE.Color(PALETTE.ceiling),
			emissiveIntensity: 0.16,
			vertexColors: true,
		}),
	);
	const stage = track(
		new THREE.MeshStandardMaterial({ color: PALETTE.stage, roughness: 0.68, metalness: 0.04, vertexColors: true }),
	);
	const screenWall = track(
		new THREE.MeshStandardMaterial({ color: PALETTE.screenWall, roughness: 0.9, metalness: 0, side: THREE.DoubleSide }),
	);

	// --- 家具 ---
	const desk = track(new THREE.MeshStandardMaterial({ color: PALETTE.desk, roughness: 0.5, metalness: 0.1 }));
	const deskPanel = track(new THREE.MeshStandardMaterial({ color: PALETTE.deskPanel, roughness: 0.62, metalness: 0.08 }));
	const chair = track(new THREE.MeshStandardMaterial({ color: PALETTE.chair, roughness: 0.6, metalness: 0.08 }));
	const frame = track(new THREE.MeshStandardMaterial({ color: PALETTE.frame, roughness: 0.55, metalness: 0.2 }));
	const metal = track(new THREE.MeshStandardMaterial({ color: PALETTE.metal, roughness: 0.42, metalness: 0.28 }));
	const door = track(new THREE.MeshStandardMaterial({ color: PALETTE.door, roughness: 0.7, metalness: 0.12 }));
	const board = track(new THREE.MeshStandardMaterial({ color: PALETTE.board, roughness: 0.5, metalness: 0.04 }));

	// --- 屏幕 ---
	const uiTextures = opts.screenUiTextures ?? [];
	const laptopScreens: THREE.MeshStandardMaterial[] = [];
	for (let i = 0; i < Math.max(1, uiTextures.length); i++) {
		const tex = uiTextures[i] ?? opts.screenPlaceholder ?? null;
		const dark = i === 3;
		const mat = track(
			new THREE.MeshStandardMaterial({
				color: dark ? 0x161c26 : 0x22262c,
				map: tex,
				emissive: new THREE.Color(0xffffff),
				emissiveMap: tex,
				emissiveIntensity: dark ? 0.55 : 0.42,
				roughness: 0.24,
				metalness: 0.0,
			}),
		);
		mat.name = `laptopScreen_${i}`;
		laptopScreens.push(mat);
	}

	const projector = track(
		new THREE.MeshBasicMaterial({ color: 0xffffff, map: opts.screenPlaceholder ?? null, toneMapped: false, fog: false }),
	);
	const projectorVignette = track(
		new THREE.MeshBasicMaterial({
			color: 0xffffff,
			map: opts.screenVignette ?? null,
			transparent: true,
			opacity: 0.85,
			blending: THREE.MultiplyBlending,
			toneMapped: false,
			fog: false,
			depthWrite: false,
		}),
	);
	const screenHalo = track(
		new THREE.MeshBasicMaterial({
			color: new THREE.Color(0xdfe8f5),
			map: opts.softRadial ?? null,
			transparent: true,
			opacity: 0.12,
			blending: THREE.AdditiveBlending,
			depthWrite: false,
			toneMapped: false,
			fog: false,
		}),
	);
	const screenSpill = track(
		new THREE.MeshBasicMaterial({
			color: new THREE.Color(0xb6c8e2),
			map: opts.softRect ?? null,
			transparent: true,
			opacity: 0.0,
			blending: THREE.AdditiveBlending,
			depthWrite: false,
			toneMapped: false,
			fog: false,
		}),
	);
	const lightPool = track(
		new THREE.MeshBasicMaterial({
			color: new THREE.Color(0xe4ecf8),
			map: opts.softRect ?? null,
			transparent: true,
			opacity: 0.0,
			blending: THREE.AdditiveBlending,
			depthWrite: false,
			toneMapped: false,
			fog: true,
		}),
	);
	const sunPatchRight = track(
		new THREE.MeshBasicMaterial({
			color: new THREE.Color(0xfbf7f0),
			map: opts.softRectDiagonal ?? null,
			transparent: true,
			opacity: 0.0,
			blending: THREE.AdditiveBlending,
			depthWrite: false,
			toneMapped: false,
			fog: true,
		}),
	);
	const sunPatchLeft = track(
		new THREE.MeshBasicMaterial({
			color: new THREE.Color(0xf2ece4),
			map: opts.softRectDiagonal ?? null,
			transparent: true,
			opacity: 0.0,
			blending: THREE.AdditiveBlending,
			depthWrite: false,
			toneMapped: false,
			fog: true,
		}),
	);
	const contactShadow = track(
		new THREE.MeshBasicMaterial({
			color: 0x000000,
			map: opts.contactShadowTexture ?? null,
			transparent: true,
			opacity: 0.34,
			depthWrite: false,
			toneMapped: false,
		}),
	);

	// --- 主角笔记本 ---
	const heroBody = track(new THREE.MeshStandardMaterial({ color: 0xb0b7bf, roughness: 0.44, metalness: 0.3 }));
	const heroKey = track(new THREE.MeshStandardMaterial({ color: 0x33393f, roughness: 0.75, metalness: 0.1 }));
	const heroScreen = track(
		new THREE.MeshBasicMaterial({
			color: 0xffffff,
			map: opts.screenPlaceholder ?? null,
			toneMapped: false,
			fog: false,
		}),
	);
	heroScreen.name = 'heroScreenMaterial';

	const glass = track(
		new THREE.MeshStandardMaterial({
			color: 0xdae6f2,
			emissive: new THREE.Color(0xe8f0f8),
			emissiveIntensity: 0.05,
			roughness: 0.08,
			metalness: 0,
			transparent: true,
			opacity: 0.12,
			side: THREE.DoubleSide,
			depthWrite: false,
		}),
	);
	const sky = track(
		new THREE.MeshBasicMaterial({
			color: new THREE.Color(PALETTE.windowSky),
			toneMapped: false,
			side: THREE.DoubleSide,
			fog: false,
		}),
	);
	const ceilingLight = track(
		new THREE.MeshStandardMaterial({
			color: 0xdfe5ec,
			emissive: new THREE.Color(0xeaf2ff),
			emissiveIntensity: 0.25,
			roughness: 0.45,
			metalness: 0,
		}),
	);
	const corridor = track(
		new THREE.MeshBasicMaterial({
			color: new THREE.Color(0xb9c2cc),
			toneMapped: false,
			side: THREE.DoubleSide,
			fog: false,
		}),
	);
	const godRay = track(
		new THREE.MeshBasicMaterial({
			color: new THREE.Color(0xdfe9f5),
			map: opts.godRayTexture ?? null,
			transparent: true,
			opacity: 0,
			blending: THREE.AdditiveBlending,
			depthWrite: false,
			toneMapped: false,
			side: THREE.DoubleSide,
			fog: false,
		}),
	);
	if (opts.keyboardTexture) {
		heroKey.map = opts.keyboardTexture;
		heroKey.color.set(0xffffff);
		heroKey.needsUpdate = true;
	}

	return {
		wall,
		panel,
		skirt,
		floor,
		tier,
		ceiling,
		desk,
		deskPanel,
		chair,
		frame,
		metal,
		stage,
		screenWall,
		door,
		board,
		laptopScreens,
		projector,
		projectorVignette,
		screenHalo,
		screenSpill,
		lightPool,
		sunPatchRight,
		sunPatchLeft,
		contactShadow,
		heroBody,
		heroKey,
		heroScreen,
		glass,
		sky,
		ceilingLight,
		corridor,
		godRay,
		all,
		dispose() {
			for (const m of all) m.dispose();
		},
	};
}
