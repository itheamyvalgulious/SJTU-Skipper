import * as THREE from 'three';
import type { LaptopLayout } from './layout';
import { BOARD, SHELL } from './layout';
import { canvasTexture, makeCanvas, type Canvas2D } from './utils';

/**
 * 冷峻工业色板。唯一强调色为 Skipper 蓝:
 * #0B57D0(主) → #1A73E8 / #4B8BF5(亮部)。
 */
export const PALETTE = {
	pcbBase: '#1d232b',
	pcbBody: 0x0d1116,
	pcbDeep: 0x090c0f,
	graphite: 0x23272e,
	graphiteHi: 0x3a4048,
	alu: 0xc9ced4,
	aluDim: 0x9aa1a9,
	silver: 0xb9c0c8,
	steel: 0x6e757d,
	rubber: 0x131518,
	accent: 0x0b57d0,
	accentBright: 0x1a73e8,
	accentGlow: 0x4b8bf5,
	fog: 0x0a0d11,
} as const;

export interface LaptopMaterials {
	/** 主板顶面(走线 + 丝印贴图) */
	pcbTop: THREE.MeshStandardMaterial;
	pcbBody: THREE.MeshStandardMaterial;
	via: THREE.MeshStandardMaterial;
	/** 发光走线(自定义 shader, 信号脉冲) */
	trace: THREE.ShaderMaterial;
	gpuSubstrate: THREE.MeshStandardMaterial;
	gpuDie: THREE.MeshStandardMaterial;
	gpuSpreader: THREE.MeshStandardMaterial;
	gpuEtch: THREE.MeshBasicMaterial;
	/** GPU 基板四周的蓝色发光边(掠射角也可见) */
	gpuRim: THREE.MeshBasicMaterial;
	gpuDecal: THREE.MeshBasicMaterial;
	gpuSubDecal: THREE.MeshBasicMaterial;
	cpuLid: THREE.MeshStandardMaterial;
	cpuEtch: THREE.MeshBasicMaterial;
	pkgSmd: THREE.MeshStandardMaterial;
	vramBody: THREE.MeshStandardMaterial;
	vramFace: THREE.MeshStandardMaterial;
	capBody: THREE.MeshStandardMaterial;
	capTop: THREE.MeshStandardMaterial;
	inductorBody: THREE.MeshStandardMaterial;
	inductorTerminal: THREE.MeshStandardMaterial;
	mosfet: THREE.MeshStandardMaterial;
	smdBody: THREE.MeshStandardMaterial;
	smdPad: THREE.MeshStandardMaterial;
	batteryPlate: THREE.MeshStandardMaterial;
	batteryGroove: THREE.MeshStandardMaterial;
	batteryCell: THREE.MeshStandardMaterial;
	batteryLabel: THREE.MeshStandardMaterial;
	batteryTab: THREE.MeshStandardMaterial;
	ssdPcb: THREE.MeshStandardMaterial;
	ssdChip: THREE.MeshStandardMaterial;
	connectorBody: THREE.MeshStandardMaterial;
	connectorPin: THREE.MeshStandardMaterial;
	screw: THREE.MeshStandardMaterial;
	chassisFloor: THREE.MeshStandardMaterial;
	chassisWall: THREE.MeshStandardMaterial;
	standoff: THREE.MeshStandardMaterial;
	heatpipe: THREE.MeshStandardMaterial;
	fin: THREE.MeshStandardMaterial;
	fanHousing: THREE.MeshStandardMaterial;
	fanBlade: THREE.MeshStandardMaterial;
	fanBladeGhost: THREE.MeshBasicMaterial;
	fanSmear: THREE.MeshBasicMaterial;
	deckAlu: THREE.MeshStandardMaterial;
	deckInner: THREE.MeshStandardMaterial;
	key: THREE.MeshStandardMaterial;
	touchpad: THREE.MeshStandardMaterial;
	hinge: THREE.MeshStandardMaterial;
	rubber: THREE.MeshStandardMaterial;
	dust: THREE.ShaderMaterial;
	env: THREE.DataTexture;
	dispose(): void;
}

/** 世界坐标 → PCB 贴图像素(顶视, 与平面 UV 对齐) */
export function pcbPixelMapping(sizeX: number, sizeY: number) {
	const px = (x: number): number => ((x + BOARD.w / 2) / BOARD.w) * sizeX;
	const py = (z: number): number => ((z + BOARD.d / 2) / BOARD.d) * sizeY;
	const unit = sizeX / BOARD.w;
	return { px, py, unit };
}

