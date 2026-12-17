/**
 * 界面完成态快照（3D 无缝衔接用）。
 *
 * 用 Playwright 打开演示页的 #step=<id> 深链（完成态），把 #stage 截成
 * 1920×1080 PNG，存到 presentation/public/assets/snapshots/。
 * 截图时隐藏虚拟鼠标与调试层。
 *
 * 当前快照：
 *   ui-cycle  → #step=ui-cycle
 *   manim     → #step=manim
 *   review    → #step=timelapse（timelapse 已合并 review，完成态为复习文稿）
 *
 *   cd presentation && bun run dev        # dev server 5180（或 bun run preview → 5181）
 *   node scripts/capture-snapshots.mjs                     # 全部
 *   node scripts/capture-snapshots.mjs ui-cycle            # 只截指定步
 *   BASE=http://127.0.0.1:5181 node scripts/capture-snapshots.mjs
 *   HEADED=0 node scripts/capture-snapshots.mjs            # 软件渲染（无桌面时）
 */
import { chromium } from 'playwright-core';
import { mkdirSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const OUT = resolve(HERE, '../public/assets/snapshots');
const EXE =
  process.env.CHROME_PATH ??
  '/home/ithea/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome';
const BASE = process.env.BASE ?? 'http://127.0.0.1:5180';
const HEADED = process.env.HEADED !== '0';

/** 每个快照：深链 id + 截图前可选的 DOM 归位脚本 */
const SHOTS = [
  { name: 'ui-cycle', step: 'ui-cycle' },
  { name: 'manim', step: 'manim' },
  {
    name: 'review',
    // timelapse 合并了原 review：完成态即「初等数论 · 学期总复习」文稿（持续缓滚中）
    step: 'timelapse',
    // 与 timelapse / review-doc 的入场一致：回到文稿顶部（持续缓滚的 0 时刻画面）
    prep: () => {
      const scroller = document.querySelector('.pg-rdoc__scroll');
      if (!scroller) return;
      scroller.scrollTop = 0;
      const fill = document.querySelector('.pg-rdoc__progress-fill');
      if (fill) fill.style.transform = 'scaleX(0)';
    },
  },
];

const wanted = process.argv.slice(2).filter((arg) => !arg.startsWith('-'));
const shots = wanted.length > 0 ? SHOTS.filter((s) => wanted.includes(s.name)) : SHOTS;
if (shots.length === 0) {
  console.error(`没有匹配的快照。可用：${SHOTS.map((s) => s.name).join(', ')}`);
  process.exit(1);
}

mkdirSync(OUT, { recursive: true });

const browser = await chromium.launch({
  executablePath: EXE,
  headless: !HEADED,
  args: HEADED
    ? ['--ignore-gpu-blocklist', '--window-size=1920,1080', '--hide-scrollbars']
    : [
        '--use-angle=swiftshader',
        '--enable-unsafe-swiftshader',
        '--ignore-gpu-blocklist',
        '--disable-dev-shm-usage',
        '--hide-scrollbars',
      ],
});

const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 1 });
const errors = [];
page.on('console', (msg) => {
  if (msg.type() === 'error') errors.push(`console.error: ${msg.text()}`);
});
page.on('pageerror', (err) => errors.push(`pageerror: ${err.message}`));

for (const shot of shots) {
  const url = `${BASE}/#step=${shot.step}`;
  console.log(`\n→ ${shot.name}  (${url})`);
  await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 120000 });
  // 深链直达：等 director 进入完成态
  await page.waitForFunction(
    (step) => {
      const stage = document.getElementById('stage');
      const demo = window.skipperDemo;
      return Boolean(
        stage &&
          stage.dataset.step === step &&
          demo &&
          demo.director &&
          !demo.director.isEntering &&
          document.getElementById('boot') === null,
      );
    },
    shot.step,
    { timeout: 120000 },
  );
  await page.evaluate(() => document.fonts?.ready ?? Promise.resolve());
  await page.evaluate(async () => {
    // 两帧稳定 + 一次布局
    await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => r(null))));
    void document.body.offsetHeight;
  });
  if (shot.prep) await page.evaluate(shot.prep);
  await page.waitForTimeout(650);
  if (shot.prep) await page.evaluate(shot.prep);

  // 隐藏虚拟鼠标 / 调试层（截图不应包含演示辅助元素）
  await page.addStyleTag({
    content: '#cursor, #debug-overlay, #jump-menu { display: none !important; }',
  });
  await page.waitForTimeout(120);

  const stage = page.locator('#stage');
  const outPath = resolve(OUT, `${shot.name}.png`);
  await stage.screenshot({ path: outPath });
  console.log(`  ✓ ${outPath}`);
}

await browser.close();

if (errors.length > 0) {
  console.error(`\nconsole 报错 ${errors.length} 条：`);
  for (const line of errors.slice(0, 20)) console.error('  ' + line);
  process.exit(1);
}
console.log('\n快照完成，console 无报错。');
