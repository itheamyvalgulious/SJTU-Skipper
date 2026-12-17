/**
 * 阶梯大教室独立调试页。访问 http://127.0.0.1:5180/dev/classroom.html
 *
 * URL 参数:
 *   preset=heroScreen|overShoulder|hallWide|frontScreen|fromTeacher|fly|orbit
 *   tod=0..1           昼夜参数(默认 0.25 白天)
 *   hud=0              隐藏 HUD
 *   figures=placeholder|none
 *   timelapse=1        自动播放一次时间流逝
 *   u=0..1             preset=fly 时的路径位置
 *   fov=35             覆盖机位 fov
 *   dpr=1              像素比
 */
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { createClassroom, type Classroom } from './index';
import { createPlaceholderFactory } from './placeholder';
import type { CameraPresetName } from './types';

const params = new URLSearchParams(location.search);
const num = (key: string, fallback: number): number => {
	const v = params.get(key);
	const n = v === null ? Number.NaN : Number(v);
	return Number.isFinite(n) ? n : fallback;
};

const canvas = document.getElementById('c') as HTMLCanvasElement | null;
if (!canvas) throw new Error('缺少 canvas#c');
const uiHidden = params.get('ui') === '0';
const hudEl = uiHidden ? null : document.getElementById('hud');
const panelEl = uiHidden ? null : document.getElementById('panel');

const renderer = new THREE.WebGLRenderer({
	canvas,
	antialias: true,
	alpha: false,
	powerPreference: 'high-performance',
	// 截图分析需要读回像素(?capture=1)
	preserveDrawingBuffer: params.get('capture') === '1',
});
renderer.setPixelRatio(num('dpr', Math.min(window.devicePixelRatio, 1.5)));
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = num('exp', 1.0);
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFShadowMap;

const scene = new THREE.Scene();
scene.background = new THREE.Color(0x0a0d11);

const camera = new THREE.PerspectiveCamera(40, 16 / 9, 0.01, 120);
camera.position.set(4.2, 2.1, 4.6);

const classroom: Classroom = createClassroom({ shadows: true, timeOfDay: num('tod', 0.25) });
scene.add(classroom.object3D);
scene.fog = classroom.fog;

function resize(): void {
	const w = window.innerWidth;
	const h = window.innerHeight;
	renderer.setSize(w, h, false);
	camera.aspect = w / h;
	camera.updateProjectionMatrix();
}
window.addEventListener('resize', resize);
resize();

// --- 环境贴图(IBL) ---
if (params.get('env') !== '0') {
	const envTex = classroom.enableEnvironment(renderer, num('envi', 0.22));
	scene.environment = envTex;
}

// --- 贴图 ---
const loader = new THREE.TextureLoader();
const heroTex = loader.load('./assets/screenshot-notes.jpg', () => {
	classroom.setHeroScreen(heroTex);
});
heroTex.colorSpace = THREE.SRGBColorSpace;
classroom.setHeroScreen(heroTex);
const projTex = loader.load('./assets/screenshot-dark.jpg');
projTex.colorSpace = THREE.SRGBColorSpace;
classroom.setFrontScreen(projTex);

// --- 人物 ---
const figureMode = params.get('figures') ?? 'placeholder';
if (figureMode !== 'none') {
	classroom.populate(createPlaceholderFactory(), { occupancy: 0.8, seed: 20260417 });
}

// --- 相机控制 ---
const controls = new OrbitControls(camera, canvas);
controls.target.set(0, 1.4, 0);
controls.enableDamping = true;
controls.dampingFactor = 0.08;
controls.maxPolarAngle = Math.PI * 0.52;
controls.enabled = false;

let activePreset: CameraPresetName | 'fly' | 'orbit' = 'orbit';
let flyPath = classroom.createFlyPath();

function applyPreset(name: CameraPresetName | 'fly' | 'orbit', u = num('u', 0)): void {
	activePreset = name;
	if (name === 'orbit') {
		controls.enabled = true;
		controls.target.set(0, 1.4, 0.5);
		camera.position.set(4.4, 2.2, 4.8);
		camera.fov = 40;
		camera.updateProjectionMatrix();
		return;
	}
	controls.enabled = false;
	if (name === 'fly') {
		const pose = flyPath.getPoseAt(u);
		camera.position.copy(pose.position);
		camera.quaternion.copy(pose.quaternion);
		camera.fov = pose.fov;
		camera.updateProjectionMatrix();
		controls.target.copy(pose.target);
		return;
	}
	const fovOverride = params.get('fov') ? num('fov', 40) : undefined;
	const pose = classroom.getCameraPreset(name, fovOverride, camera.aspect);
	camera.position.copy(pose.position);
	camera.quaternion.copy(pose.quaternion);
	camera.fov = pose.fov;
	camera.updateProjectionMatrix();
	controls.target.copy(pose.target);
}