function paintPcb(layout: LaptopLayout): Canvas2D {
	const SX = 4096;
	const SY = Math.round((SX * BOARD.d) / BOARD.w);
	const { canvas, ctx } = makeCanvas(SX, SY);
	const { px, py, unit } = pcbPixelMapping(SX, SY);
	let seed = 0x9e3779b9;
	const rnd = (): number => {
		seed = (Math.imul(seed ^ (seed >>> 15), 2246822507) + 0x6d2b79f5) >>> 0;
		return seed / 4294967296;
	};
	const rr = (a: number, b: number): number => a + (b - a) * rnd();

	// --- 基底涂布 ---
	ctx.fillStyle = PALETTE.pcbBase;
	ctx.fillRect(0, 0, SX, SY);
	for (let i = 0; i < 46; i++) {
		const x = rnd() * SX;
		const y = rnd() * SY;
		const r = rr(200, 900);
		const g = ctx.createRadialGradient(x, y, 0, x, y, r);
		const dark = rnd() < 0.55;
		g.addColorStop(0, dark ? 'rgba(0,0,0,0.10)' : 'rgba(150,170,190,0.025)');
		g.addColorStop(1, 'rgba(0,0,0,0)');
		ctx.fillStyle = g;
		ctx.fillRect(x - r, y - r, r * 2, r * 2);
	}

	// --- 细密走线(曼哈顿布线 + 45° 斜切) ---
	const traceColors = ['#252e38', '#2c3742', '#212a33', '#33404d', '#28323d'];
	const drawTrace = (x0: number, z0: number, segs: number, width: number, alpha: number): void => {
		ctx.save();
		ctx.globalAlpha = alpha;
		ctx.strokeStyle = traceColors[Math.floor(rnd() * traceColors.length)];
		ctx.lineWidth = width;
		ctx.lineCap = 'square';
		ctx.beginPath();
		let x = x0;
		let z = z0;
		ctx.moveTo(px(x), py(z));
		let horizontal = rnd() < 0.5;
		for (let s = 0; s < segs; s++) {
			const len = rr(0.6, 3.4);
			const sign = rnd() < 0.5 ? -1 : 1;
			if (rnd() < 0.22) {
				// 45° 斜段
				const d = len * 0.7 * sign;
				x += horizontal ? d : 0;
				z += horizontal ? 0 : d;
				ctx.lineTo(px(x), py(z));
				horizontal = !horizontal;
			} else if (horizontal) {
				x += len * sign;
				ctx.lineTo(px(x), py(z));
				horizontal = false;
			} else {
				z += len * sign;
				ctx.lineTo(px(x), py(z));
				horizontal = true;
			}
			if (x < -31 || x > 31 || z < -19 || z > 19) break;
		}
		ctx.stroke();
		ctx.restore();
	};
	for (let i = 0; i < 2400; i++) {
		drawTrace(rr(-29, 29), rr(-17.5, 17.5), Math.floor(rr(2, 8)), rr(1.0, 2.6), rr(0.32, 0.9));
	}
	// 总线束
	for (let i = 0; i < 280; i++) {
		const bx = rr(-28, 28);
		const bz = rr(-17, 17);
		const n = Math.floor(rr(4, 9));
		const pitch = rr(0.14, 0.28);
		const horiz = rnd() < 0.5;
		ctx.save();
		ctx.strokeStyle = traceColors[Math.floor(rnd() * traceColors.length)];
		ctx.lineWidth = rr(1.1, 2.0);
		ctx.globalAlpha = rr(0.4, 0.95);
		for (let k = 0; k < n; k++) {
			const off = (k - (n - 1) / 2) * pitch;
			const x = bx + (horiz ? 0 : off);
			const z = bz + (horiz ? off : 0);
			const len = rr(3, 12);
			ctx.beginPath();
			ctx.moveTo(px(x), py(z));
			if (horiz) ctx.lineTo(px(x + len), py(z));
			else ctx.lineTo(px(x), py(z + len));
			ctx.stroke();
		}
		ctx.restore();
	}
	// 电源宽线
	for (let i = 0; i < 700; i++) {
		ctx.save();
		ctx.strokeStyle = rnd() < 0.5 ? '#242d36' : '#2b3641';
		ctx.lineWidth = rr(3, 9);
		ctx.globalAlpha = rr(0.3, 0.6);
		const x = rr(-29, 29);
		const z = rr(-17.5, 17.5);
		ctx.beginPath();
		ctx.moveTo(px(x), py(z));
		if (rnd() < 0.6) ctx.lineTo(px(x + rr(1, 6)), py(z));
		else ctx.lineTo(px(x), py(z + rr(1, 6)));
		ctx.stroke();
		ctx.restore();
	}
	// 关键走线也烘进贴图(脉冲带叠加在上方)
	for (const route of layout.routes) {
		ctx.save();
		ctx.strokeStyle = '#2a3542';
		ctx.lineWidth = Math.max(2.5, route.width * unit * 1.5);
		ctx.globalAlpha = 0.9;
		ctx.lineJoin = 'round';
		ctx.beginPath();
		route.points.forEach(([x, z], i) => {
			if (i === 0) ctx.moveTo(px(x), py(z));
			else ctx.lineTo(px(x), py(z));
		});
		ctx.stroke();
		ctx.restore();
	}

	// --- 过孔 ---
	for (const [x, z] of layout.vias) {
		const cx = px(x);
		const cy = py(z);
		const r = rr(2.2, 3.6);
		ctx.beginPath();
		ctx.fillStyle = 'rgba(12,16,20,0.9)';
		ctx.arc(cx, cy, r * 1.9, 0, Math.PI * 2);
		ctx.fill();
		ctx.beginPath();
		ctx.fillStyle = 'rgba(150,165,180,0.30)';
		ctx.arc(cx, cy, r, 0, Math.PI * 2);
		ctx.fill();
		ctx.beginPath();
		ctx.fillStyle = 'rgba(8,10,13,1)';
		ctx.arc(cx, cy, r * 0.5, 0, Math.PI * 2);
		ctx.fill();
	}

	// --- 元件底面暗影(伪 AO) ---
	const halo = (x: number, z: number, r: number, a: number): void => {
		const g = ctx.createRadialGradient(px(x), py(z), 0, px(x), py(z), r * unit);
		g.addColorStop(0, `rgba(0,0,0,${a})`);
		g.addColorStop(0.7, `rgba(0,0,0,${a * 0.55})`);
		g.addColorStop(1, 'rgba(0,0,0,0)');
		ctx.fillStyle = g;
		ctx.fillRect(px(x) - r * unit, py(z) - r * unit, r * unit * 2, r * unit * 2);
	};
	for (const c of layout.caps) halo(c.x, c.z, c.r + 0.5, 0.5);
	for (const ind of layout.inductors) halo(ind.x, ind.z, ind.s * 0.85, 0.55);
	for (const m of layout.mosfets) halo(m.x, m.z, 0.8, 0.35);
	halo(layout.gpu.x, layout.gpu.z, layout.gpu.size * 0.8, 0.55);
	halo(layout.cpu.x, layout.cpu.z, layout.cpu.size * 0.8, 0.45);
	for (const v of layout.vram) halo(v.x, v.z, v.size * 0.85, 0.45);
	for (const f of layout.fans) halo(f.x, f.z, f.r * 1.15, 0.45);
	for (const s of layout.stacks) halo(s.x, s.z, Math.max(s.sx, s.sz) * 0.6, 0.4);

	// --- 丝印 ---
	ctx.save();
	ctx.strokeStyle = 'rgba(158,170,184,0.42)';
	ctx.fillStyle = 'rgba(158,170,184,0.42)';
	ctx.lineWidth = 2;
	ctx.setLineDash([16, 10]);
	const rect = (x: number, z: number, w: number, d: number): void => {
		ctx.strokeRect(px(x - w / 2), py(z - d / 2), w * unit, d * unit);
	};
	const dotted = (x: number, z: number, w: number, d: number): void => {
		rect(x, z, w, d);
	};
	dotted(layout.gpu.x, layout.gpu.z, layout.gpu.size + 0.5, layout.gpu.size + 0.5);
	dotted(layout.cpu.x, layout.cpu.z, layout.cpu.size + 0.5, layout.cpu.size + 0.5);
	for (const v of layout.vram) rect(v.x, v.z, v.size + 0.35, v.size + 0.35);
	for (const f of layout.fans) {
		ctx.beginPath();
		ctx.arc(px(f.x), py(f.z), f.r * unit * 1.02, 0, Math.PI * 2);
		ctx.stroke();
		ctx.beginPath();
		ctx.arc(px(f.x), py(f.z), f.r * unit * 1.12, 0, Math.PI * 2);
		ctx.stroke();
	}
	for (const s of layout.stacks) rect(s.x, s.z, s.sx + 0.3, s.sz + 0.3);
	for (const ind of layout.inductors) rect(ind.x, ind.z, ind.s + 0.3, ind.s + 0.3);
	for (const c of layout.connectors) rect(c.x, c.z, c.w + 0.2, c.d + 0.2);
	ctx.setLineDash([]);
	// 电解电容极性标记
	for (const c of layout.caps) {
		if (c.big) {
			ctx.beginPath();
			ctx.arc(px(c.x), py(c.z), (c.r + 0.45) * unit, 0, Math.PI * 2);
			ctx.stroke();
			const a = rnd() * Math.PI * 2;
			ctx.beginPath();
			ctx.moveTo(px(c.x + Math.cos(a) * (c.r + 0.2)), py(c.z + Math.sin(a) * (c.r + 0.2)));
			ctx.lineTo(px(c.x + Math.cos(a) * (c.r + 0.75)), py(c.z + Math.sin(a) * (c.r + 0.75)));
			ctx.stroke();
		} else {
			ctx.beginPath();
			ctx.arc(px(c.x), py(c.z), (c.r + 0.16) * unit, 0, Math.PI * 2);
			ctx.stroke();
		}
	}
	// 电池仓 / M.2 / 内存槽
	ctx.lineWidth = 3;
	rect(layout.battery.x, layout.battery.z, layout.battery.w + 0.6, layout.battery.d + 0.6);
	rect(layout.ssd.x, layout.ssd.z, layout.ssd.w + 0.4, layout.ssd.d + 0.4);
	for (const s of layout.dimmSlots) rect(s.x, s.z, s.w + 0.3, 1.2);
	// 文字
	ctx.fillStyle = 'rgba(170,182,196,0.5)';
	ctx.font = '600 24px ui-monospace, SFMono-Regular, Menlo, monospace';
	const label = (text: string, x: number, z: number, angle = 0): void => {
		ctx.save();
		ctx.translate(px(x), py(z));
		ctx.rotate(angle);
		ctx.fillText(text, 0, 0);
		ctx.restore();
	};
	label('GPU-A1  BGA-1200', layout.gpu.x - layout.gpu.size / 2, layout.gpu.z + layout.gpu.size / 2 + 0.7);
	label('CPU-1', layout.cpu.x - layout.cpu.size / 2, layout.cpu.z - layout.cpu.size / 2 - 0.4);
	label('FAN1', layout.fans[0].x - 2.2, layout.fans[0].z + layout.fans[0].r + 0.9);
	label('FAN2', layout.fans[1].x - 2.2, layout.fans[1].z - layout.fans[1].r - 0.5);
	label('HS-A', layout.stacks[0].x - 2.0, layout.stacks[0].z + layout.stacks[0].sz / 2 + 0.8);
	label('HS-B', layout.stacks[1].x - 2.0, layout.stacks[1].z - layout.stacks[1].sz / 2 - 0.5);
	label('BAT1  Li-ion pack', layout.battery.x - 4.4, layout.battery.z - layout.battery.d / 2 - 0.6);
	label('M.2 2280', layout.ssd.x - 3.6, layout.ssd.z - layout.ssd.d / 2 - 0.2);
	label('RAM1', layout.dimmSlots[0].x - 6.4, layout.dimmSlots[0].z + 1.1);
	label('RAM2', layout.dimmSlots[1].x - 5.2, layout.dimmSlots[1].z + 1.1);
	layout.inductors.forEach((ind, i) => label(`L${i + 1}`, ind.x - 0.6, ind.z - ind.s / 2 - 0.25));
	for (let i = 0; i < layout.vram.length; i++) {
		const v = layout.vram[i];
		label(`D${i}`, v.x - 0.5, v.z + v.size / 2 + 0.42);
	}
	// 随机位号
	const prefixes = ['C', 'R', 'D', 'Q', 'U', 'J', 'FB'];
	for (let i = 0; i < 90; i++) {
		const x = rr(-28, 28);
		const z = rr(-17, 17);
		label(`${prefixes[Math.floor(rnd() * prefixes.length)]}${Math.floor(rr(4, 480))}`, x, z);
	}
	// 角落刻度
	ctx.strokeStyle = 'rgba(190,202,214,0.25)';
	ctx.lineWidth = 3;
	for (const [x, z] of [
		[-28.6, -17.2],
		[28.6, -17.2],
		[-28.6, 17.2],
		[28.6, 17.2],
	]) {
		ctx.beginPath();
		ctx.moveTo(px(x - 0.7), py(z));
		ctx.lineTo(px(x + 0.7), py(z));
		ctx.moveTo(px(x), py(z - 0.7));
		ctx.lineTo(px(x), py(z + 0.7));
		ctx.stroke();
	}
	ctx.restore();

	// --- 板边阻焊带 ---
	ctx.save();
	ctx.strokeStyle = 'rgba(190,204,220,0.10)';
	ctx.lineWidth = 4;
	const inset = 0.45 * unit;
	ctx.strokeRect(inset, inset, SX - inset * 2, SY - inset * 2);
	ctx.restore();

	// --- 上盖缝隙透光(顶盖 slit 对应的柔光带) ---
	const slitZ = SHELL.slitZ;
	const g = ctx.createLinearGradient(0, py(slitZ - 3.2), 0, py(slitZ + 3.2));
	g.addColorStop(0, 'rgba(176,200,226,0)');
	g.addColorStop(0.42, 'rgba(176,200,226,0.06)');
	g.addColorStop(0.5, 'rgba(190,212,238,0.13)');
	g.addColorStop(0.58, 'rgba(176,200,226,0.06)');
	g.addColorStop(1, 'rgba(176,200,226,0)');
	ctx.fillStyle = g;
	ctx.fillRect(px(-28.5), py(slitZ - 3.2), px(28.5) - px(-28.5), py(slitZ + 3.2) - py(slitZ - 3.2));
	// 缝隙正下方一条更亮的窄带
	const g2 = ctx.createLinearGradient(0, py(slitZ - 0.8), 0, py(slitZ + 0.8));
	g2.addColorStop(0, 'rgba(200,220,244,0)');
	g2.addColorStop(0.5, 'rgba(200,220,244,0.10)');
	g2.addColorStop(1, 'rgba(200,220,244,0)');
	ctx.fillStyle = g2;
	ctx.fillRect(px(-26), py(slitZ - 0.8), px(26) - px(-26), py(slitZ + 0.8) - py(slitZ - 0.8));

	return { canvas, ctx };
}

