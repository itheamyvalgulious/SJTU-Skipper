// Debug page for src/world/figures — standalone renderer + OrbitControls + tiny
// hand-rolled GUI (no extra deps). Usage: /dev/figures.html?mode=hero|cycle|crowd
//
// Playwright hooks: window.__FIGS = { ready, setState, setAudio, setMode, setView,
// setWireframe, stats() }.

import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import {
	createCrowd,
	createFigure,
	getFigureAssets,
	getFigureStats,
	prewarmFigures,
	type Figure,
	type FigureState,
} from '../src/world/figures/index';

const params = new URLSearchParams(location.search);
const modeParam = (params.get('mode') ?? 'hero') as 'hero' | 'cycle' | 'crowd' | 'classroom';
let mode = modeParam;

const app = document.getElementById('app') as HTMLDivElement;
const statsEl = document.getElementById('stats') as HTMLDivElement;
const genEl = document.getElementById('gen') as HTMLDivElement;

// ---------------------------------------------------------------- renderer
const renderer = new THREE.WebGLRenderer({
	antialias: params.get('aa') !== '0',
	powerPreference: 'high-performance',
});
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.5));
renderer.setSize(window.innerWidth, window.innerHeight);
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.05;
renderer.shadowMap.enabled = params.get('shadows') !== '0';
renderer.shadowMap.type = THREE.PCFShadowMap;
app.appendChild(renderer.domElement);

const scene = new THREE.Scene();
scene.background = new THREE.Color(0x171a1e);
scene.fog = new THREE.Fog(0x171a1e, 14, 34);

const camera = new THREE.PerspectiveCamera(38, window.innerWidth / window.innerHeight, 0.05, 120);
camera.position.set(1.6, 1.5, 2.4);

const controls = new OrbitControls(camera, renderer.domElement);
controls.target.set(0, 0.95, 0);
controls.enableDamping = true;
controls.dampingFactor = 0.08;

// ---------------------------------------------------------------- lights
const hemi = new THREE.HemisphereLight(0xdfe6ee, 0x2a2f35, 0.62);
scene.add(hemi);

const key = new THREE.DirectionalLight(0xffffff, 1.85);
key.position.set(2.4, 4.2, 3.0);
key.castShadow = params.get('shadows') !== '0';
key.shadow.mapSize.set(1024, 1024);
key.shadow.camera.near = 1;
key.shadow.camera.far = 16;
key.shadow.camera.left = -6;
key.shadow.camera.right = 6;
key.shadow.camera.top = 8;
key.shadow.camera.bottom = -2;
key.shadow.camera.far = 24;
key.shadow.bias = -0.0005;
key.shadow.normalBias = 0.025;
key.shadow.radius = 2.5;
scene.add(key);

const fill = new THREE.DirectionalLight(0xc8d2dc, 0.5);
fill.position.set(-3.0, 2.2, 2.2);
scene.add(fill);

const rim = new THREE.DirectionalLight(0x9bb6d8, 0.35);
rim.position.set(-1.5, 2.0, -3.5);
scene.add(rim);

// ---------------------------------------------------------------- ground
const ground = new THREE.Mesh(
	new THREE.PlaneGeometry(80, 80),
	new THREE.MeshStandardMaterial({ color: 0x24282d, roughness: 0.95, metalness: 0 }),
);
ground.rotation.x = -Math.PI / 2;
ground.receiveShadow = true;
scene.add(ground);

const grid = new THREE.GridHelper(40, 40, 0x39424b, 0x2b3138);
grid.position.y = 0.002;
scene.add(grid);

// ---------------------------------------------------------------- figures
const genStart = performance.now();
prewarmFigures();
const stats = getFigureStats();
genEl.textContent = `gen ${stats.generationMs.toFixed(0)} ms · base ${stats.baseTris} · hero ${stats.heroTris} · crowd ${stats.crowdTris}`;
console.log('[figures] generation', stats.generationTiming);

const STATE_ORDER: FigureState[] = ['sit', 'sitType', 'sitListen', 'stand', 'walk', 'teacherTalk'];

