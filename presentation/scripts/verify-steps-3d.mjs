/**
 * steps-3d 验证脚本（6 个 3D 超级步骤）：顺序播放 / 深链 / 后退截图 + 无缝切换对比 +
 * 实测 fps + 走查视频。
 *
 *   cd presentation
 *   bun run dev                                  # 或 bun run preview（5181）
 *   DISPLAY=:10 node scripts/verify-steps-3d.mjs                # 真实 GPU（头浏览器）
 *   HEADED=0 node scripts/verify-steps-3d.mjs                   # 软件渲染（无桌面）
 *   BASE=http://127.0.0.1:5181 node scripts/verify-steps-3d.mjs
 *   STEPS=particles,earth node scripts/verify-steps-3d.mjs      # 只验证指定步骤
 *   VIDEO=0 node scripts/verify-steps-3d.mjs                    # 跳过视频录制
 *
 * 输出：docs/shots/steps-3d/
 *   <id>-anim-025/050/075.png（顺序播放中的 0.25/0.5/0.75）
 *   <id>-anim-done.png / <id>-direct.png / <id>-back.png
 *   zoom-seam-before.png / zoom-seam-after.png（teacher-ppt 贴屏瞬间前后帧）
 *   walkthrough-cycle-to-particles.webm / walkthrough-manim-to-thanks.webm
 *   fps.json / report.json
 */