function paintBrushed(size = 1024): Canvas2D {
	const { canvas, ctx } = makeCanvas(size, size);
	ctx.fillStyle = '#adb2b9';
	ctx.fillRect(0, 0, size, size);
	let seed = 1234567;
	const rnd = (): number => {
		seed = (seed * 1664525 + 1013904223) >>> 0;
		return seed / 4294967296;
	};
	for (let i = 0; i < 2600; i++) {
		const y = rnd() * size;
		const x = rnd() * size;
		const len = 60 + rnd() * 700;
		ctx.strokeStyle = rnd() < 0.5 ? 'rgba(255,255,255,0.05)' : 'rgba(60,66,74,0.05)';
		ctx.lineWidth = rnd() < 0.9 ? 1 : 2;
		ctx.beginPath();
		ctx.moveTo(x, y);
		ctx.lineTo(x + len, y);
		ctx.stroke();
	}
	const g = ctx.createLinearGradient(0, 0, 0, size);
	g.addColorStop(0, 'rgba(255,255,255,0.10)');
	g.addColorStop(0.5, 'rgba(0,0,0,0)');
	g.addColorStop(1, 'rgba(0,0,0,0.12)');
	ctx.fillStyle = g;
	ctx.fillRect(0, 0, size, size);
	return { canvas, ctx };
}

