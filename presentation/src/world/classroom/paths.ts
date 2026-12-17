import * as THREE from 'three';
import { LAYOUT, tierFrontZ, tierY } from './layout';
import type { SeatAnchor } from './types';

export type DoorChoice = 'auto' | 'back' | 'front';

const AISLE_X = LAYOUT.aisle.walkX;

/** 后门路线: 座位 → 侧过道 → 沿台阶向上 → 后部通道 → 后门 */
function backDoorPoints(seat: SeatAnchor): THREE.Vector3[] {
	const rows = LAYOUT.seating.rows;
	const topY = tierY(rows - 1);
	const side = seat.position.x < 0 ? -1 : 1;
	const ax = side * AISLE_X;
	const d = LAYOUT.doors.back;
	const pts: THREE.Vector3[] = [seat.position.clone()];
	pts.push(new THREE.Vector3(ax, seat.tierY, seat.position.z + 0.08));
	for (let k = seat.row + 1; k <= rows - 1; k++) {
		pts.push(new THREE.Vector3(ax, tierY(k), tierFrontZ(k) + 0.3));
	}
	pts.push(new THREE.Vector3(ax, topY, LAYOUT.aisle.backWalkZ));
	pts.push(new THREE.Vector3(d.x + side * 0.55, topY, LAYOUT.room.z1 - 0.5));
	pts.push(new THREE.Vector3(d.x, topY, LAYOUT.room.z1 + 0.15));
	pts.push(new THREE.Vector3(d.x, topY, LAYOUT.room.z1 + 0.9));
	return pts;
}

/** 前门路线(前排学生): 座位 → 左侧过道下行 → 讲台左前 → 前门 */
function frontDoorPoints(seat: SeatAnchor): THREE.Vector3[] {
	const ax = -AISLE_X;
	const f = LAYOUT.doors.front;
	const pts: THREE.Vector3[] = [seat.position.clone()];
	pts.push(new THREE.Vector3(ax, seat.tierY, seat.position.z + 0.08));
	for (let k = seat.row - 1; k >= 0; k--) {
		pts.push(new THREE.Vector3(ax, tierY(k), tierFrontZ(k) + 0.22));
	}
	pts.push(new THREE.Vector3(ax, 0, LAYOUT.aisle.frontWalkZ));
	pts.push(new THREE.Vector3(-5.05, 0.05, -3.62));
	pts.push(new THREE.Vector3(-5.3, LAYOUT.stage.h, -4.4));
	pts.push(new THREE.Vector3(-5.55, LAYOUT.stage.h, f.z));
	pts.push(new THREE.Vector3(LAYOUT.room.x0 - 0.95, LAYOUT.stage.h, f.z));
	return pts;
}

export function pickDoor(seat: SeatAnchor, choice: DoorChoice = 'auto'): 'back' | 'front' {
	if (choice !== 'auto') return choice;
	return seat.row <= 2 ? 'front' : 'back';
}

export function makePathPoints(seat: SeatAnchor, door: DoorChoice = 'auto', reverse = false): THREE.Vector3[] {
	const which = pickDoor(seat, door);
	const pts = which === 'front' ? frontDoorPoints(seat) : backDoorPoints(seat);
	if (!reverse) return pts;
	// 进场: 反向 + 轻微偏移, 避免与出场路线完全重合
	const rev = pts.map((p, i) => {
		const jitterX = ((i % 3) - 1) * 0.035;
		return new THREE.Vector3(p.x + jitterX, p.y, p.z - (i === 0 ? 0.06 : 0));
	});
	return rev.reverse();
}

export function makePathCurve(points: THREE.Vector3[]): THREE.CatmullRomCurve3 {
	const curve = new THREE.CatmullRomCurve3(points, false, 'catmullrom', 0.28);
	curve.arcLengthDivisions = 240;
	return curve;
}

export function makeExitPath(seat: SeatAnchor, door: DoorChoice = 'auto'): THREE.CatmullRomCurve3 {
	return makePathCurve(makePathPoints(seat, door, false));
}

export function makeEnterPath(seat: SeatAnchor, door: DoorChoice = 'auto'): THREE.CatmullRomCurve3 {
	return makePathCurve(makePathPoints(seat, door, true));
}