import { chromium } from 'playwright-core';
import { copyFileSync, mkdirSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const OUT = resolve(HERE, '../docs/shots/steps-3d');
const VIDEO_TMP = resolve(HERE, '../docs/shots/steps-3d/.video-tmp');
const EXE =
  process.env.CHROME_PATH ??
  '/home/ithea/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome';
const BASE = process.env.BASE ?? 'http://127.0.0.1:5180';
const HEADED = process.env.HEADED !== '0';
const WANT_VIDEO = process.env.VIDEO !== '0';

/** 场景步骤（id 必须与 src/steps 的顺序一致；合并后共 6 个超级步骤） */
const SCENE_STEPS = [
  'teacher-ppt',
  'particles',
  'laptop-dive',
  'timelapse',
  'earth',
  'thanks',
];

/** 动画较长、验证时中途快进的步骤（合并后均不阻塞点击，也无需快进） */
const optsSlow = [];

/** 每一步的"上一步"（顺序播放的入口；深链完成后点一下即进入该步） */
const PREV_STEP = {
  'teacher-ppt': 'ui-cycle',
  particles: 'teacher-ppt',
  'laptop-dive': 'manim',
  timelapse: 'laptop-dive',
  earth: 'timelapse',
  thanks: 'earth',
};

const onlySteps = (process.env.STEPS ?? '')
  .split(',')
  .map((s) => s.trim())
  .filter(Boolean);
const runSteps = onlySteps.length > 0 ? SCENE_STEPS.filter((s) => onlySteps.includes(s)) : SCENE_STEPS;
const VIDEO_ONLY = process.env.VIDEO_ONLY === '1';
const SEAM_ONLY = process.env.SEAM_ONLY === '1';
const SKIP_MAIN = VIDEO_ONLY || SEAM_ONLY;
const SKIP_VIDEO = VIDEO_ONLY || SEAM_ONLY;

mkdirSync(OUT, { recursive: true });
rmSync(VIDEO_TMP, { recursive: true, force: true });
mkdirSync(VIDEO_TMP, { recursive: true });

const errors = [];
const results = { steps: {}, fps: {}, video: {}, seam: null };

const browser = await chromium.launch({
  executablePath: EXE,
  headless: !HEADED,
  args: HEADED
    ? ['--ignore-gpu-blocklist', '--window-size=1920,1080', '--hide-scrollbars', '--autoplay-policy=no-user-gesture-required']
    : [
        '--use-angle=swiftshader',
        '--enable-unsafe-swiftshader',
        '--ignore-gpu-blocklist',
        '--disable-dev-shm-usage',
        '--hide-scrollbars',
        '--autoplay-policy=no-user-gesture-required',
      ],
});

const context = await browser.newContext({
  viewport: { width: 1920, height: 1080 },
  deviceScaleFactor: 1,
});

const page = await context.newPage();
page.setDefaultTimeout(30000);
page.on('console', (msg) => {
  if (msg.type() === 'error') errors.push(`console.error: ${msg.text()}`);
});
page.on('pageerror', (err) => errors.push(`pageerror: ${err.message}`));

/* ---------------------------------------------------------------- helpers */

async function gotoStep(step) {
  await page.goto(`${BASE}/#step=${step}`, { waitUntil: 'domcontentloaded', timeout: 120000 });
  await page.waitForFunction(
    (id) => {
      const stage = document.getElementById('stage');
      const demo = window.skipperDemo;
      return Boolean(
        stage &&
          stage.dataset.step === id &&
          demo &&
          demo.director &&
          !demo.director.isEntering &&
          document.getElementById('boot') === null,
      );
    },
    step,
    { timeout: 120000 },
  );
  await page.addStyleTag({
    content: '#cursor, #debug-overlay, #jump-menu { display: none !important; }',
  });
  await page.waitForTimeout(450);
}

async function shot(name) {
  await page.locator('#stage').screenshot({ path: join(OUT, `${name}.png`) });
}

async function clickNext() {
  await page.mouse.click(960, 540);
}

async function waitIdle(timeout = 120000) {
  await page.waitForFunction(
    () => Boolean(window.skipperDemo && !window.skipperDemo.director.isEntering),
    null,
    { timeout },
  );
}

async function captureDuring(targetProgress) {
  // 等 timeline 走到目标进度 → 暂停 → 截图 → 继续
  await page.waitForFunction(
    (t) => {
      const tl = window.__lastTl;
      return Boolean(tl && tl.raw.progress() >= t);
    },
    targetProgress,
    { timeout: 60000 },
  );
  // 注意：evaluate 必须返回 undefined —— 返回 gsap timeline 会让 Playwright
  // 序列化巨大的循环对象图而卡死。
  await page.evaluate(() => {
    window.__lastTl?.raw.pause();
  });
  await page.waitForTimeout(120);
  try {
    await shot(`__pending`);
  } finally {
    await page
      .evaluate(() => {
        window.__lastTl?.raw.resume();
      })
      .catch(() => {});
  }
  return true;
}

async function measureFps(step) {
  const samples = [];
  for (let i = 0; i < 10; i++) {
    await page.waitForTimeout(500);
    const fps = await page.evaluate(() => window.skipperDemo?.stage.fps ?? 0);
    if (i >= 3) samples.push(fps);
  }
  const avg = samples.reduce((a, b) => a + b, 0) / Math.max(1, samples.length);
  const min = Math.min(...samples);
  results.fps[step] = { avg: Number(avg.toFixed(1)), min: Number(min.toFixed(1)) };
  console.log(`    fps: avg ${avg.toFixed(1)}  min ${min.toFixed(1)}`);
}

/* ---------------------------------------------------------------- 顺序播放截图 */

for (const step of SKIP_MAIN ? [] : runSteps) {
  console.log(`\n=== ${step} ===`);
  const prev = PREV_STEP[step];
  await gotoStep(prev);
  await clickNext();
  await page.waitForFunction(
    (id) => document.getElementById('stage')?.dataset.step === id,
    step,
    { timeout: 30000 },
  );
  results.steps[step] = results.steps[step] ?? {};
  for (const [label, t] of [
    ['025', 0.25],
    ['050', 0.5],
    ['075', 0.75],
  ]) {
    try {
      await captureDuring(t);
      copyFileSync(join(OUT, '__pending.png'), join(OUT, `${step}-anim-${label}.png`));
      console.log(`    anim ${label} ✓`);
    } catch (err) {
      console.log(`    anim ${label} 失败：${String(err).slice(0, 120)}`);
    }
  }
  if (optsSlow.includes(step)) {
    // 较长步骤（复习文稿慢滚）：稍作停留后若仍在播放则快进到完成态
    await page.waitForTimeout(1200);
    const stillEntering = await page.evaluate(() =>
      Boolean(window.skipperDemo?.director.isEntering),
    );
    if (stillEntering) await clickNext();
  }
  await waitIdle();
  await page.waitForTimeout(350);
  await shot(`${step}-anim-done`);
  console.log('    anim done ✓');
}

for (const step of SKIP_MAIN ? [] : runSteps) {
  console.log(`\n=== ${step} (direct / back / fps) ===`);
  await gotoStep(step);
  await shot(`${step}-direct`);
  await measureFps(step);
  // ← 后退（完成态直跳）
  await page.evaluate(() => window.skipperDemo?.director.prev());
  await page.waitForTimeout(800);
  await shot(`${step}-back`);
  console.log('    direct / back ✓');
}

/* ---------------------------------------------------------------- 无缝切换对比 */

async function diffPng(fileA, fileB) {
  const diffPage = await context.newPage();
  await diffPage.setContent('<canvas id="c" width="1920" height="1080"></canvas>');
  const stats = await diffPage.evaluate(
    async ([a, b]) => {
      const load = (src) =>
        new Promise((resolve, reject) => {
          const img = new Image();
          img.onload = () => resolve(img);
          img.onerror = reject;
          img.src = src;
        });
      const imgA = await load(a);
      const imgB = await load(b);
      const canvas = document.getElementById('c');
      const g = canvas.getContext('2d');
      g.drawImage(imgA, 0, 0);
      const da = g.getImageData(0, 0, 1920, 1080).data;
      g.clearRect(0, 0, 1920, 1080);
      g.drawImage(imgB, 0, 0);
      const db = g.getImageData(0, 0, 1920, 1080).data;
      let sum = 0;
      let max = 0;
      let over = 0;
      const n = da.length / 4;
      for (let i = 0; i < da.length; i += 4) {
        const d =
          (Math.abs(da[i] - db[i]) +
            Math.abs(da[i + 1] - db[i + 1]) +
            Math.abs(da[i + 2] - db[i + 2])) /
          3;
        sum += d;
        if (d > max) max = d;
        if (d > 24) over += 1;
      }
      return { mean: sum / n, max, overRatio: over / n };
    },
    [
      `data:image/png;base64,${(await import('node:fs')).readFileSync(fileA).toString('base64')}`,
      `data:image/png;base64,${(await import('node:fs')).readFileSync(fileB).toString('base64')}`,
    ],
  );
  await diffPage.close();
  return stats;
}

if (!VIDEO_ONLY && runSteps.includes('teacher-ppt')) {
  console.log('\n=== teacher-ppt 无缝贴屏对比 ===');
  // 方法：进入 teacher-ppt 后把 timeline 暂停在 progress=0（相机停在 hero 屏幕铺满机位），
  // 先截 ui-cycle DOM 完整态，再隐藏 #ui 只留 3D 画布截同一机位 —— 两帧像素级对比。
  await gotoStep('ui-cycle');
  await page.evaluate(() => window.skipperDemo?.cursor.hide());
  await page.waitForTimeout(200);
  await shot('zoom-seam-before');
  await clickNext();
  await page.waitForFunction(
    (id) => document.getElementById('stage')?.dataset.step === id,
    'teacher-ppt',
    { timeout: 30000 },
  );
  // 等 timeline 真正开始播放（enter 一开始就 trackStep，但可能还在 await 资源）
  await page.waitForFunction(
    () => {
      const tl = window.__lastTl;
      return Boolean(tl && !tl.raw.paused() && tl.raw.progress() > 0.005);
    },
    null,
    { timeout: 30000 },
  );
  // 暂停 timeline，并把相机手动置回 hero 屏幕铺满机位（progress(0) 不重放 onUpdate）。
  await page.evaluate(() => {
    const tl = window.__lastTl;
    if (tl) {
      tl.raw.pause();
      tl.raw.progress(0);
    }
    const w = window.__world;
    if (w?.classroom && w?.classCamera) {
      const pose = w.classroom.cameras.getHeroScreenCameraPose(35, 16 / 9);
      const cam = w.classCamera;
      cam.position.copy(pose.position);
      cam.quaternion.copy(pose.quaternion);
      if (Math.abs(cam.fov - pose.fov) > 1e-4) {
        cam.fov = pose.fov;
        cam.updateProjectionMatrix();
      }
      cam.updateMatrixWorld(true);
    }
    document.getElementById('stage')?.classList.add('vg-off');
  });
  await page.waitForTimeout(250);
  await page.addStyleTag({ content: '#ui { opacity: 0 !important; }' });
  await page.waitForTimeout(250);
  await shot('zoom-seam-after');
  const seam = await diffPng(join(OUT, 'zoom-seam-before.png'), join(OUT, 'zoom-seam-after.png'));
  results.seam = seam;
  console.log(
    `    平均差异 ${seam.mean.toFixed(2)}/255，最大 ${seam.max.toFixed(1)}，>24 像素占比 ${(seam.overRatio * 100).toFixed(2)}%`,
  );
  await page.evaluate(() => {
    window.__lastTl?.raw.resume();
  });
  // 把主验证页停到 UI 步骤（画布隐藏、不再渲染），避免和后面的视频录制抢 GPU
  await page.evaluate(() => {
    window.skipperDemo?.director.goto('ui-cycle');
  });
  await page.waitForTimeout(1200);
}

/* ---------------------------------------------------------------- 走查视频 */

async function recordWalkthrough(name, startStep, steps, opts = {}) {
  const videoContext = await browser.newContext({
    viewport: { width: 1920, height: 1080 },
    deviceScaleFactor: 1,
    recordVideo: { dir: VIDEO_TMP, size: { width: 1920, height: 1080 } },
  });
  const videoPage = await videoContext.newPage();
  const video = videoPage.video();
  const pageErrors = [];
  videoPage.on('console', (msg) => {
    if (msg.type() === 'error') pageErrors.push(`console.error: ${msg.text()}`);
  });
  videoPage.on('pageerror', (err) => pageErrors.push(`pageerror: ${err.message}`));
  console.log(`\n=== 录制 ${name}（起点 #step=${startStep}） ===`);
  await videoPage.goto(`${BASE}/#step=${startStep}`, { waitUntil: 'domcontentloaded', timeout: 120000 });
  await videoPage.waitForFunction(
    (id) => {
      const stage = document.getElementById('stage');
      const demo = window.skipperDemo;
      return Boolean(
        stage && stage.dataset.step === id && demo && demo.director && !demo.director.isEntering,
      );
    },
    startStep,
    { timeout: 120000 },
  );
  await videoPage.waitForTimeout(1500);
  for (const step of steps) {
    await videoPage.mouse.click(960, 540);
    await videoPage.waitForFunction(
      (id) => document.getElementById('stage')?.dataset.step === id,
      step,
      { timeout: 30000 },
    );
    // 等本步动画完成（较长步骤可走中间快进；仅在仍在播放时点击，避免误跳下一步）
    const maxWait = opts.special?.[step] ?? 0;
    if (maxWait > 0) {
      await videoPage.waitForTimeout(maxWait);
      const stillEntering = await videoPage.evaluate(() =>
        Boolean(window.skipperDemo?.director.isEntering),
      );
      if (stillEntering) await videoPage.mouse.click(960, 540); // 快进 / 完成
    }
    await videoPage.waitForFunction(
      (id) => {
        const demo = window.skipperDemo;
        return Boolean(
          document.getElementById('stage')?.dataset.step === id && demo && !demo.director.isEntering,
        );
      },
      step,
      { timeout: 180000 },
    );
    await videoPage.waitForTimeout(1500);
    console.log(`    ${step} ✓`);
  }
  await videoPage.waitForTimeout(800);
  await videoPage.close();
  if (video) {
    const path = await video.path();
    const target = join(OUT, `walkthrough-${name}.webm`);
    copyFileSync(path, target);
    results.video[name] = target;
    console.log(`    视频 → ${target}`);
  }
  await videoContext.close();
  for (const e of pageErrors) errors.push(`[video ${name}] ${e}`);
}

if (WANT_VIDEO && !SKIP_VIDEO) {
  await recordWalkthrough('cycle-to-particles', 'ui-cycle', ['teacher-ppt', 'particles']);
  await recordWalkthrough('manim-to-thanks', 'manim', [
    'laptop-dive',
    'timelapse',
    'earth',
    'thanks',
  ]);
}

await context.close();
await browser.close();

rmSync(join(OUT, '__pending.png'), { force: true });
rmSync(VIDEO_TMP, { recursive: true, force: true });
const report = {
  when: new Date().toISOString(),
  base: BASE,
  headed: HEADED,
  fps: results.fps,
  seam: results.seam,
  video: results.video,
  errors,
};
writeFileSync(join(OUT, 'report.json'), JSON.stringify(report, null, 2));
writeFileSync(join(OUT, 'fps.json'), JSON.stringify(results.fps, null, 2));

console.log('\n================ 汇总 ================');
for (const [step, fps] of Object.entries(results.fps)) {
  console.log(`  ${step.padEnd(16)} fps avg ${String(fps.avg).padStart(5)}  min ${String(fps.min).padStart(5)}`);
}
if (results.seam) {
  console.log(`  seamless diff    mean ${results.seam.mean.toFixed(2)}  max ${results.seam.max.toFixed(1)}`);
}
if (errors.length > 0) {
  console.error(`\nconsole 报错 ${errors.length} 条：`);
  for (const line of errors.slice(0, 30)) console.error('  ' + line);
  process.exit(1);
}
console.log('\nconsole 无报错。报告：docs/shots/steps-3d/report.json');
