/**
 * world/laptop-internals 截图脚本(验证用, 非演示产物)
 *
 * 依赖 playwright-core(bun add -d playwright-core) + 已缓存的 chromium。
 *   cd presentation && bun run dev      # 另开一个终端, dev server 在 5180
 *   DISPLAY=:10 node scripts/shots-world-laptop.mjs            # 真实 GPU(头浏览器)
 *   HEADED=0 node scripts/shots-world-laptop.mjs               # swiftshader 软件渲染
 *   W=960 H=540 node scripts/shots-world-laptop.mjs fly-1      # 只跑指定镜头
 * 输出: docs/shots/world-laptop/<name>.png + renderer-info.json
 */
import { chromium } from 'playwright-core';
import { mkdirSync, writeFileSync } from 'node:fs';

const EXE = process.env.CHROME_PATH ?? '/home/ithea/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome';
const OUT = '/home/ithea/projects/SJTU-Skipper/presentation/docs/shots/world-laptop';
const BASE = 'http://127.0.0.1:5180/dev/laptop.html';
const W = Number(process.env.W ?? 1920);
const H = Number(process.env.H ?? 1080);
const subset = process.argv[2];
const HEADED = process.env.HEADED !== '0';

const shots = [
	{ name: 'fly-0', q: 'p=0&load=0.25' },
	{ name: 'deck', q: 'p=0.025&load=0.3' },
	{ name: 'entry', q: 'p=0.075&load=0.3' },
	{ name: 'corridor', q: 'p=0.22&load=0.3' },
	{ name: 'fly-03', q: 'p=0.3&load=0.35' },
	{ name: 'fanpass', q: 'p=0.58&load=0.6' },
	{ name: 'fly-06', q: 'p=0.6&load=0.5' },
	{ name: 'fly-1', q: 'p=1&load=0.35' },
	{ name: 'fans-close', q: 'view=fans&load=0.9' },
	{ name: 'gpu-load-high', q: 'p=1&load=1' },
	{ name: 'overview', q: 'view=overview&load=0.3' },
	{ name: 'top', q: 'view=top&shell=0&load=0.3' },
];

mkdirSync(OUT, { recursive: true });

const browser = await chromium.launch({
	executablePath: EXE,
	headless: !HEADED,
	args: HEADED
		? ['--ignore-gpu-blocklist', '--enable-unsafe-swiftshader', '--window-size=1920,1080']
		: ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist', '--disable-dev-shm-usage'],
});
const page = await browser.newPage({ viewport: { width: W, height: H }, deviceScaleFactor: 1 });
const consoleMsgs = [];
page.on('console', (msg) => {
	if (msg.type() === 'error' || msg.type() === 'warning') consoleMsgs.push(`${msg.type()}: ${msg.text()}`);
});
page.on('pageerror', (err) => consoleMsgs.push(`pageerror: ${err.message}`));

const tLoad = Date.now();
await page.goto(`${BASE}?dpr=1&hud=0&p=1&load=0.35`, { waitUntil: 'domcontentloaded', timeout: 120000 });
await page.waitForFunction(() => Boolean(window.__laptop), null, { timeout: 120000 });
await page.waitForTimeout(600);
console.log(`page ready in ${Date.now() - tLoad}ms (viewport ${W}x${H})`);

async function ensureReady() {
	for (let i = 0; i < 30; i++) {
		const ok = await page.evaluate(() => Boolean(window.__laptop)).catch(() => false);
		if (ok) return true;
		await page.waitForTimeout(400);
	}
	return false;
}

const applyState = (q) =>
	page.evaluate((query) => {
		const l = window.__laptop;
		const params = new URLSearchParams(query);
		if (params.has('view')) l.view(params.get('view'));
		else if (params.has('p')) l.setP(Number(params.get('p')));
		l.shell(!params.has('shell') || params.get('shell') !== '0');
		l.setLoad(Number(params.get('load') ?? 0));
	}, q);

const readInfo = () =>
	page.evaluate(() => {
		const l = window.__laptop;
		l.frame();
		const cv = document.getElementById('c');
		const tmp = document.createElement('canvas');
		tmp.width = cv.width;
		tmp.height = cv.height;
		const g = tmp.getContext('2d');
		g.drawImage(cv, 0, 0);
		const data = g.getImageData(0, 0, tmp.width, tmp.height).data;
		let sum = 0;
		let n = 0;
		let clipped = 0;
		let dark = 0;
		let max = 0;
		for (let i = 0; i < data.length; i += 4 * 5) {
			const v = data[i] * 0.2126 + data[i + 1] * 0.7152 + data[i + 2] * 0.0722;
			sum += v;
			n++;
			if (v > 248) clipped++;
			if (v < 6) dark++;
			if (v > max) max = v;
		}
		// 3x3 区域亮度(排查构图明暗分布)
		const grid = [];
		for (let gy = 0; gy < 3; gy++) {
			for (let gx = 0; gx < 3; gx++) {
				let gs = 0;
				let gn = 0;
				const x0 = Math.floor((gx * tmp.width) / 3);
				const x1 = Math.floor(((gx + 1) * tmp.width) / 3);
				const y0 = Math.floor((gy * tmp.height) / 3);
				const y1 = Math.floor(((gy + 1) * tmp.height) / 3);
				for (let y = y0; y < y1; y += 6) {
					for (let x = x0; x < x1; x += 6) {
						const i = (y * tmp.width + x) * 4;
						gs += data[i] * 0.2126 + data[i + 1] * 0.7152 + data[i + 2] * 0.0722;
						gn++;
					}
				}
				grid.push(Math.round(gs / gn));
			}
		}
		return {
			lumaMean: Number((sum / n).toFixed(2)),
			clippedPct: Number(((clipped / n) * 100).toFixed(2)),
			darkPct: Number(((dark / n) * 100).toFixed(1)),
			lumaMax: Number(max.toFixed(1)),
			grid,
			stats: l.stats(),
		};
	});

async function capture(shot) {
	await ensureReady();
	await applyState(shot.q);
	await page.waitForTimeout(1700);
	const info = await readInfo();
	await page.screenshot({ path: `${OUT}/${shot.name}.png`, timeout: 90000 });
	return info;
}

const results = [];
for (const shot of shots) {
	if (subset && !shot.name.includes(subset)) continue;
	let done = null;
	let lastErr = '';
	for (let attempt = 1; attempt <= 4 && !done; attempt++) {
		const t0 = Date.now();
		try {
			done = { attempt, ms: Date.now() - t0, ...(await capture(shot)) };
		} catch (err) {
			lastErr = `${err.message}`.split('\n')[0];
			await page.waitForTimeout(800);
		}
	}
	if (done) {
		results.push({ name: shot.name, q: shot.q, ...done, console: consoleMsgs.slice(-4) });
		console.log(
			`${shot.name}: calls=${done.stats.calls} tris=${done.stats.triangles} luma=${done.lumaMean} clip=${done.clippedPct}% dark=${done.darkPct}% max=${done.lumaMax} grid=${JSON.stringify(done.grid)}`,
		);
	} else {
		console.log(`${shot.name}: FAILED ${lastErr}`);
		results.push({ name: shot.name, error: lastErr });
	}
}

writeFileSync(`${OUT}/renderer-info.json`, JSON.stringify(results, null, 2));
if (consoleMsgs.length) console.log('console(last):', consoleMsgs.slice(-6).join(' | ').slice(0, 400));
await browser.close();