const presetNames: Array<CameraPresetName | 'fly' | 'orbit'> = [
	'heroScreen',
	'overShoulder',
	'hallWide',
	'frontScreen',
	'fromTeacher',
	'fly',
	'orbit',
];

// --- 面板 ---
if (panelEl) {
	const buttons = presetNames.map((n) => {
		const b = document.createElement('button');
		b.textContent = n;
		b.onclick = () => {
			applyPreset(n, num('u', 0));
			updateActive();
		};
		panelEl.appendChild(b);
		return b;
	});
	const updateActive = (): void => {
		buttons.forEach((b, i) => b.classList.toggle('on', presetNames[i] === activePreset));
	};
	const row = document.createElement('div');
	row.className = 'row';
	const todLabel = document.createElement('span');
	todLabel.textContent = 'tod';
	const tod = document.createElement('input');
	tod.type = 'range';
	tod.min = '0';
	tod.max = '1';
	tod.step = '0.01';
	tod.value = String(num('tod', 0.25));
	tod.oninput = () => classroom.setTimeOfDay(Number(tod.value));
	row.appendChild(todLabel);
	row.appendChild(tod);
	panelEl.appendChild(row);

	const row2 = document.createElement('div');
	row2.className = 'row';
	const tl = document.createElement('button');
	tl.textContent = 'timelapse';
	tl.onclick = () => classroom.playTimelapse();
	const shadow = document.createElement('button');
	shadow.textContent = 'shadows';
	let shadowsOn = true;
	shadow.onclick = () => {
		shadowsOn = !shadowsOn;
		renderer.shadowMap.enabled = shadowsOn;
		classroom.setShadows(shadowsOn);
		shadow.classList.toggle('on', shadowsOn);
	};
	shadow.classList.add('on');
	row2.appendChild(tl);
	row2.appendChild(shadow);
	panelEl.appendChild(row2);
	applyPreset((params.get('preset') as CameraPresetName | 'fly' | 'orbit') ?? 'orbit', num('u', 0));
	updateActive();
} else {
	applyPreset((params.get('preset') as CameraPresetName | 'fly' | 'orbit') ?? 'hallWide');
}

if (params.get('timelapse') === '1') {
	classroom.playTimelapse({ cycles: 2, startCycleDuration: 2.2, endCycleDuration: 1.4 });
}

// --- 渲染循环 ---
let last = performance.now();
let elapsed = num('t', 0);
let frames = 0;
let fpsAccum = 0;
let fps = 0;

function frame(): void {
	const now = performance.now();
	const dt = Math.min((now - last) / 1000, 0.05);
	last = now;
	elapsed += dt;
	if (controls.enabled) controls.update();
	classroom.update(dt, elapsed, { audioLevel: 0.25 + Math.sin(elapsed * 0.7) * 0.25 });
	renderer.render(scene, camera);
	frames++;
	fpsAccum += dt;
	if (fpsAccum > 0.4) {
		fps = Math.round(frames / fpsAccum);
		frames = 0;
		fpsAccum = 0;
		const info = renderer.info;
		if (hudEl && params.get('hud') !== '0') {
			hudEl.textContent = `${fps} fps · ${(info.render.triangles / 1000).toFixed(1)}k tris · ${info.render.calls} calls · preset=${activePreset}`;
		}
		(window as unknown as { __stats: unknown }).__stats = {
			fps,
			triangles: info.render.triangles,
			calls: info.render.calls,
			geometries: info.memory.geometries,
			textures: info.memory.textures,
			preset: activePreset,
		};
	}
	requestAnimationFrame(frame);
}

// 预编译着色器(避免软渲染下第一帧长时间空白)
requestAnimationFrame(() => {
	renderer.compile(scene, camera);
	requestAnimationFrame(frame);
});

// --- 调试钩子 ---
Object.assign(window, {
	__classroom: classroom,
	__three: THREE,
	__scene: scene,
	__camera: camera,
	__renderer: renderer,
	__applyPreset: (name: CameraPresetName | 'fly' | 'orbit', u?: number) => applyPreset(name, u),
	__setTod: (t: number) => classroom.setTimeOfDay(t),
	__timelapse: () => classroom.playTimelapse(),
	__ready: true,
});
console.log('[classroom demo] ready', {
	seats: classroom.seats.length,
	students: classroom.students.length,
	triangles: renderer.info.render.triangles,
	calls: renderer.info.render.calls,
});
