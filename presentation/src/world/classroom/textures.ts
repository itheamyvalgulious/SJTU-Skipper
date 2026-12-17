import * as THREE from 'three';

function canvas(w: number, h: number): { c: HTMLCanvasElement; ctx: CanvasRenderingContext2D } {
	const c = document.createElement('canvas');
	c.width = w;
	c.height = h;
	const ctx = c.getContext('2d');
	if (!ctx) throw new Error('[classroom] 无法创建 2D canvas 上下文');
	return { c, ctx };
}

/** 假体积光片: 两端与两侧淡出的白色渐变(alpha) */
export function makeGodRayTexture(): THREE.CanvasTexture {
	const { c, ctx } = canvas(64, 256);
	const img = ctx.createImageData(64, 256);
	for (let y = 0; y < 256; y++) {
		const fy = Math.sin((y / 255) * Math.PI) ** 1.4;
		for (let x = 0; x < 64; x++) {
			const fx = Math.sin((x / 63) * Math.PI) ** 1.2;
			const a = Math.max(0, Math.min(255, Math.round(fx * fy * 255)));
			const i = (y * 64 + x) * 4;
			img.data[i] = 255;
			img.data[i + 1] = 255;
			img.data[i + 2] = 255;
			img.data[i + 3] = a;
		}
	}
	ctx.putImageData(img, 0, 0);
	const tex = new THREE.CanvasTexture(c);
	tex.wrapS = THREE.ClampToEdgeWrapping;
	tex.wrapT = THREE.ClampToEdgeWrapping;
	tex.needsUpdate = true;
	return tex;
}

/** 投影幕布亮度衰减: 中心白 → 边缘灰(配合 MultiplyBlending) */
export function makeScreenVignetteTexture(): THREE.CanvasTexture {
	const size = 256;
	const { c, ctx } = canvas(size, size);
	const g = ctx.createRadialGradient(size / 2, size / 2, size * 0.08, size / 2, size / 2, size * 0.72);
	g.addColorStop(0, '#ffffff');
	g.addColorStop(0.55, '#e2e6ea');
	g.addColorStop(1, '#8f979f');
	ctx.fillStyle = g;
	ctx.fillRect(0, 0, size, size);
	const tex = new THREE.CanvasTexture(c);
	tex.needsUpdate = true;
	return tex;
}

/** 主角笔记本键盘贴图 */
export function makeKeyboardTexture(): THREE.CanvasTexture {
	const W = 512;
	const H = 256;
	const { c, ctx } = canvas(W, H);
	ctx.fillStyle = '#2a3037';
	ctx.fillRect(0, 0, W, H);
	const cols = 14;
	const rows = 5;
	const padX = 8;
	const padY = 8;
	const kw = (W - padX * 2) / cols;
	const kh = (H - padY * 2) / rows;
	ctx.fillStyle = '#3c434a';
	for (let r = 0; r < rows; r++) {
		const inset = r === 4 ? kw * 2.5 : 0;
		for (let i = 0; i < cols; i++) {
			const x = padX + i * kw + inset * 0.15;
			const w = r === 4 && i > 3 && i < cols - 1 ? kw * 4.2 : kw;
			if (r === 4 && i > 4 && i < cols - 1) continue;
			ctx.fillRect(x + 1.2, padY + r * kh + 1.2, w - 2.4, kh - 2.6);
		}
	}
	const tex = new THREE.CanvasTexture(c);
	tex.colorSpace = THREE.SRGBColorSpace;
	tex.needsUpdate = true;
	return tex;
}

/**
 * 缺省屏幕内容(还没有真实截图时用): 深色底 + 冷灰块 + 一条 Skipper 蓝强调线。
 * 与 1920x1080 界面等价的 16:9 构图。
 */