let figures: Figure[] = [];
let hero: Figure | null = null;
let classroom: {
	object3D: THREE.Object3D;
	fog: THREE.Fog;
	seats: Array<{ isHero: boolean; occupant: Figure | null; position: THREE.Vector3 }>;
	students: Array<{ seat: { isHero: boolean }; figure: Figure }>;
	populate(factory: unknown, opts?: unknown): void;
	update(dt: number, t: number, params?: { audioLevel?: number; timeScale?: number }): void;
	enableEnvironment(renderer: THREE.WebGLRenderer, intensity?: number): unknown;
	getCameraPreset(name: string, fov?: number, aspect?: number): {
		position: THREE.Vector3;
		quaternion: THREE.Quaternion;
		target: THREE.Vector3;
		fov: number;
	};
	playTimelapse(opts?: unknown): void;
	stopTimelapse(): void;
	dispose?(): void;
} | null = null;
let audioLevel = Number(params.get('audio') ?? 0) / 100;
let wireframe = params.get('wire') === '1';
let useMic = false;
let micValue = 0;

function clearFigures() {
	for (const f of figures) f.dispose();
	figures = [];
	hero = null;
	if (classroom) {
		classroom.object3D.removeFromParent();
		classroom = null;
	}
}

function addFigure(f: Figure): Figure {
	scene.add(f.object3D);
	figures.push(f);
	return f;
}

function applyWireframe() {
	for (const f of figures) {
		const m = f.mesh.material as THREE.MeshStandardMaterial;
		m.wireframe = wireframe;
	}
}

function buildHero() {
	clearFigures();
	const lod = params.get('lod') === 'crowd' ? 'crowd' : 'hero';
	const state = (params.get('state') ?? 'sitType') as FigureState;
	hero = addFigure(createFigure({ seed: Number(params.get('seed') ?? 7), lod, state, castShadow: true }));
	applyWireframe();
}

function buildCycle() {
	clearFigures();
	// one figure per state, plus four extra walk phases, laid out in a row
	const items: Array<{ state: FigureState; advance: number }> = [
		{ state: 'sit', advance: 3.2 },
		{ state: 'sitType', advance: 2.4 },
		{ state: 'sitListen', advance: 5.1 },
		{ state: 'stand', advance: 2.0 },
		{ state: 'walk', advance: 0.0 },
		{ state: 'walk', advance: 0.14 },
		{ state: 'walk', advance: 0.28 },
		{ state: 'walk', advance: 0.42 },
		{ state: 'teacherTalk', advance: 4.4 },
	];
	const spacing = 0.95;
	items.forEach((item, i) => {
		const f = addFigure(createFigure({ seed: 100 + i * 37, lod: 'hero', state: item.state }));
		f.object3D.position.set((i - (items.length - 1) / 2) * spacing, 0, 0);
		f.object3D.rotation.y = -0.28;
		// pre-advance to a specific phase / idle offset
		const steps = Math.round(item.advance / (1 / 60));
		for (let s = 0; s < steps; s++) f.update(1 / 60, s / 60, { audioLevel: 0.4 });
	});
	applyWireframe();
}

function buildCrowd() {
	clearFigures();
	const count = Number(params.get('count') ?? 80);
	const cols = Number(params.get('cols') ?? 10);
	const rows = Math.ceil(count / cols);
	// tiered lecture-hall grid (authored to match classroom/layout.ts proportions)
	const tierStep = 0.34;
	const rowPitch = 1.05;
	const seatPitch = 0.62;
	const crowdLod = params.get('lod') === 'hero' ? 'hero' : 'crowd';
	const crowd = createCrowd(count, Number(params.get('seed') ?? 42), { state: 'sit', lod: crowdLod });
	let i = 0;
	for (let r = 0; r < rows && i < count; r++) {
		for (let c = 0; c < cols && i < count; c++, i++) {
			const f = crowd[i];
			const x = (c - (cols - 1) / 2) * seatPitch;
			f.object3D.position.set(x, r * tierStep, r * rowPitch - (rows * rowPitch) / 2);
			f.object3D.rotation.y = Math.PI;
			// mixed seated states
			const pick = (i * 7919) % 10;
			f.setState(pick < 4 ? 'sitType' : pick < 8 ? 'sitListen' : 'sit');
			addFigure(f);
		}
	}
	applyWireframe();
}