function paintGpuDecal(size = 512): Canvas2D {
	const { canvas, ctx } = makeCanvas(size, size);
	ctx.clearRect(0, 0, size, size);
	const cx = size / 2;
	const cy = size / 2;
	// 外框
	ctx.strokeStyle = 'rgba(75,139,245,0.35)';
	ctx.lineWidth = 3;
	ctx.strokeRect(size * 0.06, size * 0.06, size * 0.88, size * 0.88);
	// 中央菱形 + 内三角
	ctx.save();
	ctx.translate(cx, cy);
	ctx.strokeStyle = 'rgba(90,152,250,0.8)';
	ctx.lineWidth = 4;
	ctx.beginPath();
	ctx.moveTo(0, -size * 0.2);
	ctx.lineTo(size * 0.2, 0);
	ctx.lineTo(0, size * 0.2);
	ctx.lineTo(-size * 0.2, 0);
	ctx.closePath();
	ctx.stroke();
	ctx.strokeStyle = 'rgba(26,115,232,0.9)';
	ctx.lineWidth = 3;
	ctx.beginPath();
	ctx.moveTo(0, -size * 0.095);
	ctx.lineTo(size * 0.085, size * 0.06);
	ctx.lineTo(-size * 0.085, size * 0.06);
	ctx.closePath();
	ctx.stroke();
	// 径向短刻线
	ctx.strokeStyle = 'rgba(75,139,245,0.55)';
	ctx.lineWidth = 2.5;
	for (let i = 0; i < 16; i++) {
		const a = (i / 16) * Math.PI * 2 + Math.PI / 32;
		const r0 = size * 0.26;
		const r1 = size * (i % 4 === 0 ? 0.345 : 0.3);
		ctx.beginPath();
		ctx.moveTo(Math.cos(a) * r0, Math.sin(a) * r0);
		ctx.lineTo(Math.cos(a) * r1, Math.sin(a) * r1);
		ctx.stroke();
	}
	ctx.restore();
	// 四角基准标记
	ctx.strokeStyle = 'rgba(75,139,245,0.45)';
	ctx.lineWidth = 2.5;
	for (const [sx, sy] of [
		[1, 1],
		[-1, 1],
		[1, -1],
		[-1, -1],
	]) {
		const x = cx + sx * size * 0.4;
		const y = cy + sy * size * 0.4;
		ctx.beginPath();
		ctx.moveTo(x, y);
		ctx.lineTo(x - sx * size * 0.05, y);
		ctx.moveTo(x, y);
		ctx.lineTo(x, y - sy * size * 0.05);
		ctx.stroke();
	}
	// 底部 ID 小方块阵
	ctx.fillStyle = 'rgba(90,152,250,0.5)';
	for (let i = 0; i < 10; i++) {
		ctx.fillRect(size * (0.3 + i * 0.036), size * 0.9, size * 0.02, size * 0.02);
	}
	// 细网格点(极淡)
	ctx.fillStyle = 'rgba(90,152,250,0.12)';
	for (let gx = 0; gx < 22; gx++) {
		for (let gy = 0; gy < 22; gy++) {
			const x = size * (0.16 + gx * 0.032);
			const y = size * (0.16 + gy * 0.032);
			if (Math.abs(x - cx) < size * 0.24 && Math.abs(y - cy) < size * 0.24) continue;
			ctx.fillRect(x, y, 1.6, 1.6);
		}
	}
	return { canvas, ctx };
}