export function makePlaceholderScreenTexture(variant: 'hero' | 'projector' = 'hero'): THREE.CanvasTexture {
	const W = 960;
	const H = 540;
	const { c, ctx } = canvas(W, H);
	ctx.fillStyle = variant === 'hero' ? '#0f1620' : '#101720';
	ctx.fillRect(0, 0, W, H);
	// 顶部条
	ctx.fillStyle = '#182131';
	ctx.fillRect(0, 0, W, 46);
	ctx.fillStyle = '#2b3648';
	ctx.fillRect(28, 16, 150, 14);
	const grad = ctx.createLinearGradient(28, 0, 74, 0);
	grad.addColorStop(0, '#0b57d0');
	grad.addColorStop(0.6, '#1a73e8');
	grad.addColorStop(1, '#4285f4');
	ctx.fillStyle = grad;
	ctx.fillRect(28, 16, 46, 14);
	// 侧栏
	ctx.fillStyle = '#141c29';
	ctx.fillRect(0, 46, 168, H - 46);
	for (let i = 0; i < 7; i++) {
		ctx.fillStyle = i === 2 ? '#22304a' : '#1a2434';
		ctx.fillRect(16, 70 + i * 34, 136, 22);
	}
	if (variant === 'hero') {
		ctx.fillStyle = '#1b2434';
		ctx.fillRect(196, 74, 736, 120);
		ctx.fillStyle = '#28344a';
		for (let i = 0; i < 5; i++) ctx.fillRect(216 + i * 146, 96, 120, 12);
		ctx.fillStyle = '#202a3c';
		ctx.fillRect(196, 214, 358, 292);
		ctx.fillRect(574, 214, 358, 292);
		ctx.fillStyle = '#2f3b52';
		for (let r = 0; r < 6; r++) {
			ctx.fillRect(216, 244 + r * 40, 300 - r * 18, 10);
			ctx.fillRect(594, 244 + r * 40, 250 - r * 12, 10);
		}
		ctx.fillStyle = '#1a73e8';
		ctx.fillRect(196, 74, 736, 3);
	} else {
		ctx.fillStyle = '#e8ebee';
		ctx.font = '600 54px sans-serif';
		ctx.fillText('SJTU Skipper', 220, 190);
		ctx.fillStyle = '#9aa6b8';
		ctx.font = '30px sans-serif';
		ctx.fillText('用 AI 一节课刷完一学期', 220, 250);
		ctx.fillStyle = '#2f3b52';
		for (let r = 0; r < 6; r++) ctx.fillRect(220, 310 + r * 34, 520 - r * 30, 12);
		ctx.fillStyle = '#0b57d0';
		ctx.fillRect(220, 300, 120, 3);
	}
	const tex = new THREE.CanvasTexture(c);
	tex.colorSpace = THREE.SRGBColorSpace;
	tex.anisotropy = 4;
	tex.needsUpdate = true;
	return tex;
}

export function disposeTextures(...textures: Array<THREE.Texture | null | undefined>): void {
	for (const t of textures) t?.dispose();
}

/** 柔和径向渐变(alpha 由中心向外衰减, RGB=白): 光晕/光池/屏幕反光 */
export function makeSoftRadialTexture(softness = 0.55): THREE.CanvasTexture {
	const size = 256;
	const { c, ctx } = canvas(size, size);
	const g = ctx.createRadialGradient(size / 2, size / 2, size * 0.02, size / 2, size / 2, size * 0.5);
	g.addColorStop(0, 'rgba(255,255,255,1)');
	g.addColorStop(softness, 'rgba(255,255,255,0.45)');
	g.addColorStop(0.82, 'rgba(255,255,255,0.12)');
	g.addColorStop(1, 'rgba(255,255,255,0)');
	ctx.fillStyle = g;
	ctx.fillRect(0, 0, size, size);
	const tex = new THREE.CanvasTexture(c);
	tex.needsUpdate = true;
	return tex;
}