function setCameraPreset(name: string) {
	const t = controls.target;
	if (name.startsWith('cl:') && classroom) {
		const pose = classroom.getCameraPreset(name.slice(3), camera.fov, camera.aspect);
		camera.position.copy(pose.position);
		t.copy(pose.target);
		controls.update();
		return;
	}
	switch (name) {
		case 'closeup':
			camera.position.set(0.75, 1.42, 1.05);
			t.set(0.0, 1.3, 0.15);
			break;
		case 'closeup-seat':
			camera.position.set(0.9, 1.18, 1.15);
			t.set(0.0, 0.98, 0.2);
			break;
		case 'closeup-stand':
			camera.position.set(0.8, 1.5, 1.5);
			t.set(0.0, 1.22, 0.08);
			break;
		case 'teacher':
			camera.position.set(1.05, 1.42, 1.55);
			t.set(-0.05, 1.15, 0.25);
			break;
		case 'closeup-type':
			camera.position.set(0.72, 1.25, 0.95);
			t.set(0.0, 1.05, 0.2);
			break;
		case 'seat-side':
			camera.position.set(1.95, 0.88, 0.5);
			t.set(0.0, 0.72, 0.28);
			break;
		case 'seat-back':
			camera.position.set(0.9, 1.35, -1.25);
			t.set(0.0, 0.85, 0.15);
			break;
		case 'front':
			camera.position.set(0.35, 1.35, 2.6);
			t.set(0, 1.0, 0);
			break;
		case 'cycle':
			camera.position.set(0.35, 1.35, 9.4);
			t.set(0, 0.98, 0);
			break;
		case 'crowd':
			camera.position.set(0.5, 4.6, 8.8);
			t.set(0, 1.35, -0.4);
			break;
		case 'crowd-front':
			camera.position.set(0.5, 2.4, -8.6);
			t.set(0, 1.15, 1.6);
			break;
		case 'room-hero': // over the shoulder of the hero seat (row 5, world ≈ (0, 1.36, 1.42))
			camera.position.set(1.15, 2.45, 2.9);
			t.set(0, 1.15, 1.1);
			break;
		case 'room-wide': // hall wide from the front rows towards the back
			camera.position.set(0.4, 1.9, -2.2);
			t.set(0, 1.6, 3.4);
			break;
		case 'room-behind': // from behind the last rows
			camera.position.set(0.6, 3.2, 6.4);
			t.set(0, 1.4, 0.4);
			break;
		case 'room-teacher': // near the teacher, looking at the class
			camera.position.set(-1.2, 1.8, -2.4);
			t.set(-1.6, 1.3, -4.4);
			break;
		default:
			camera.position.set(1.6, 1.5, 2.4);
			t.set(0, 0.95, 0);
	}
	controls.update();
}

async function buildClassroom() {
	clearFigures();
	const mod = await import('../src/world/classroom/index');
	const room = mod.createClassroom({ shadows: params.get('shadows') !== '0', timeOfDay: 0.25 });
	classroom = room as unknown as typeof classroom;
	scene.add(room.object3D);
	scene.fog = room.fog;
	room.enableEnvironment(renderer, 0.26);
	// the classroom calls createFigure({ state, seed }) per seat
	room.populate(
		{
			createFigure: (opts?: { state?: FigureState; seed?: number }) =>
				createFigure({ lod: 'crowd', ...opts, scale: Number(params.get('figscale') ?? 1) }),
		},
		{ occupancy: Number(params.get('occupancy') ?? 0.85), seed: 7 },
	);
	// the close-up subjects get the hero mesh
	for (const st of room.students as unknown as Array<{ seat: { isHero: boolean }; figure: Figure }>) {
		if (st.seat.isHero) {
			st.figure.setLod('hero');
			hero = st.figure;
		}
	}
	const teacher = (room as unknown as { teacher?: Figure | null }).teacher;
	if (teacher) teacher.setLod('hero');
	if (params.get('timelapse') === '1') room.playTimelapse({ cycles: 5, startCycleDuration: 1.5, endCycleDuration: 0.42 });
	// apply the requested camera only once the room exists (dynamic import is async)
	setCameraPreset(params.get('view') ?? 'cl:hallWide');
}

