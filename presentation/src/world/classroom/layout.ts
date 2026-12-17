/**
 * 阶梯大教室的全局尺度约定。单位: 米。Y 轴向上。
 * 坐标系: 讲台/幕布在 -Z 侧, 学生席向 +Z 逐排抬高。
 * 房间占地 x ∈ [-6, 6], z ∈ [-7, 6.4], 天花 y = 5.0。
 */

export const LAYOUT = {
	room: { x0: -6, x1: 6, z0: -7, z1: 6.4, h: 5.0, wallT: 0.2 },
	stage: { z0: -7, z1: -4.0, h: 0.2 },
	seating: {
		rows: 8,
		cols: 11,
		tierStep: 0.34, // 每排抬高
		rowPitch: 1.05, // 每排进深
		seatPitch: 0.62, // 座位横向间距
		z0: -3.6, // 第一排台阶前缘
		deskTop: 0.74, // 桌面相对台阶面高度
		deskDepth: 0.5,
		deskInsetZ: 0.05, // 桌面前缘相对台阶前缘
		seatInsetZ: 0.82, // 椅面中心相对台阶前缘
	},
	windows: { z0: -4.6, z1: 3.0, y0: 2.15, y1: 3.55, panes: 5, mullion: 0.09 },
	doors: {
		back: { x: 3.4, w: 1.05, h: 2.2 },
		front: { z: -5.5, w: 1.05, h: 2.2 },
	},
	// 主角座位: 第 5 排正中
	hero: { row: 4, col: 5 },
	// 投影幕布: 居中, 5m 宽, 下沿高于讲台站立人头(≈1.95)
	frontScreen: { w: 5.0, h: 2.8125, cx: 0, cy: 3.42, z: -6.94 },
	// 幕布两侧白板
	whiteboards: [
		{ w: 2.8, h: 1.7, cx: -4.4, cy: 2.2 },
		{ w: 2.8, h: 1.7, cx: 4.4, cy: 2.2 },
	],
	whiteboardZ: -6.95,
	acousticPanel: { pitch: 0.82, width: 0.055, depth: 0.022 },
	lectern: { x: -3.0, z: -4.7 },
	teacher: { x: -1.95, z: -4.55 },
	ceilingLights: { x: [-4.2, -1.4, 1.4, 4.2], z0: -3.4, z1: 5.0, y: 4.88, w: 0.3 },
	aisle: { inner: 3.75, walkX: 4.5, backWalkZ: 5.35, frontWalkZ: -3.9 },
} as const;

/** 台阶 i 的顶面高度 */
export function tierY(row: number): number {
	return row * LAYOUT.seating.tierStep;
}

/** 台阶 i 的前缘 z */
export function tierFrontZ(row: number): number {
	return LAYOUT.seating.z0 + row * LAYOUT.seating.rowPitch;
}

/** 台阶 i 的进深(最后一排延展到后部通道) */
export function tierDepth(row: number): number {
	const rows = LAYOUT.seating.rows;
	if (row === rows - 1) return LAYOUT.room.z1 - tierFrontZ(row);
	return LAYOUT.seating.rowPitch;
}

/** 第 col 列的座位中心 x(以房间中线对称) */
export function seatX(col: number): number {
	const cols = LAYOUT.seating.cols;
	const pitch = LAYOUT.seating.seatPitch;
	return (col - (cols - 1) / 2) * pitch;
}

/** 座位锚点位置(人物根节点位置, 位于台阶地面上) */
export function seatPosition(row: number, col: number): [number, number, number] {
	return [seatX(col), tierY(row), tierFrontZ(row) + LAYOUT.seating.seatInsetZ];
}

/** 该排长桌中心 */
export function deskZ(row: number): number {
	return tierFrontZ(row) + LAYOUT.seating.deskInsetZ + LAYOUT.seating.deskDepth / 2;
}

/** 长桌横向范围 */
export function deskSpanX(): [number, number] {
	const cols = LAYOUT.seating.cols;
	const half = (cols * LAYOUT.seating.seatPitch) / 2 + 0.16;
	return [-half, half];
}

export const SEAT_YAW = Math.PI; // 人物默认朝 +Z 时, 面向讲台所需 yaw