/** 软边矩形(用于光斑/灯池): 四周柔和淡出 */
export function makeSoftRectTexture(featherX = 0.14, featherY = 0.4, diagonal = 0): THREE.CanvasTexture {
	const size = 256;
	const { c, ctx } = canvas(size, size);
	const img = ctx.createImageData(size, size);
	for (let y = 0; y < size; y++) {
		const fy0 = y / (size - 1);
		for (let x = 0; x < size; x++) {
			const fx0 = x / (size - 1);
			// 斜向偏移: 让光斑呈斜条
			const fx = THREE.MathUtils.clamp(fx0 - diagonal * (fy0 - 0.5), 0, 1);
			const ax = Math.min(1, Math.min(fx, 1 - fx) / Math.max(1e-4, featherX));
			const ay = Math.min(1, Math.min(fy0, 1 - fy0) / Math.max(1e-4, featherY));
			const a = Math.pow(Math.min(ax, ay), 1.35);
			const i = (y * size + x) * 4;
			img.data[i] = 255;
			img.data[i + 1] = 255;
			img.data[i + 2] = 255;
			img.data[i + 3] = Math.round(a * 255);
		}
	}
	ctx.putImageData(img, 0, 0);
	const tex = new THREE.CanvasTexture(c);
	tex.needsUpdate = true;
	return tex;
}

/** 接触阴影: 黑色 + 径向 alpha */
export function makeContactShadowTexture(hardness = 0.42): THREE.CanvasTexture {
	const size = 128;
	const { c, ctx } = canvas(size, size);
	const g = ctx.createRadialGradient(size / 2, size / 2, size * 0.03, size / 2, size / 2, size * 0.5);
	g.addColorStop(0, 'rgba(0,0,0,0.85)');
	g.addColorStop(hardness, 'rgba(0,0,0,0.42)');
	g.addColorStop(0.8, 'rgba(0,0,0,0.12)');
	g.addColorStop(1, 'rgba(0,0,0,0)');
	ctx.fillStyle = g;
	ctx.fillRect(0, 0, size, size);
	const tex = new THREE.CanvasTexture(c);
	tex.needsUpdate = true;
	return tex;
}

/**
 * 程序化笔记本屏幕 UI(低对比度, Skipper 风格)。
 * 0/1/2 为浅色系(白/浅蓝灰底 + 灰文本条 + 一条蓝强调), 3 为深色系。
 */