function paintGpuSubstrate(size = 512): Canvas2D {
	const { canvas, ctx } = makeCanvas(size, size);
	ctx.clearRect(0, 0, size, size);
	ctx.strokeStyle = 'rgba(170,182,196,0.5)';
	ctx.lineWidth = 2;
	ctx.setLineDash([10, 8]);
	ctx.strokeRect(size * 0.015, size * 0.015, size * 0.97, size * 0.97);
	ctx.setLineDash([]);
	// 封装脚位一圈小点
	ctx.fillStyle = 'rgba(190,200,212,0.35)';
	const n = 34;
	for (let i = 0; i < n; i++) {
		const t = (i + 0.5) / n;
		ctx.fillRect(size * 0.045, size * (0.045 + t * 0.91), 3, 6);
		ctx.fillRect(size * 0.945, size * (0.045 + t * 0.91), 3, 6);
		ctx.fillRect(size * (0.045 + t * 0.91), size * 0.045, 6, 3);
		ctx.fillRect(size * (0.045 + t * 0.91), size * 0.945, 6, 3);
	}
	ctx.fillStyle = 'rgba(178,190,204,0.55)';
	ctx.font = '600 20px ui-monospace, monospace';
	ctx.fillText('GPU-A1', size * 0.08, size * 0.12);
	ctx.fillText('BGA-1200', size * 0.08, size * 0.16);
	ctx.fillText('SKIPPER-STT', size * 0.6, size * 0.12);
	ctx.fillText('LOCAL  INF', size * 0.6, size * 0.16);
	// 倒角标记
	ctx.beginPath();
	ctx.arc(size * 0.07, size * 0.9, size * 0.014, 0, Math.PI * 2);
	ctx.fill();
	ctx.strokeStyle = 'rgba(170,182,196,0.4)';
	ctx.beginPath();
	ctx.arc(size * 0.5, size * 0.5, size * 0.34, 0, Math.PI * 2);
	ctx.setLineDash([6, 14]);
	ctx.stroke();
	return { canvas, ctx };
}

/** 芯片顶面激光刻字(浅色小字 + 细网纹), 提升精密感 */
function paintChipEtch(size = 512): Canvas2D {
	const { canvas, ctx } = makeCanvas(size, size);
	ctx.clearRect(0, 0, size, size);
	// 细网纹(激光织构)
	ctx.strokeStyle = 'rgba(190,202,216,0.10)';
	ctx.lineWidth = 1;
	for (let i = 0; i <= 32; i++) {
		const t = (i / 32) * size;
		ctx.beginPath();
		ctx.moveTo(t, 0);
		ctx.lineTo(t, size);
		ctx.stroke();
		ctx.beginPath();
		ctx.moveTo(0, t);
		ctx.lineTo(size, t);
		ctx.stroke();
	}
	ctx.fillStyle = 'rgba(206,216,228,0.62)';
	ctx.font = '600 34px ui-monospace, SFMono-Regular, Menlo, monospace';
	ctx.fillText('SKIPPER-STT', size * 0.08, size * 0.16);
	ctx.font = '600 22px ui-monospace, monospace';
	ctx.fillText('LOCAL SPEECH ENGINE · BGA-1200', size * 0.08, size * 0.235);
	ctx.fillText('LOT 2026-12 · MADE IN LAB', size * 0.08, size * 0.95);
	// 角标
	ctx.strokeStyle = 'rgba(200,212,226,0.4)';
	ctx.lineWidth = 3;
	ctx.beginPath();
	ctx.moveTo(size * 0.86, size * 0.1);
	ctx.lineTo(size * 0.94, size * 0.1);
	ctx.lineTo(size * 0.94, size * 0.2);
	ctx.stroke();
	return { canvas, ctx };
}

/** 电容顶面: 深色盘 + 十字压痕 + 外圈 */
function paintCapTop(size = 128): Canvas2D {
	const { canvas, ctx } = makeCanvas(size, size);
	ctx.fillStyle = '#3c434c';
	ctx.fillRect(0, 0, size, size);
	const g = ctx.createRadialGradient(size * 0.42, size * 0.38, size * 0.05, size * 0.5, size * 0.5, size * 0.72);
	g.addColorStop(0, 'rgba(255,255,255,0.10)');
	g.addColorStop(0.55, 'rgba(0,0,0,0)');
	g.addColorStop(1, 'rgba(0,0,0,0.35)');
	ctx.fillStyle = g;
	ctx.fillRect(0, 0, size, size);
	// 十字压痕
	ctx.strokeStyle = 'rgba(255,255,255,0.20)';
	ctx.lineWidth = size * 0.035;
	ctx.beginPath();
	ctx.moveTo(size * 0.22, size * 0.22);
	ctx.lineTo(size * 0.78, size * 0.78);
	ctx.moveTo(size * 0.78, size * 0.22);
	ctx.lineTo(size * 0.22, size * 0.78);
	ctx.stroke();
	ctx.strokeStyle = 'rgba(0,0,0,0.30)';
	ctx.lineWidth = size * 0.012;
	ctx.stroke();
	// 外圈 + 极性扇形
	ctx.strokeStyle = 'rgba(235,242,250,0.22)';
	ctx.lineWidth = size * 0.022;
	ctx.beginPath();
	ctx.arc(size * 0.5, size * 0.5, size * 0.42, 0, Math.PI * 2);
	ctx.stroke();
	ctx.fillStyle = 'rgba(12,15,19,0.55)';
	ctx.beginPath();
	ctx.moveTo(size * 0.5, size * 0.5);
	ctx.arc(size * 0.5, size * 0.5, size * 0.42, -0.45, -0.05);
	ctx.closePath();
	ctx.fill();
	return { canvas, ctx };
}

function paintCpuEtch(size = 256): Canvas2D {
	const { canvas, ctx } = makeCanvas(size, size);
	ctx.clearRect(0, 0, size, size);
	ctx.strokeStyle = 'rgba(30,34,40,0.55)';
	ctx.lineWidth = 2.4;
	ctx.strokeRect(size * 0.06, size * 0.06, size * 0.88, size * 0.88);
	ctx.lineWidth = 1.6;
	ctx.beginPath();
	ctx.arc(size * 0.5, size * 0.5, size * 0.36, 0, Math.PI * 2);
	ctx.stroke();
	ctx.font = '600 17px ui-monospace, monospace';
	ctx.fillStyle = 'rgba(30,34,40,0.5)';
	ctx.fillText('SKIPPER-STT', size * 0.1, size * 0.16);
	ctx.fillText('SoC 4nm', size * 0.62, size * 0.87);
	ctx.fillText('LOCAL INF', size * 0.1, size * 0.87);
	// 微刻线阵列
	ctx.strokeStyle = 'rgba(30,34,40,0.22)';
	for (let i = 0; i < 8; i++) {
		ctx.beginPath();
		ctx.moveTo(size * 0.2, size * (0.26 + i * 0.025));
		ctx.lineTo(size * 0.8, size * (0.26 + i * 0.025));
		ctx.stroke();
	}
	return { canvas, ctx };
}