function rebuild() {
	if (mode === 'classroom') {
		void buildClassroom();
		setCameraPreset(params.get('view') ?? 'cl:hallWide');
		return;
	}
	if (mode === 'hero') buildHero();
	else if (mode === 'cycle') buildCycle();
	else buildCrowd();
	setCameraPreset(params.get('view') ?? (mode === 'crowd' ? 'crowd' : mode === 'cycle' ? 'cycle' : 'front'));
}

rebuild();

// ---------------------------------------------------------------- GUI
function makeRow(id: string, items: Array<{ label: string; on: () => boolean; click: () => void }>) {
	const row = document.getElementById(id) as HTMLDivElement;
	row.innerHTML = '';
	for (const item of items) {
		const b = document.createElement('button');
		b.textContent = item.label;
		if (item.on()) b.classList.add('on');
		b.onclick = () => {
			item.click();
			rebuild();
			makePanel();
		};
		row.appendChild(b);
	}
}

function makePanel() {
	makeRow('row-mode', (['hero', 'cycle', 'crowd', 'classroom'] as const).map((m) => ({
		label: m,
		on: () => mode === m,
		click: () => {
			mode = m;
		},
	})));
	makeRow('row-state', STATE_ORDER.map((s) => ({
		label: s,
		on: () => (params.get('state') ?? 'sitType') === s,
		click: () => {
			params.set('state', s);
			if (mode !== 'hero') mode = 'hero';
			if (hero) hero.setState(s);
		},
	})));
	const views =
		mode === 'classroom'
			? ['cl:heroScreen', 'cl:overShoulder', 'cl:hallWide', 'cl:frontScreen', 'cl:fromTeacher']
			: ['front', 'closeup', 'closeup-type', 'seat-side', 'seat-back', 'cycle', 'crowd', 'crowd-front'];
	makeRow('row-view', views.map((v) => ({
		label: v,
		on: () => (params.get('view') ?? '') === v,
		click: () => {
			params.set('view', v);
			setCameraPreset(v);
		},
	})));
	makeRow('row-lod', ['hero', 'crowd'].map((l) => ({
		label: l,
		on: () => (params.get('lod') ?? 'hero') === l,
		click: () => {
			params.set('lod', l);
		},
	})));

	const audioEl = document.getElementById('audio') as HTMLInputElement;
	audioEl.value = String(Math.round(audioLevel * 100));
	audioEl.oninput = () => {
		audioLevel = Number(audioEl.value) / 100;
	};

	const micBtn = document.getElementById('btn-mic') as HTMLButtonElement;
	micBtn.classList.toggle('on', useMic);
	micBtn.onclick = async () => {
		useMic = !useMic;
		micBtn.classList.toggle('on', useMic);
		if (useMic) {
			try {
				const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
				const ctx = new AudioContext();
				const src = ctx.createMediaStreamSource(stream);
				const analyser = ctx.createAnalyser();
				analyser.fftSize = 512;
				src.connect(analyser);
				const buf = new Uint8Array(analyser.fftSize);
				const tick = () => {
					analyser.getByteTimeDomainData(buf);
					let sum = 0;
					for (let i = 0; i < buf.length; i++) {
						const v = (buf[i] - 128) / 128;
						sum += v * v;
					}
					micValue = Math.min(1, Math.sqrt(sum / buf.length) * 3);
					requestAnimationFrame(tick);
				};
				tick();
			} catch (err) {
				console.warn('[figures] mic unavailable', err);
				useMic = false;
				micBtn.classList.remove('on');
			}
		}
	};

	const wireBtn = document.getElementById('btn-wire') as HTMLButtonElement;
	wireBtn.classList.toggle('on', wireframe);
	wireBtn.onclick = () => {
		wireframe = !wireframe;
		wireBtn.classList.toggle('on', wireframe);
		applyWireframe();
	};

	const gridBtn = document.getElementById('btn-grid') as HTMLButtonElement;
	gridBtn.classList.toggle('on', grid.visible);
	gridBtn.onclick = () => {
		grid.visible = !grid.visible;
		gridBtn.classList.toggle('on', grid.visible);
	};

	// URL reflects state so playwright can deep-link
	const url = new URL(location.href);
	url.searchParams.set('mode', mode);
	url.searchParams.set('state', params.get('state') ?? 'sitType');
	url.searchParams.set('view', params.get('view') ?? '');
	const lodParam = params.get('lod');
	if (lodParam) url.searchParams.set('lod', lodParam);
	else url.searchParams.delete('lod');
	url.searchParams.set('wire', wireframe ? '1' : '0');
	history.replaceState(null, '', url.toString());
}
makePanel();