export function makeScreenUiTexture(variant: number): THREE.CanvasTexture {
	const W = 512;
	const H = 288;
	const { c, ctx } = canvas(W, H);
	const dark = variant === 3;
	const bg = dark ? '#111826' : '#f2f4f7';
	const panel = dark ? '#161e2c' : '#ffffff';
	const bar = dark ? '#26324a' : '#d8dde5';
	const barSoft = dark ? '#1e2738' : '#e6e9ee';
	const accent = '#0b57d0';
	ctx.fillStyle = bg;
	ctx.fillRect(0, 0, W, H);
	// 顶栏
	ctx.fillStyle = panel;
	ctx.fillRect(0, 0, W, 26);
	ctx.fillStyle = barSoft;
	ctx.fillRect(10, 9, 46, 8);
	const grad = ctx.createLinearGradient(96, 0, 160, 0);
	grad.addColorStop(0, '#0b57d0');
	grad.addColorStop(0.6, '#1a73e8');
	grad.addColorStop(1, '#4285f4');
	ctx.fillStyle = grad;
	ctx.fillRect(96, 9, 84, 8);
	ctx.fillStyle = barSoft;
	for (let i = 0; i < 3; i++) ctx.fillRect(W - 120 + i * 34, 9, 24, 8);

	if (variant === 0) {
		// 侧栏 + 正文
		ctx.fillStyle = panel;
		ctx.fillRect(0, 26, 96, H - 26);
		ctx.fillStyle = accent;
		ctx.fillRect(8, 44, 80, 12);
		ctx.fillStyle = barSoft;
		for (let i = 0; i < 9; i++) ctx.fillRect(8, 66 + i * 20, 60 + (i % 3) * 12, 10);
		ctx.fillStyle = bar;
		for (let r = 0; r < 9; r++) ctx.fillRect(112, 44 + r * 24, 240 - (r % 4) * 28, 9);
		ctx.fillRect(112, 44, 150, 14);
		ctx.fillStyle = '#ffffff';
		ctx.fillRect(112, 68, 380, 120);
		ctx.fillStyle = barSoft;
		for (let r = 0; r < 5; r++) ctx.fillRect(126, 84 + r * 20, 300 - (r % 3) * 40, 8);
		ctx.fillStyle = accent;
		ctx.fillRect(126, 190, 60, 10);
	} else if (variant === 1) {
		// 卡片网格
		ctx.fillStyle = bar;
		ctx.fillRect(20, 44, 180, 12);
		for (let gy = 0; gy < 3; gy++) {
			for (let gx = 0; gx < 3; gx++) {
				const x = 20 + gx * 162;
				const y = 76 + gy * 68;
				ctx.fillStyle = panel;
				ctx.fillRect(x, y, 146, 56);
				ctx.fillStyle = barSoft;
				ctx.fillRect(x + 10, y + 12, 90 - (gx % 2) * 24, 8);
				ctx.fillRect(x + 10, y + 28, 120 - (gy % 2) * 30, 7);
				if (gx === 0 && gy === 0) {
					ctx.fillStyle = accent;
					ctx.fillRect(x + 10, y + 44, 34, 6);
				}
			}
		}
	} else if (variant === 2) {
		// 图表/笔记
		ctx.fillStyle = bar;
		ctx.fillRect(24, 48, 240, 14);
		ctx.fillStyle = panel;
		ctx.fillRect(24, 76, 464, 96);
		ctx.strokeStyle = accent;
		ctx.lineWidth = 2.4;
		ctx.beginPath();
		for (let i = 0; i <= 20; i++) {
			const x = 40 + (i / 20) * 430;
			const y = 150 - Math.abs(Math.sin(i * 0.42)) * 54 - i * 0.4;
			if (i === 0) ctx.moveTo(x, y);
			else ctx.lineTo(x, y);
		}
		ctx.stroke();
		ctx.fillStyle = bar;
		for (let r = 0; r < 5; r++) ctx.fillRect(24, 188 + r * 18, 300 - (r % 3) * 46, 8);
		ctx.fillStyle = panel;
		ctx.fillRect(340, 188, 148, 78);
		ctx.fillStyle = barSoft;
		for (let r = 0; r < 4; r++) ctx.fillRect(352, 200 + r * 16, 110 - r * 12, 7);
	} else {
		// 深色代码风
		ctx.fillStyle = panel;
		ctx.fillRect(0, 26, 78, H - 26);
		ctx.fillStyle = barSoft;
		for (let i = 0; i < 11; i++) ctx.fillRect(8, 40 + i * 20, 50 + (i % 3) * 8, 9);
		ctx.fillStyle = bar;
		for (let r = 0; r < 12; r++) {
			const indent = (r % 4) * 14;
			ctx.fillRect(94 + indent, 42 + r * 19, 300 - (r % 5) * 34, 8);
		}
		ctx.fillStyle = accent;
		ctx.fillRect(94, 42, 120, 8);
		ctx.fillRect(108, 118, 90, 8);
	}

	// 顶部高光带(屏幕玻璃反光)
	const gloss = ctx.createLinearGradient(0, 0, W, H * 0.6);
	gloss.addColorStop(0, 'rgba(255,255,255,0.10)');
	gloss.addColorStop(0.35, 'rgba(255,255,255,0.02)');
	gloss.addColorStop(1, 'rgba(255,255,255,0)');
	ctx.fillStyle = gloss;
	ctx.fillRect(0, 0, W, H);

	const tex = new THREE.CanvasTexture(c);
	tex.colorSpace = THREE.SRGBColorSpace;
	tex.anisotropy = 2;
	tex.needsUpdate = true;
	return tex;
}
