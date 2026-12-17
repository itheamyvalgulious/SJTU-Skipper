import type * as THREE from 'three';

/** 与 world/figures 约定的人物状态 */
export type FigureStateName = 'sit' | 'sitType' | 'sitListen' | 'stand' | 'walk' | 'teacherTalk';

export interface FigureUpdateParams {
	audioLevel?: number;
	timeScale?: number;
}

/** world/figures 导出的实例形态(可缺省部分成员, 教室模块会做存在性检查) */
export interface FigureInstance {
	object3D: THREE.Object3D;
	setState?(state: FigureStateName): void;
	update?(dt: number, t: number, params?: FigureUpdateParams): void;
	dispose?(): void;
}

export interface FigureCreateOptions {
	state?: FigureStateName;
	seed?: number;
	scale?: number;
	[key: string]: unknown;
}

/**
 * 人物工厂(依赖注入)。world/figures 提供 createFigure / createCrowd,
 * 直接传整个模块对象或 { createFigure } 均可, 也接受裸函数。
 */
export interface FigureFactory {
	createFigure(opts?: FigureCreateOptions): FigureInstance;
	createCrowd?(n: number, seed?: number): FigureInstance;
}

export type FigureFactoryLike = FigureFactory | ((opts?: FigureCreateOptions) => FigureInstance);

/** 座位锚点 */
export interface SeatAnchor {
	index: number;
	/** 0 = 最前排 */
	row: number;
	/** 0 = 最左列 */
	col: number;
	isHero: boolean;
	hasLaptop: boolean;
	/** 人物根节点位置(台阶地面上, 椅面中心) */
	position: THREE.Vector3;
	/** 面向讲台的 yaw(人物默认朝 +Z 时取 SEAT_YAW) */
	yaw: number;
	/** 台阶顶面高度 */
	tierY: number;
	/** 长桌中心 */
	deskPosition: THREE.Vector3;
	/** 笔记本屏幕中心(无笔记本为 null) */
	screenCenter: THREE.Vector3 | null;
	/** 笔记本机身中心(桌面上的位置) */
	laptopPosition: THREE.Vector3;
	occupant: FigureInstance | null;
	state: FigureStateName | null;
}

export interface CameraPose {
	position: THREE.Vector3;
	quaternion: THREE.Quaternion;
	/** 视线目标(便于外部做 tween) */
	target: THREE.Vector3;
	fov: number;
}

export type CameraPresetName = 'heroScreen' | 'overShoulder' | 'hallWide' | 'frontScreen' | 'fromTeacher';

export interface FlyPathPose {
	position: THREE.Vector3;
	quaternion: THREE.Quaternion;
	target: THREE.Vector3;
	/** 该点的建议 fov */
	fov: number;
	/** 0..1 */
	u: number;
}

export interface FlyPath {
	/** 相机位置曲线 */
	positionCurve: THREE.CatmullRomCurve3;
	/** 视线目标曲线 */
	targetCurve: THREE.CatmullRomCurve3;
	/** 关键机位(u 标量) */
	waypoints: Array<{ u: number; label: string }>;
	getPoseAt(u: number): FlyPathPose;
}

export interface ClassroomUpdateParams extends FigureUpdateParams {
	/** 主角屏幕轻微呼吸/闪烁的强度倍率 */
	screenPulse?: number;
}

export interface PopulateOptions {
	/** 上座率 0..1, 默认 0.78 */
	occupancy?: number;
	seed?: number;
	/** 是否放置讲台老师, 默认 true */
	withTeacher?: boolean;
	/** 附加到座位 yaw 上的偏移(适配 figures 的默认朝向) */
	yawOffset?: number;
	/** 人物整体缩放 */
	scale?: number;
}

export interface TimelapseOptions {
	/** 循环次数, 默认 5 */
	cycles?: number;
	/** 首圈时长(s), 默认 1.5 */
	startCycleDuration?: number;
	/** 末圈时长(s), 默认 0.42 */
	endCycleDuration?: number;
	/** 学生之间的相位抖动 0..1, 默认 0.12 */
	phaseJitter?: number;
	onCycle?(index: number, total: number): void;
	/** 每帧回调当前圈内归一化进度 p (0..1)：0→0.46 人走出，0.47→0.90 人走进 */
	onProgress?(progress: number, cycle: number, cycles: number): void;
	onDone?(): void;
}

export interface SamplePoints {
	count: number;
	/** xyz * count, 世界坐标 */
	positions: Float32Array;
	/** rgb * count, 0..1 线性空间 */
	colors: Float32Array;
}

export interface ClassroomOptions {
	/** 是否创建投影用的单盏方向光阴影(默认 true) */
	shadows?: boolean;
	/** 阴影贴图分辨率, 默认 1024 */
	shadowMapSize?: number;
	/** 初始昼夜参数 0..1, 默认 0.25(白天) */
	timeOfDay?: number;
	/** 假 god ray 平面数量(每侧), 默认 3 */
	godRaysPerSide?: number;
	/** 名称前缀, 便于多实例调试 */
	name?: string;
}