function paintFanSmear(size = 512): Canvas2D {
	const { canvas, ctx } = makeCanvas(size, size);
	ctx.clearRect(0, 0, size, size);
	const cx = size / 2;
	let seed = 99;
	const rnd = (): number => {
		seed = (seed * 1664525 + 1013904223) >>> 0;
		return seed / 4294967296;
	};
	for (let i = 0; i < 260; i++) {
		const a0 = rnd() * Math.PI * 2;
		const sweep = 0.35 + rnd() * 1.2;
		const r = size * (0.18 + rnd() * 0.3);
		ctx.strokeStyle = `rgba(150,175,210,${0.025 + rnd() * 0.09})`;
		ctx.lineWidth = 0.8 + rnd() * 2.6;
		ctx.beginPath();
		ctx.arc(cx, cx, r, a0, a0 + sweep);
		ctx.stroke();
	}
	// 外缘与内缘淡环
	for (const r of [0.46, 0.2]) {
		ctx.strokeStyle = 'rgba(150,175,210,0.06)';
		ctx.lineWidth = 8;
		ctx.beginPath();
		ctx.arc(cx, cx, size * r, 0, Math.PI * 2);
		ctx.stroke();
	}
	return { canvas, ctx };
}

function paintBatteryLabel(size = 512): Canvas2D {
	const { canvas, ctx } = makeCanvas(size, size / 2);
	ctx.fillStyle = '#22262c';
	ctx.fillRect(0, 0, size, size / 2);
	for (let i = 0; i < 40; i++) {
		ctx.fillStyle = i % 2 === 0 ? 'rgba(255,255,255,0.02)' : 'rgba(0,0,0,0.03)';
		ctx.fillRect((i / 40) * size, 0, size / 40, size / 2);
	}
	ctx.fillStyle = 'rgba(12,14,17,0.5)';
	ctx.fillRect(0, size * 0.16, size, size * 0.2);
	ctx.fillStyle = 'rgba(170,182,196,0.55)';
	ctx.font = '600 26px ui-monospace, monospace';
	ctx.fillText('Li-ion  CELL  3.85V', size * 0.06, size * 0.3);
	ctx.fillStyle = 'rgba(170,182,196,0.28)';
	ctx.font = '600 16px ui-monospace, monospace';
	ctx.fillText('SJTU-SKIPPER · DO NOT PUNCTURE', size * 0.06, size * 0.44);
	// 条形码暗示
	for (let i = 0; i < 26; i++) {
		const w = 1 + (i % 3);
		ctx.fillStyle = 'rgba(170,182,196,0.35)';
		ctx.fillRect(size * 0.7 + i * 5, size * 0.06, w, size * 0.08);
	}
	return { canvas, ctx };
}

/** 冷色工业环境贴图(equirect, DataTexture; 由 three 内部 PMREM 化) */
function makeEnvTexture(): THREE.DataTexture {
	const w = 256;
	const h = 128;
	const data = new Uint8Array(w * h * 4);
	const put = (x: number, y: number, r: number, g: number, b: number): void => {
		const i = (y * w + x) * 4;
		data[i] = Math.min(255, Math.round(r));
		data[i + 1] = Math.min(255, Math.round(g));
		data[i + 2] = Math.min(255, Math.round(b));
		data[i + 3] = 255;
	};
	for (let y = 0; y < h; y++) {
		const v = y / (h - 1);
		for (let x = 0; x < w; x++) {
			const u = x / (w - 1);
			// 自上而下的冷色渐变
			let r = 76 - 66 * v;
			let g = 92 - 79 * v;
			let b = 114 - 100 * v;
			// 顶部灯带(4 条)
			for (const [u0, u1] of [
				[0.06, 0.17],
				[0.31, 0.4],
				[0.56, 0.65],
				[0.81, 0.9],
			]) {
				if (u > u0 && u < u1 && v > 0.05 && v < 0.1) {
					const k = Math.sin(((v - 0.05) / 0.05) * Math.PI) * 0.9;
					r += 125 * k;
					g += 142 * k;
					b += 158 * k;
				}
			}
			// 侧向亮带(通风口方向的冷光)
			if (u > 0.44 && u < 0.47 && v > 0.26 && v < 0.5) {
				const k = Math.sin(((v - 0.26) / 0.24) * Math.PI);
				r += 40 * k;
				g += 48 * k;
				b += 58 * k;
			}
			// Skipper 蓝反射条
			if (u > 0.7 && u < 0.725 && v > 0.3 && v < 0.38) {
				r += 8;
				g += 52;
				b += 128;
			}
			put(x, y, r, g, b);
		}
	}
	const tex = new THREE.DataTexture(data, w, h, THREE.RGBAFormat);
	tex.mapping = THREE.EquirectangularReflectionMapping;
	tex.colorSpace = THREE.SRGBColorSpace;
	tex.magFilter = THREE.LinearFilter;
	tex.minFilter = THREE.LinearFilter;
	tex.generateMipmaps = false;
	tex.needsUpdate = true;
	return tex;
}

