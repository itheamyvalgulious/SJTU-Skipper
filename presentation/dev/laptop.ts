/**
 * 笔记本内部世界独立调试页。访问 http://127.0.0.1:5180/dev/laptop.html
 *
 * URL 参数:
 *   p=0..1        直接设置飞行进度(截图用), 例: ?p=0.6
 *   load=0..1     GPU 负载
 *   view=overview|top|fans|gpu|corridor|entry|levels   预设机位
 *   shell=0       隐藏顶盖
 *   hud=0         隐藏 HUD
 *   dpr=1         像素比
 *   play=1        进入后自动播放一次飞行
 */
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { createLaptopInternals, type LaptopInternals } from '../src/world/laptop-internals';

const params = new URLSearchParams(location.search);
const num = (key: string, fallback: number): number => {
	const v = params.get(key);
	const n = v === null ? Number.NaN : Number(v);
	return Number.isFinite(n) ? n : fallback;
};
const flag = (key: string, fallback = false): boolean => {
	const v = params.get(key);
	if (v === null) return fallback;
	return v !== '0' && v !== 'false';
};

const canvas = document.getElementById('c') as HTMLCanvasElement;
const hudEl = document.getElementById('hud') as HTMLDivElement;
const panelEl = document.getElementById('panel') as HTMLDivElement;

const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: false, powerPreference: 'high-performance' });
renderer.setPixelRatio(num('dpr', Math.min(window.devicePixelRatio, 1.5)));
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.0;
renderer.setClearColor(new THREE.Color(0x070a0d), 1);

const camera = new THREE.PerspectiveCamera(45, 16 / 9, 0.05, 500);

/** 飞行/固定机位期间由模块或预设控制相机, 暂停 OrbitControls 的 update 以免抢镜头 */
let flyActive = false;

const laptop: LaptopInternals = createLaptopInternals();
const scene = laptop.scene;

// --- 机位预设 ---
type ViewName = 'overview' | 'top' | 'fans' | 'gpu' | 'corridor' | 'entry' | 'levels';
const endPose = laptop.getFlyPath().endPose;
const views: Record<ViewName, { pos: [number, number, number]; tgt: [number, number, number]; fov?: number }> = {
	overview: { pos: [23.5, 7.2, 15.2], tgt: [-5, 0.6, -1] },
	top: { pos: [1.5, 33, 7], tgt: [0, 0, 0], fov: 40 },
	fans: { pos: [-13.6, 3.9, 14.6], tgt: [-20.5, 1.3, 11.0] },
	// GPU 构图 = 飞行终点机位(与播放结束保持一致)
	gpu: { pos: endPose.position.toArray() as [number, number, number], tgt: endPose.target.toArray() as [number, number, number] },
	corridor: { pos: [4.5, 1.3, -6.2], tgt: [4.5, 1.1, 6.0] },
	entry: { pos: [7.8, 12.9, -15.3], tgt: [6.7, 3.0, -10.2] },
	levels: { pos: [-17, 12.5, 26], tgt: [-2, 2, 4] },
};

function applyView(name: ViewName): void {
	flyActive = true;
	const v = views[name];
	camera.position.set(...v.pos);
	camera.fov = v.fov ?? 45;
	camera.updateProjectionMatrix();
	camera.lookAt(new THREE.Vector3(...v.tgt));
	controls.target.set(...v.tgt);
	controls.update();
}

const controls = new OrbitControls(camera, canvas);
controls.enableDamping = true;
controls.dampingFactor = 0.12;
controls.maxPolarAngle = Math.PI * 0.98;
controls.keyPanSpeed = 12;

const initialView = (params.get('view') as ViewName | null) ?? 'overview';
applyView(views[initialView] ? initialView : 'overview');
if (params.get('shell') === '0') laptop.__debug.setShellVisible(false);
const initialLoad = num('load', 0);
laptop.setGpuLoad(initialLoad);
const initialP = params.get('p');
if (initialP !== null) {
	laptop.setFlyProgress(camera, num('p', 0));
	flyActive = true;
}

function resize(): void {
	const w = window.innerWidth;
	const h = window.innerHeight;
	renderer.setSize(w, h, false);
	camera.aspect = w / h;
	camera.updateProjectionMatrix();
}
window.addEventListener('resize', resize);
resize();

// --- 主循环 ---
let lastFrame = performance.now();
let time = 0;
let frames = 0;
let fpsSmooth = 0;
canvas.addEventListener('pointerdown', () => {
	flyActive = false;
});

function tick(): void {
	const now = performance.now();
	const dt = Math.min(0.05, (now - lastFrame) / 1000);
	lastFrame = now;
	time += dt;
	laptop.update(dt, time);
	if (!flyActive) controls.update();
	renderer.render(scene, camera);
	frames++;
	fpsSmooth = fpsSmooth * 0.92 + (1 / Math.max(dt, 1e-4)) * 0.08;
	if (frames % 6 === 0) updateHud();
	requestAnimationFrame(tick);
}

