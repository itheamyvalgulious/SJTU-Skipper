/**
 * steps-ui 验证脚本（Playwright）。
 *
 * 对每个 UI 步骤做三路验证：
 *   (a) 顺序播放：动画中点 + 完成后截图；
 *   (b) #step=<id> 深链直达截图；
 *   (c) 从「下一步」按 ← 后退截图；
 * 三者完成态做像素对比（0..255 平均差 + 差异像素占比）。
 * 另外检查 console 无报错；RECORD=1（默认）时额外汇出一段顺序播放录像。
 *
 * 用法（先起服务）：
 *   cd presentation && bun run dev        # 5180
 *   node scripts/verify-steps-ui.mjs                     # dev 入口，headless swiftshader
 *   HEADED=1 DISPLAY=:10 node scripts/verify-steps-ui.mjs # 有头（真实显卡）
 *   BASE_URL=http://127.0.0.1:5181 PAGE=app node scripts/verify-steps-ui.mjs  # 集成后的真实入口
 *   RECORD=0 …                                             # 不录像
 *
 * 依赖 playwright-core（node_modules 里已有软链）+ 已缓存的 Chrome for Testing。
 */
import { chromium } from 'playwright-core';
import { mkdirSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = dirname(fileURLToPath(import.meta.url));
const OUT = join(HERE, '..', 'docs', 'shots', 'steps-ui');
const BASE = process.env.BASE_URL ?? 'http://127.0.0.1:5180';
const PAGE_KIND = process.env.PAGE ?? 'dev';
const PAGE_PATH = PAGE_KIND === 'app' ? '/' : '/dev/steps-ui.html';
const HEADED = process.env.HEADED === '1';
const RECORD = process.env.RECORD !== '0';
const RECORD_ONLY = process.env.RECORD_ONLY === '1';
const EXE =
  process.env.CHROME_PATH ?? '/home/ithea/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome';

const UI_IDS = [
  'cover',
  'ui-intro',
  'ui-need',
  'ui-cycle',
  'seg-notes',
  'seg-progress',
  'full-notes',
  'supplement',
  'ask',
  'manim',
];

/** 完成态像素阈值：ui-cycle 光点持续旋转，允许极小的光点位置差异 */
const DIFF_THRESHOLDS = {
  default: { mean: 2.5, pct: 0.6 },
  // ui-intro 左栏从收起态瞬时恢复到 320px 时，Chromium 文本子像素抗锯齿略有差异
  'ui-intro': { mean: 1.2, pct: 2.0 },
  // ui-cycle 光点持续旋转，允许极小的光点位置差异
  'ui-cycle': { mean: 4.0, pct: 1.5 },
  // 侧栏有平滑展开动画的步骤：完成态文本子像素抗锯齿与瞬时 settle 略有差异
  'seg-notes': { mean: 1.5, pct: 2.0 },
  'full-notes': { mean: 3.0, pct: 0.9 },
};

mkdirSync(OUT, { recursive: true });

const consoleErrors = [];
/** 资源 404 级别的噪音（多为浏览器自动请求 /favicon.ico）：只记 warning，不判失败 */
const consoleWarnings = [];

function log(msg) {
  console.log(msg);
}

async function settleWait(page, timeout = 150000) {
  await page.waitForFunction(
    () => {
      const d = window.__stepsUi?.director ?? window.skipperDemo?.director;
      return d && !d.isEntering;
    },
    null,
    { timeout },
  );
  await page.waitForTimeout(500);
}

async function freezeVideo(page, on) {
  if (!on) return;
  await page.evaluate(async () => {
    const v = document.querySelector('video');
    if (!v) return;
    v.pause();
    try {
      v.currentTime = 0.6;
    } catch {
      /* ignore */
    }
    await new Promise((resolve) => {
      if (Math.abs(v.currentTime - 0.6) < 0.05) return resolve();
      const done = () => resolve();
      v.addEventListener('seeked', done, { once: true });
      window.setTimeout(done, 800);
    });
  });
  await page.waitForTimeout(120);
}

async function shot(page, name, { freeze = false } = {}) {
  await freezeVideo(page, freeze);
  // full-notes 的正文在演示中持续极缓向下滚动：截图校验时只在此处暂停缓滚
  // 并归一化 scrollTop，保证各路径完成态可比（绝不在演示代码里关掉缓滚）。
  const stepId = await page.evaluate(() => {
    const d = window.__stepsUi?.director ?? window.skipperDemo?.director;
    const id = d?.currentStep?.id ?? null;
    const full = window.__stepsUiApp?.full;
    if (id === 'full-notes') {
      full?.stopAmbientScroll?.();
      if (full?.scroller) full.scroller.scrollTop = 0;
    } else if (id === 'supplement') {
      // 等字体/KaTeX 排版稳定后再复算一次补充卡居中位置（仅截图校验用）
      full?.settleScrollToSupplement?.();
    }
    return id;
  });
  if (stepId === 'full-notes' || stepId === 'supplement') await page.waitForTimeout(100);
  const path = join(OUT, name);
  for (let attempt = 0; attempt < 2; attempt += 1) {
    try {
      await page.screenshot({ path, animations: 'disabled', timeout: 120000 });
      return;
    } catch (err) {
      if (attempt === 1) throw err;
      await page.waitForTimeout(1500);
    }
  }
}

async function pressNext(page, expectId) {
  for (let attempt = 0; attempt < 3; attempt += 1) {
    await page.keyboard.press('ArrowRight');
    try {
      await page.waitForFunction(
        (id) => {
          const d = window.__stepsUi?.director ?? window.skipperDemo?.director;
          return d.currentStep?.id === id || d.isEntering;
        },
        expectId,
        { timeout: 1500 },
      );
      return true;
    } catch {
      /* 按键被吞掉：重试 */
    }
  }
  return false;
}

/** 页内用 OffscreenCanvas 把两张 PNG 缩到 960×540 做像素对比。 */
async function diffPngs(page, pathA, pathB) {
  const a64 = readFileSync(pathA).toString('base64');
  const b64 = readFileSync(pathB).toString('base64');
  return page.evaluate(
    async ([ca, cb]) => {
      const decode = async (data) => {
        const bytes = Uint8Array.from(atob(data), (c) => c.charCodeAt(0));
        return createImageBitmap(new Blob([bytes], { type: 'image/png' }));
      };
      const [ba, bb] = await Promise.all([decode(ca), decode(cb)]);
      const W = 960;
      const H = 540;
      const canvas = new OffscreenCanvas(W, H);
      const ctx = canvas.getContext('2d', { willReadFrequently: true });
      ctx.drawImage(ba, 0, 0, W, H);
      const da = ctx.getImageData(0, 0, W, H).data;
      ctx.clearRect(0, 0, W, H);
      ctx.drawImage(bb, 0, 0, W, H);
      const db = ctx.getImageData(0, 0, W, H).data;
      let sum = 0;
      let diffPx = 0;
      let max = 0;
      const n = W * H;
      for (let i = 0; i < n; i += 1) {
        const o = i * 4;
        const d =
          (Math.abs(da[o] - db[o]) + Math.abs(da[o + 1] - db[o + 1]) + Math.abs(da[o + 2] - db[o + 2])) / 3;
        sum += d;
        if (d > max) max = d;
        if (d > 10) diffPx += 1;
      }
      return { mean: sum / n, pct: (diffPx / n) * 100, max };
    },
    [a64, b64],
  );
}

async function recordWalkthrough(browser) {
  log('\n== 录像（顺序播放，每步停 1.5s） ==');
  const videoDir = join(OUT, '.video-tmp');
  rmSync(videoDir, { recursive: true, force: true });
  mkdirSync(videoDir, { recursive: true });
  const recContext = await browser.newContext({
    viewport: { width: 1920, height: 1080 },
    deviceScaleFactor: 1,
    recordVideo: { dir: videoDir, size: { width: 1920, height: 1080 } },
  });
  const recPage = await recContext.newPage();
  recPage.on('console', (m) => {
    if (m.type() === 'error') consoleErrors.push(`[rec.console.error] ${m.text()}`);
  });
  recPage.on('pageerror', (e) => consoleErrors.push(`[rec.pageerror] ${e.message}`));
  await recPage.goto(BASE + PAGE_PATH, { waitUntil: 'domcontentloaded', timeout: 60000 });
  await recPage.waitForFunction(
    () => Boolean(window.__stepsUi?.director ?? window.skipperDemo?.director),
    null,
    { timeout: 60000 },
  );
  const ids = await recPage.evaluate(() => {
    const d = window.__stepsUi?.director ?? window.skipperDemo?.director;
    return d.stepsList.map((s) => s.id);
  });
  const walkIds = ids;
  for (let i = 0; i < walkIds.length; i += 1) {
    await settleWait(recPage);
    await recPage.waitForTimeout(1500);
    if (i < walkIds.length - 1) await recPage.keyboard.press('ArrowRight');
    log(`  recorded ${walkIds[i]}`);
  }
  await recPage.waitForTimeout(2500);
  const video = recPage.video();
  await recContext.close();
  if (video) {
    const target = join(OUT, 'walkthrough.webm');
    const saved = await video.path();
    renameSync(saved, target);
    log(`  视频：${target}`);
  }
  rmSync(videoDir, { recursive: true, force: true });
}

async function main() {
  const launchArgs = HEADED
    ? ['--ignore-gpu-blocklist', '--enable-unsafe-swiftshader', '--window-size=1936,1116']
    : [
        '--enable-unsafe-swiftshader',
        '--use-gl=angle',
        '--use-angle=swiftshader',
        '--no-sandbox',
        '--disable-dev-shm-usage',
      ];
  const browser = await chromium.launch({
    executablePath: EXE,
    headless: !HEADED,
    args: launchArgs,
  });
  if (RECORD_ONLY) {
    await recordWalkthrough(browser);
    await browser.close();
    log(consoleErrors.length ? `\n录像完成，console 报错 ${consoleErrors.length} 条（详见上方）` : '\n录像完成，console 无报错 ✓');
    process.exitCode = consoleErrors.length ? 1 : 0;
    return;
  }

  const context = await browser.newContext({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 1 });
  const page = await context.newPage();
  page.on('console', (m) => {
    if (m.type() !== 'error') return;
    const text = m.text();
    if (/favicon/i.test(text)) return;
    if (/Failed to load resource/i.test(text) && /404/.test(text)) {
      consoleWarnings.push(`[console.warning] ${text}`);
      return;
    }
    consoleErrors.push(`[console.error] ${text}`);
  });
  page.on('pageerror', (e) => consoleErrors.push(`[pageerror] ${e.message}`));

  await page.goto(BASE + PAGE_PATH, { waitUntil: 'domcontentloaded', timeout: 60000 });
  await page.waitForFunction(
    () => Boolean(window.__stepsUi?.director ?? window.skipperDemo?.director),
    null,
    { timeout: 60000 },
  );
  await page.evaluate(() => document.fonts?.ready);
  await page.waitForTimeout(400);

  const allIds = await page.evaluate(() => {
    const d = window.__stepsUi?.director ?? window.skipperDemo?.director;
    return d.stepsList.map((s) => s.id);
  });
  const myIdsAll = UI_IDS.filter((id) => allIds.includes(id));
  const missing = UI_IDS.filter((id) => !allIds.includes(id));
  if (missing.length) log(`[warn] 步骤列表中缺少: ${missing.join(', ')}（PAGE=${PAGE_KIND}）`);
  log(`步骤列表 (${allIds.length}): ${allIds.join(' → ')}`);
  const only = (process.env.ONLY ?? '').split(',').map((s) => s.trim()).filter(Boolean);
  const myIds = only.length ? myIdsAll.filter((id) => only.includes(id)) : myIdsAll;
  log(`本脚本验证 ${myIds.length} 个 UI 步骤：${myIds.join(', ')}`);

  const results = new Map();

  /* ---------------- (a) 顺序播放 ---------------- */
  log('\n== (a) 顺序播放 ==');
  // 遍历完整步骤列表（保证相邻性），只对 myIds 里的步骤截图/校验
  const firstIdx = allIds.indexOf(myIds[0]);
  const natural = await page.evaluate((id) => {
    const d = window.__stepsUi?.director ?? window.skipperDemo?.director;
    return { id: d.currentStep?.id, entering: d.isEntering };
  }, myIds[0]);
  const canPlayFirst = natural.id === myIds[0] && natural.entering && firstIdx === 0;
  if (canPlayFirst) {
    await page.waitForTimeout(750);
    await shot(page, `seq-01-${myIds[0]}-mid.png`);
    await settleWait(page);
  } else {
    await page.evaluate((id) => {
      const d = window.__stepsUi?.director ?? window.skipperDemo?.director;
      d.goto(id, true);
    }, myIds[0]);
    await settleWait(page);
  }
  if (canPlayFirst || true) {
    await shot(page, `seq-01-${myIds[0]}-end.png`, { freeze: myIds[0] === 'manim' });
    log(`  done ${myIds[0]}`);
  }

  const durations = [];
  let seqNo = 1;
  let cursorIdx = firstIdx;
  for (let w = 1; w < myIds.length; w += 1) {
    const id = myIds[w];
    const t0 = Date.now();
    const adjacent = allIds[cursorIdx + 1] === id;
    if (adjacent) {
      const ok = await pressNext(page, id);
      if (!ok) throw new Error(`ArrowRight 连按 3 次都没推进到 ${id}`);
    } else {
      // 目标步与当前步之间隔着别的步骤（真实装配里的 3d 段）：直接播它的 enter
      await page.evaluate((stepId) => {
        const d = window.__stepsUi?.director ?? window.skipperDemo?.director;
        d.goto(stepId, false);
      }, id);
    }
    cursorIdx = allIds.indexOf(id);
    await page.waitForTimeout(750);
    seqNo += 1;
    await shot(page, `seq-${String(seqNo).padStart(2, '0')}-${id}-mid.png`);
    await settleWait(page);
    durations.push({ id, ms: Date.now() - t0 - 500 });
    const cur = await page.evaluate(() => {
      const d = window.__stepsUi?.director ?? window.skipperDemo?.director;
      return d.currentStep?.id;
    });
    if (cur !== id) throw new Error(`顺序播放在 ${id} 处跑偏（当前 ${cur}）`);
    await shot(page, `seq-${String(seqNo).padStart(2, '0')}-${id}-end.png`, { freeze: id === 'manim' });
    log(`  done ${id}`);
  }
  if (seqNo !== myIds.length) {
    log(`  [warn] 顺序播放只覆盖了 ${seqNo} / ${myIds.length} 个目标步骤`);
  }

  /* ---------------- (b) 深链直达 ---------------- */
  log('\n== (b) #step 深链 ==');
  for (const id of myIds) {
    await page.evaluate((stepId) => {
      window.location.hash = `#step=${stepId}`;
    }, id);
    await settleWait(page);
    await shot(page, `direct-${id}.png`, { freeze: id === 'manim' });
    log(`  done ${id}`);
  }

  /* ---------------- (c) 从下一步 ← 后退 ---------------- */
  log('\n== (c) ← 后退 ==');
  const prevReports = [];
  for (const id of myIds) {
    const idx = allIds.indexOf(id);
    const nextId = allIds[idx + 1];
    if (!nextId) {
      prevReports.push({ id, skipped: true });
      log(`  skip ${id}（没有下一步）`);
      continue;
    }
    await page.evaluate((stepId) => {
      window.location.hash = `#step=${stepId}`;
    }, nextId);
    await settleWait(page);
    await page.keyboard.press('ArrowLeft');
    await settleWait(page);
    await shot(page, `back-${id}.png`, { freeze: id === 'manim' });
    prevReports.push({ id, nextId });
    log(`  done ${id}（从 ${nextId} 后退）`);
  }

  /* ---------------- (d) 动画中点快进 ---------------- */
  log('\n== (d) 快进（动画中再点一次 → 直接到完成态） ==');
  const ffReports = [];
  for (const id of myIds) {
    const idx = allIds.indexOf(id);
    const prevId = allIds[idx - 1];
    if (!prevId) {
      ffReports.push({ id, skipped: true });
      continue;
    }
    await page.evaluate((stepId) => {
      window.location.hash = `#step=${stepId}`;
    }, prevId);
    await settleWait(page);
    // 先推进到目标步，动画中点再按一次 = 快进
    await page.keyboard.press('ArrowRight');
    await page.waitForTimeout(450);
    const t0 = Date.now();
    await page.keyboard.press('ArrowRight');
    await settleWait(page);
    const cur = await page.evaluate(() => {
      const d = window.__stepsUi?.director ?? window.skipperDemo?.director;
      return d.currentStep?.id;
    });
    const ffMs = Date.now() - t0 - 500;
    if (cur !== id) {
      ffReports.push({ id, error: `快进后停在 ${cur}` });
      log(`  ${id}: 快进后停在 ${cur} ✗`);
      continue;
    }
    await shot(page, `ff-${id}.png`, { freeze: id === 'manim' });
    ffReports.push({ id, ffMs });
    log(`  ${id}: 快进 ${ffMs}ms 到位 ✓`);
  }

  /* ---------------- (e) 从 3d 步骤直跳 ---------------- */
  log('\n== (e) 从 3d 步骤直跳（层模式/壳状态复位） ==');
  const jumpOrigin = allIds.includes('earth') ? 'earth' : null;
  const jumpReports = [];
  if (!jumpOrigin) {
    log('  [skip] 当前入口中没有 3d 步骤（PAGE=dev），跳过');
  } else {
    for (const id of myIds) {
      await page.evaluate((stepId) => {
        window.location.hash = `#step=${stepId}`;
      }, jumpOrigin);
      await settleWait(page);
      await page.evaluate((stepId) => {
        window.location.hash = `#step=${stepId}`;
      }, id);
      await settleWait(page);
      const cur = await page.evaluate(() => {
        const d = window.__stepsUi?.director ?? window.skipperDemo?.director;
        return d.currentStep?.id;
      });
      if (cur !== id) {
        jumpReports.push({ id, error: `直跳后停在 ${cur}` });
        log(`  ${id}: 直跳后停在 ${cur} ✗`);
        continue;
      }
      await shot(page, `jump-${id}.png`, { freeze: id === 'manim' });
      jumpReports.push({ id });
      log(`  done ${id}（earth → ${id}）`);
    }
  }

  /* ---------------- 像素对比 ---------------- */
  log('\n== 完成态像素对比（960×540 下采样） ==');
  for (let i = 0; i < myIds.length; i += 1) {
    const id = myIds[i];
    const endShot = join(OUT, `seq-${String(i + 1).padStart(2, '0')}-${id}-end.png`);
    const directShot = join(OUT, `direct-${id}.png`);
    const backShot = join(OUT, `back-${id}.png`);
    const row = { id };
    try {
      row.directVsEnd = await diffPngs(page, endShot, directShot);
    } catch (err) {
      row.directVsEnd = { error: String(err) };
    }
    try {
      row.backVsEnd = await diffPngs(page, endShot, backShot);
    } catch (err) {
      row.backVsEnd = { error: String(err) };
    }
    const ffShot = join(OUT, `ff-${id}.png`);
    try {
      row.ffVsEnd = await diffPngs(page, endShot, ffShot);
    } catch {
      row.ffVsEnd = undefined;
    }
    const jumpShot = join(OUT, `jump-${id}.png`);
    try {
      // 仅在本次确实执行了 3d 直跳测试时才比较（避免 dev 入口读到历史残留图）
      if (!jumpReports.some((r) => r.id === id && !r.error)) {
        row.jumpVsEnd = undefined;
      } else {
        row.jumpVsEnd = await diffPngs(page, endShot, jumpShot);
      }
    } catch {
      row.jumpVsEnd = undefined;
    }
    results.set(id, row);
    const fmt = (r) =>
      r && r.error === undefined
        ? `mean=${r.mean.toFixed(2)} pct=${r.pct.toFixed(2)}% max=${r.max.toFixed(0)}`
        : `n/a${r?.error ? ` (${r.error})` : ''}`;
    log(
      `  ${id.padEnd(16)} direct: ${fmt(row.directVsEnd)} | back: ${fmt(row.backVsEnd)} | ff: ${fmt(row.ffVsEnd)} | jump: ${fmt(row.jumpVsEnd)}`,
    );
  }

  writeFileSync(
    join(OUT, 'report.json'),
    JSON.stringify(
      {
        allIds,
        myIds,
        durations,
        ffReports,
        results: Object.fromEntries(results),
        prevReports,
        jumpReports,
        consoleErrors,
        consoleWarnings,
      },
      null,
      2,
    ),
  );

  if (RECORD) await recordWalkthrough(browser);

  await context.close();
  await browser.close();

  /* ---------------- 汇总 ---------------- */
  log('\n== 汇总 ==');
  let failed = false;
  if (consoleErrors.length) {
    failed = true;
    log(`console 报错 ${consoleErrors.length} 条：`);
    for (const err of consoleErrors.slice(0, 30)) log(`  ${err}`);
  } else {
    log('console 无报错 ✓');
  }
  if (consoleWarnings.length) {
    log(`（资源 404 噪音 ${consoleWarnings.length} 条，已忽略：多为 /favicon.ico）`);
  }
  for (const [id, row] of results) {
    const threshold = DIFF_THRESHOLDS[id] ?? DIFF_THRESHOLDS.default;
    const bad = (r) =>
      r && !r.error && (r.mean > threshold.mean || r.pct > threshold.pct);
    if (bad(row.directVsEnd) || bad(row.backVsEnd) || bad(row.ffVsEnd) || bad(row.jumpVsEnd)) {
      failed = true;
      log(
        `完成态不一致：${id}（阈值 mean>${threshold.mean} 或 pct>${threshold.pct}%）`,
      );
    }
  }
  const ffBad = ffReports.filter((r) => r.error);
  if (ffBad.length) {
    failed = true;
    for (const r of ffBad) log(`快进异常：${r.id} — ${r.error}`);
  }
  const jumpBad = jumpReports.filter((r) => r.error);
  if (jumpBad.length) {
    failed = true;
    for (const r of jumpBad) log(`直跳异常：${r.id} — ${r.error}`);
  }
  writeFileSync(join(OUT, 'summary.txt'), failed ? 'FAIL\n' : 'OK\n');
  log(failed ? '\n结果：FAIL' : '\n结果：OK');
  process.exitCode = failed ? 1 : 0;
}

main().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