export function createMaterials(layout: LaptopLayout): LaptopMaterials {
	const pcbCanvas = paintPcb(layout);
	const brushed = paintBrushed();
	const gpuDecal = paintGpuDecal();
	const gpuSub = paintGpuSubstrate();
	const cpuEtch = paintCpuEtch();
	const smear = paintFanSmear();
	const batLabel = paintBatteryLabel();
	const chipEtch = paintChipEtch();
	const capTopPaint = paintCapTop();

	const textures: THREE.Texture[] = [];
	const reg = <T extends THREE.Texture>(t: T): T => {
		textures.push(t);
		return t;
	};
	const pcbTopTex = reg(canvasTexture(pcbCanvas, { anisotropy: 8 }));
	const brushedTex = reg(canvasTexture(brushed, { anisotropy: 4 }));
	brushedTex.wrapS = THREE.RepeatWrapping;
	brushedTex.wrapT = THREE.RepeatWrapping;
	brushedTex.repeat.set(4, 4);
	const gpuDecalTex = reg(canvasTexture(gpuDecal, { srgb: true, anisotropy: 4 }));
	const gpuSubTex = reg(canvasTexture(gpuSub, { srgb: true, anisotropy: 4 }));
	const cpuEtchTex = reg(canvasTexture(cpuEtch, { srgb: true, anisotropy: 4 }));
	const smearTex = reg(canvasTexture(smear, { srgb: true, anisotropy: 2 }));
	const batLabelTex = reg(canvasTexture(batLabel, { srgb: true, anisotropy: 2 }));
	const chipEtchTex = reg(canvasTexture(chipEtch, { srgb: true, anisotropy: 4 }));
	const capTopTex = reg(canvasTexture(capTopPaint, { srgb: true, anisotropy: 4 }));
	const env = makeEnvTexture();
	textures.push(env);

	const standard = (opts: THREE.MeshStandardMaterialParameters): THREE.MeshStandardMaterial =>
		new THREE.MeshStandardMaterial({ envMapIntensity: 1.0, ...opts });

	const materials: Omit<LaptopMaterials, 'dispose'> = {
		pcbTop: standard({ map: pcbTopTex, roughness: 0.6, metalness: 0.18, envMapIntensity: 0.7 }),
		pcbBody: standard({ color: PALETTE.pcbBody, roughness: 0.78, metalness: 0.12 }),
		via: standard({ color: 0x8f979f, roughness: 0.35, metalness: 0.85 }),
		trace: new THREE.ShaderMaterial({
			uniforms: {
				uTime: { value: 0 },
				uIntensity: { value: 0.55 },
				uDensity: { value: 1.0 },
				uSpeed: { value: 1.0 },
				uColor: { value: new THREE.Color(PALETTE.accentGlow) },
				uColorDeep: { value: new THREE.Color(PALETTE.accent) },
			},
			vertexShader: /* glsl */ `
				attribute float aU;
				attribute float aSide;
				attribute float aSeed;
				varying float vU;
				varying float vSide;
				varying float vSeed;
				void main() {
					vU = aU;
					vSide = aSide;
					vSeed = aSeed;
					gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
				}
			`,
			fragmentShader: /* glsl */ `
				uniform float uTime;
				uniform float uIntensity;
				uniform float uDensity;
				uniform float uSpeed;
				uniform vec3 uColor;
				uniform vec3 uColorDeep;
				varying float vU;
				varying float vSide;
				varying float vSeed;

				float pulse(float u, float k, float speed, float w) {
					float phase = fract(u * k - uTime * speed + vSeed * 13.0);
					float d = min(phase, 1.0 - phase);
					// 核心 + 拖尾
					float core = smoothstep(w, 0.0, d);
					float tail = smoothstep(w * 3.4, 0.0, d) * 0.35;
					return core + tail;
				}

				void main() {
					float edge = smoothstep(1.0, 0.35, abs(vSide));
					float k1 = mix(1.2, 2.8, fract(vSeed * 7.13)) * uDensity;
					float k2 = k1 * 0.5;
					float spd = mix(0.34, 0.6, fract(vSeed * 3.71)) * uSpeed;
					float p1 = pulse(vU, k1, spd, 0.085);
					float p2 = pulse(vU, k2, spd * 0.63, 0.06) * 0.6;
					float base = 0.3 + 0.1 * fract(vSeed * 5.1);
					vec3 col = mix(uColorDeep, uColor, clamp(p1 + p2, 0.0, 1.0));
					col *= base + (p1 + p2) * uIntensity * 1.8;
					gl_FragColor = vec4(col * edge, 1.0);
					#include <colorspace_fragment>
				}
			`,
			transparent: true,
			depthWrite: false,
			blending: THREE.AdditiveBlending,
			// 走线带是薄片, 绕序可能朝下: 双面渲染避免被背面剔除
			side: THREE.DoubleSide,
			fog: false,
		}),
		gpuSubstrate: standard({ color: 0x14181d, roughness: 0.5, metalness: 0.35 }),
	gpuRim: new THREE.MeshBasicMaterial({
		color: 0x1a73e8,
		transparent: true,
		opacity: 0.2,
		blending: THREE.AdditiveBlending,
		depthWrite: false,
		toneMapped: false,
		side: THREE.DoubleSide,
	}),
		gpuDie: standard({ color: 0x1c232c, roughness: 0.34, metalness: 0.55 }),
		gpuSpreader: standard({ color: 0x2a3038, roughness: 0.38, metalness: 0.7 }),
	gpuEtch: new THREE.MeshBasicMaterial({
		map: chipEtchTex,
		transparent: true,
		opacity: 0.55,
		depthWrite: false,
		toneMapped: false,
	}),
		gpuDecal: new THREE.MeshBasicMaterial({
			map: gpuDecalTex,
			transparent: true,
			opacity: 0.72,
			blending: THREE.AdditiveBlending,
			depthWrite: false,
			toneMapped: false,
		}),
		gpuSubDecal: new THREE.MeshBasicMaterial({
			map: gpuSubTex,
			transparent: true,
			opacity: 0.75,
			depthWrite: false,
			toneMapped: false,
			color: 0xaab4c0,
		}),
		cpuLid: standard({ color: PALETTE.alu, roughness: 0.26, metalness: 0.96, envMapIntensity: 1.1 }),
		cpuEtch: new THREE.MeshBasicMaterial({
			map: cpuEtchTex,
			transparent: true,
			opacity: 0.6,
			depthWrite: false,
			toneMapped: true,
		}),
		pkgSmd: standard({ color: 0x1a1e24, roughness: 0.55, metalness: 0.3 }),
		vramBody: standard({ color: 0x171b20, roughness: 0.55, metalness: 0.3 }),
		vramFace: standard({ color: 0x2b323b, roughness: 0.35, metalness: 0.55 }),
		capBody: standard({ color: PALETTE.silver, roughness: 0.32, metalness: 0.88, envMapIntensity: 1.0 }),
		capTop: standard({ map: capTopTex, color: 0xffffff, roughness: 0.46, metalness: 0.62 }),
		inductorBody: standard({ color: 0x111417, roughness: 0.74, metalness: 0.15 }),
		inductorTerminal: standard({ color: PALETTE.silver, roughness: 0.3, metalness: 0.9 }),
		mosfet: standard({ color: 0x8a929b, roughness: 0.34, metalness: 0.85 }),
		smdBody: standard({ color: 0x161a1f, roughness: 0.6, metalness: 0.25 }),
		smdPad: standard({ color: 0x9aa2ab, roughness: 0.35, metalness: 0.85 }),
		batteryPlate: standard({ color: 0x0c0f12, roughness: 0.8, metalness: 0.2 }),
		batteryGroove: standard({ color: 0x272d35, roughness: 0.55, metalness: 0.5 }),
		batteryCell: standard({ color: 0x2a2f36, roughness: 0.5, metalness: 0.55 }),
		batteryLabel: standard({ map: batLabelTex, roughness: 0.6, metalness: 0.2 }),
		batteryTab: standard({ color: PALETTE.silver, roughness: 0.3, metalness: 0.9 }),
		ssdPcb: standard({ color: 0x12161b, roughness: 0.65, metalness: 0.2 }),
		ssdChip: standard({ color: 0x1b2027, roughness: 0.5, metalness: 0.3 }),
		connectorBody: standard({ color: 0x14171b, roughness: 0.62, metalness: 0.3 }),
		connectorPin: standard({ color: 0xb6bdc5, roughness: 0.32, metalness: 0.92 }),
		screw: standard({ color: 0x9aa1a9, roughness: 0.36, metalness: 0.9 }),
		chassisFloor: standard({ color: 0x0b0e12, roughness: 0.88, metalness: 0.15 }),
	chassisWall: standard({ map: brushedTex, color: 0x5a626c, roughness: 0.62, metalness: 0.5, envMapIntensity: 0.7 }),
		standoff: standard({ color: 0x3d434b, roughness: 0.5, metalness: 0.7 }),
		heatpipe: standard({ color: 0xc6cbd1, roughness: 0.2, metalness: 0.98, envMapIntensity: 1.2 }),
		fin: standard({ color: 0xaeb5bd, roughness: 0.3, metalness: 0.92 }),
		fanHousing: standard({ color: 0x232830, roughness: 0.44, metalness: 0.72 }),
		fanBlade: standard({ color: 0x2e343d, roughness: 0.46, metalness: 0.38, side: THREE.DoubleSide }),
		fanBladeGhost: new THREE.MeshBasicMaterial({
			color: 0x6f8fbf,
			transparent: true,
			opacity: 0.08,
			blending: THREE.AdditiveBlending,
			depthWrite: false,
			side: THREE.DoubleSide,
			toneMapped: false,
		}),
		fanSmear: new THREE.MeshBasicMaterial({
			map: smearTex,
			transparent: true,
			opacity: 0.05,
			blending: THREE.AdditiveBlending,
			depthWrite: false,
			toneMapped: false,
		}),
		deckAlu: standard({ map: brushedTex, roughness: 0.42, metalness: 0.84, envMapIntensity: 0.7, color: 0xdfe3e7 }),
		deckInner: standard({ map: brushedTex, roughness: 0.5, metalness: 0.8, color: 0x9fa6ae }),
		key: standard({ color: 0x15181c, roughness: 0.5, metalness: 0.22 }),
		touchpad: standard({ color: 0x2e343b, roughness: 0.42, metalness: 0.55 }),
		hinge: standard({ color: 0x24292f, roughness: 0.42, metalness: 0.75 }),
		rubber: standard({ color: PALETTE.rubber, roughness: 0.9, metalness: 0.05 }),
		dust: new THREE.ShaderMaterial({
			uniforms: {
				uTime: { value: 0 },
				uOpacity: { value: 0.26 },
				uSize: { value: 1.15 },
				uColor: { value: new THREE.Color(0xa8c0dc) },
			},
			vertexShader: /* glsl */ `
				attribute float aSeed;
				uniform float uTime;
				uniform float uSize;
				varying float vSeed;
				varying float vFade;
				void main() {
					vSeed = aSeed;
					vec3 p = position;
					p.x += sin(uTime * 0.11 + aSeed * 19.0) * 0.55;
					p.y += sin(uTime * 0.07 + aSeed * 31.0) * 0.3;
					p.z += cos(uTime * 0.09 + aSeed * 13.0) * 0.55;
					vec4 mv = modelViewMatrix * vec4(p, 1.0);
					float dist = -mv.z;
					vFade = smoothstep(60.0, 12.0, dist) * smoothstep(0.4, 2.2, dist);
					gl_PointSize = uSize * (0.7 + fract(aSeed * 7.31) * 0.8) * (16.0 / max(dist, 1.0));
					gl_Position = projectionMatrix * mv;
				}
			`,
			fragmentShader: /* glsl */ `
				uniform float uTime;
				uniform float uOpacity;
				uniform vec3 uColor;
				varying float vSeed;
				varying float vFade;
				void main() {
					vec2 d = gl_PointCoord - 0.5;
					float a = smoothstep(0.5, 0.06, length(d));
					// 极细尘埃: 亮度随距离衰减即可, 不做闪烁(避免读成星空)
					gl_FragColor = vec4(uColor, a * vFade * uOpacity);
					#include <colorspace_fragment>
				}
			`,
			transparent: true,
			depthWrite: false,
			blending: THREE.AdditiveBlending,
			// 走线带是薄片, 绕序可能朝下: 双面渲染避免被背面剔除
			side: THREE.DoubleSide,
			fog: false,
		}),
		env,
	};

	const allMaterials = Object.values(materials) as THREE.Material[];
	return {
		...materials,
		dispose(): void {
			for (const texture of textures) texture.dispose();
			for (const material of allMaterials) material.dispose();
		},
	};
}