function updateHud(): void {
	if (!flag('hud', true)) return;
	const info = renderer.info.render;
	hudEl.textContent = [
		`fps ${fpsSmooth.toFixed(0)}  调用 ${info.calls}  三角面 ${info.triangles.toLocaleString()}  几何 ${renderer.info.memory.geometries}  贴图 ${renderer.info.memory.textures}`,
		`cam (${camera.position.x.toFixed(2)}, ${camera.position.y.toFixed(2)}, ${camera.position.z.toFixed(2)}) fov ${camera.fov.toFixed(1)}`,
	].join('\n');
}

// --- 控制面板 ---
function button(label: string, onClick: () => void): HTMLButtonElement {
	const b = document.createElement('button');
	b.textContent = label;
	b.addEventListener('click', onClick);
	panelEl.appendChild(b);
	return b;
}

const playBtn = button('播放飞行', () => {
	flyActive = true;
	laptop.playFly(camera, {
		duration: 3.9,
		onDone: () => {
			controls.target.copy(laptop.getFlyPath().endPose.target);
		},
	});
});
button('跳到终点', () => {
	laptop.setFlyProgress(camera, 1);
	controls.target.copy(laptop.getFlyPath().endPose.target);
	flyActive = true;
});
button('俯瞰全景', () => applyView('overview'));
button('顶视(隐藏顶盖)', () => {
	laptop.__debug.setShellVisible(false);
	applyView('top');
});
button('风扇特写', () => applyView('fans'));
button('GPU 构图', () => applyView('gpu'));

const loadRow = document.createElement('div');
loadRow.className = 'row';
loadRow.innerHTML = '<label>GPU 负载</label>';
const loadRange = document.createElement('input');
loadRange.type = 'range';
loadRange.min = '0';
loadRange.max = '1';
loadRange.step = '0.01';
loadRange.value = String(initialLoad);
loadRange.addEventListener('input', () => laptop.setGpuLoad(Number(loadRange.value)));
loadRow.appendChild(loadRange);
const loadVal = document.createElement('span');
loadVal.textContent = initialLoad.toFixed(2);
loadRange.addEventListener('input', () => {
	loadVal.textContent = Number(loadRange.value).toFixed(2);
});
loadRow.appendChild(loadVal);
panelEl.appendChild(loadRow);

// 按键: 空格播放, 1..7 切换机位预设
const viewOrder: ViewName[] = ['overview', 'top', 'fans', 'gpu', 'corridor', 'entry', 'levels'];
window.addEventListener('keydown', (e) => {
	if (e.code === 'Space') {
		e.preventDefault();
		playBtn.click();
		return;
	}
	const n = Number(e.key);
	if (Number.isInteger(n) && n >= 1 && n <= viewOrder.length) {
		applyView(viewOrder[n - 1]);
	}
});

// --- 调试/截图接口 ---
interface LaptopProbe {
	setP(p: number): void;
	setLoad(x: number): void;
	view(name: ViewName): void;
	shell(visible: boolean): void;
	frame(): void;
	stats(): {
		calls: number;
		triangles: number;
		points: number;
		lines: number;
		geometries: number;
		textures: number;
		fps: number;
		camera: { pos: number[]; fov: number; ndcGpu: number[] };
	};
	clearance(): { minClearance: number; at: number; label: string; position: number[] };
	play(auto: boolean): void;
	three: typeof THREE;
}
declare global {
	interface Window {
		__laptop?: LaptopProbe & { handle: LaptopInternals; renderer: THREE.WebGLRenderer; scene: THREE.Scene; camera: THREE.PerspectiveCamera };
	}
}

function gpuNdc(): number[] {
	const gpuPos = new THREE.Vector3(laptop.__debug.layout.gpu.x, 1.1, laptop.__debug.layout.gpu.z);
	const p = gpuPos.clone().project(camera);
	return [Number(p.x.toFixed(3)), Number(p.y.toFixed(3))];
}

window.__laptop = {
	handle: laptop,
	renderer,
	scene,
	camera,
	three: THREE,
	setP(p: number): void {
		flyActive = true;
		laptop.setFlyProgress(camera, p);
	},
	setLoad(x: number): void {
		laptop.setGpuLoad(x);
	},
	view(name: ViewName): void {
		applyView(name);
	},
	shell(visible: boolean): void {
		laptop.__debug.setShellVisible(visible);
	},
	frame(): void {
		renderer.render(scene, camera);
	},
	stats() {
		const info = renderer.info;
		return {
			calls: info.render.calls,
			triangles: info.render.triangles,
			points: info.render.points,
			lines: info.render.lines,
			geometries: info.memory.geometries,
			textures: info.memory.textures,
			fps: Number(fpsSmooth.toFixed(1)),
			camera: { pos: camera.position.toArray(), fov: camera.fov, ndcGpu: gpuNdc() },
		};
	},
	clearance() {
		const r = laptop.__debug.sampleClearance();
		return { minClearance: r.minClearance, at: r.at, label: r.label, position: r.position.toArray() };
	},
	play(auto: boolean): void {
		flyActive = true;
		laptop.playFly(camera, {
			duration: 3.9,
			onDone: () => {
				if (auto) applyView('gpu');
			},
		});
	},
};

if (flag('play', false)) {
	window.setTimeout(() => playBtn.click(), 300);
}

updateHud();
requestAnimationFrame(tick);