// ---------------------------------------------------------------- loop
let lastTime = performance.now();
let elapsed = 0;
let frames = 0;
let frameAccum = 0;
let lastStats = 0;
let readyFrames = 0;
const frameTimes: number[] = [];

function animate() {
	requestAnimationFrame(animate);
	const nowMs = performance.now();
	const dt = Math.min(0.05, (nowMs - lastTime) / 1000);
	lastTime = nowMs;
	elapsed += dt;
	if (!hero && figures.length === 1) hero = figures[0];
	const level = useMic ? micValue : audioLevel;
	if (classroom) classroom.update(dt, elapsed, { audioLevel: level });
	else for (const f of figures) f.update(dt, elapsed, { audioLevel: level });
	controls.update();
	renderer.render(scene, camera);

	frameTimes.push(dt * 1000);
	if (frameTimes.length > 120) frameTimes.shift();
	frames++;
	frameAccum += dt;
	const now = performance.now();
	if (now - lastStats > 300) {
		lastStats = now;
		const avg = frameTimes.reduce((a, b) => a + b, 0) / Math.max(1, frameTimes.length);
		statsEl.textContent = [
			`tris  ${renderer.info.render.triangles}`,
			`calls ${renderer.info.render.calls}`,
			`ms/f  ${avg.toFixed(2)} (avg)`,
			`fps   ${(1000 / Math.max(0.01, avg)).toFixed(1)}`,
			`figs  ${figures.length}`,
		].join('\n');
	}
	const dbg = (window as any).__FIGS as FigureDebugApi | undefined;
	if (dbg && !dbg.ready) {
		readyFrames++;
		if (readyFrames > 5) dbg.ready = true;
	}
}
animate();

window.addEventListener('resize', () => {
	camera.aspect = window.innerWidth / window.innerHeight;
	camera.updateProjectionMatrix();
	renderer.setSize(window.innerWidth, window.innerHeight);
});

// ---------------------------------------------------------------- playwright hooks
interface FigureDebugApi {
	ready: boolean;
	setState(state: FigureState): void;
	setAudio(level: number): void;
	setMode(m: 'hero' | 'cycle' | 'crowd' | 'classroom'): void;
	setView(v: string): void;
	setWireframe(on: boolean): void;
	stats(): Record<string, number | string>;
	generation(): Record<string, unknown>;
	geomCounts(): Record<string, number>;
}
const api: FigureDebugApi = {
	ready: false,
	setState(state) {
		if (hero) hero.setState(state);
		else for (const f of figures) f.setState(state);
	},
	setAudio(level) {
		audioLevel = Math.max(0, Math.min(1, level));
	},
	setMode(m) {
		mode = m;
		rebuild();
		makePanel();
	},
	setView(v) {
		params.set('view', v);
		setCameraPreset(v);
	},
	setWireframe(on) {
		wireframe = on;
		applyWireframe();
	},
	stats() {
		const avg = frameTimes.reduce((a, b) => a + b, 0) / Math.max(1, frameTimes.length);
		return {
			triangles: renderer.info.render.triangles,
			calls: renderer.info.render.calls,
			msPerFrame: Number(avg.toFixed(3)),
			fps: Number((1000 / Math.max(0.01, avg)).toFixed(1)),
			figures: figures.length,
			mode,
			genMs: Number(getFigureStats().generationMs.toFixed(0)),
		};
	},
	generation() {
		return getFigureStats().generationTiming as unknown as Record<string, unknown>;
	},
	geomCounts() {
		const assets = getFigureAssets();
		return {
			heroTris: assets.lods.hero.geometry.index!.count / 3,
			crowdTris: assets.lods.crowd.geometry.index!.count / 3,
			heroLayoutBones: assets.lods.hero.layout.boneCount,
			heroLodFigures: figures.filter((f) => f.getLod() === 'hero').length,
			figures: figures.length,
		};
	},
};
(window as any).__FIGS = api;
console.log('[figures] dev page ready');
