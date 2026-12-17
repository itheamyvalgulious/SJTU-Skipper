/* ==========================================================================
   本地算力 / STT 页（无底框电影感 HUD，悬浮在笔记本内部 3D 主板画面之上）
   --------------------------------------------------------------------------
   两个主题：默认 dark（深色背景上可读），opts.theme = 'light' 时给界面版备用。
   reveal 分段：
     reveal(0) 标题 + 三个核心数字（countUp）+ 三次测量
     reveal(1) 4080 SUPER vs GTX 1650 对比条
     revealProgressive(duration?) 从标题一路错峰呈现到 GPU 对比条
   ========================================================================== */
import { gsap } from 'gsap';
import { EASE, countUp, hide, pageTimeline, show, staggerUp } from './anim';
import { STT } from './content';
import { add, h, iconEl } from './dom';
import './stt.css';

export interface SttOptions {
  /** 'dark'（默认，悬浮在深色 3D 主板上）/ 'light'（浅色界面备用） */
  theme?: 'dark' | 'light';
}

export interface SttView {
  el: HTMLElement;
  reveal(i: number): gsap.core.Timeline;
  revealProgressive(duration?: number): gsap.core.Timeline;
  settleReveal(i: number): void;
  readonly revealCount: number;
}

export function createSttPage(options: SttOptions = {}): SttView {
  const root = h('section', 'pg-stt');
  root.dataset.theme = options.theme ?? 'dark';

  const card = h('div', 'pg-stt__card');

  /* --- 头部（仅保留标题与本地 GPU 标，删除下方冗余小标题） -------------- */
  const badge = add(h('span', 'pg-stt__badge'), iconEl('cpu', 24), h('span', '', '本地 GPU'));
  const title = h('h1', 'pg-stt__title', STT.title);
  const headline = add(h('div', 'pg-stt__headline'), badge, title);
  const header = add(h('header', 'pg-stt__head'), headline);

  /* --- 核心数字：43.68×（三次均值）/ 37.09s / 20.7 GiB -------------------- */
  interface StatSpec {
    label: string;
    el: HTMLElement;
    value: number;
    decimals: number;
    suffix: string;
    accent?: boolean;
  }
  const stats: StatSpec[] = [];
  const statEls = [
    { label: STT.hero.speedupLabel, value: STT.hero.speedup, decimals: 2, suffix: '×', accent: true },
    { label: STT.hero.elapsedLabel, value: STT.hero.elapsed, decimals: 2, suffix: 's', accent: false },
    { label: '显存峰值', value: 20.7, decimals: 1, suffix: ' GiB', accent: false },
  ];

  const statTiles = statEls.map((spec) => {
    const valueEl = h('div', `pg-stt__stat-value pg-num${spec.accent ? ' pg-stt__stat-value--accent' : ''}`);
    const tile = add(h('div', 'pg-stt__stat'), valueEl, h('div', 'pg-stt__stat-label', spec.label));
    stats.push({
      label: spec.label,
      el: valueEl,
      value: spec.value,
      decimals: spec.decimals,
      suffix: spec.suffix,
      accent: spec.accent,
    });
    return tile;
  });
  const hero = add(h('div', 'pg-stt__hero'), ...statTiles);

  /* --- 三次测量（全宽放大、白字表头、仅表格本身加半透明深色底） ---------- */
  const headCells = STT.tableHead.map((text) => h('span', 'pg-stt__th', text));
  const tableHead = add(h('div', 'pg-stt__thead'), ...headCells);
  const tableRows = STT.variants.map((variant) =>
    add(
      h('div', 'pg-stt__tr'),
      h('span', 'pg-stt__td pg-stt__td--name', variant.label),
      h('span', 'pg-stt__td pg-num', `${variant.elapsed.toFixed(3)} s`),
      h('span', 'pg-stt__td pg-num pg-stt__td--strong', `${variant.inputSpeedup.toFixed(2)} ×`),
      h('span', 'pg-stt__td pg-num', `${variant.effectiveSpeedup.toFixed(2)} ×`),
      h('span', 'pg-stt__td pg-num', `${variant.vramMiB.toLocaleString('en-US')} MiB`),
    ),
  );
  const table = add(
    h('div', 'pg-stt__table'),
    add(
      h('div', 'pg-stt__table-head'),
      add(h('span', 'pg-stt__table-title'), iconEl('activity', 28), h('span', '', STT.tableTitle)),
    ),
    add(h('div', 'pg-stt__table-grid'), tableHead, ...tableRows),
  );

  /* --- GPU 对比条（挪到表格下方左右并排：左 GTX 1650，右 RTX 4080 SUPER，对数尺度） */
  const maxMultiple = STT.chart.max;
  const logBarPct = (value: number): number => {
    const num = Math.log(1 + Math.max(0, value));
    const den = Math.log(1 + Math.max(1, maxMultiple));
    return Math.min(100, Math.max(0, (num / den) * 100));
  };
  const gpuCards = STT.gpus.map((gpu) => {
    const valueEl = h('div', 'pg-stt__gpu-value pg-num');
    const barFill = h('div', `pg-stt__gpu-fill pg-stt__gpu-fill--${gpu.tone}`);
    barFill.style.width = '0%';
    const bar = add(h('div', 'pg-stt__gpu-bar'), barFill);
    const card2 = add(
      h('div', `pg-stt__gpu pg-stt__gpu--${gpu.tone}`),
      add(
        h('div', 'pg-stt__gpu-top'),
        add(h('span', 'pg-stt__gpu-icon'), iconEl('cpu', 26)),
        h('span', 'pg-stt__gpu-name', gpu.name),
        add(h('div', 'pg-stt__gpu-multiple'), valueEl, h('span', 'pg-stt__gpu-unit', '× 实时')),
      ),
      h('div', 'pg-stt__gpu-caption', gpu.caption),
      bar,
    );
    return { card: card2, valueEl, barFill, target: gpu.multiple };
  });
  const gpuHead = add(
    h('div', 'pg-stt__gpu-head'),
    h('span', 'pg-stt__gpu-title', STT.compareTitle),
    h('span', 'pg-stt__gpu-head-note', '对数尺度 · 实时倍率'),
  );
  const gpuRow = add(h('div', 'pg-stt__gpu-row'), ...gpuCards.map((item) => item.card));
  const gpuSection = add(h('div', 'pg-stt__gpus'), gpuHead, gpuRow);

  const body = add(h('div', 'pg-stt__body'), table, gpuSection);

  add(card, header, hero, body);
  add(root, card);

  /* --- 初始状态 ---------------------------------------------------------- */
  function reset(): void {
    killProgressive();
    gsap.killTweensOf([header, ...statTiles, table, ...tableRows, gpuSection, ...gpuCards.map((c) => c.barFill)]);
    hide(header, 22);
    hide(statTiles, 24);
    hide(table, 20);
    hide(tableRows, 14);
    hide(gpuSection, 24);
    stats.forEach((stat) => {
      stat.el.textContent = `0${stat.suffix}`;
    });
    gpuCards.forEach((item) => {
      item.barFill.style.width = '0%';
      item.valueEl.textContent = '0';
    });
  }

  let progressive: gsap.core.Timeline | null = null;
  reset();

  /* --- 动画片段 ---------------------------------------------------------- */
  function addHeader(tl: gsap.core.Timeline, at: number): void {
    tl.fromTo(
      header,
      { opacity: 0, y: 22, visibility: 'visible' },
      { opacity: 1, y: 0, duration: 0.6, ease: EASE.enter, immediateRender: false },
      at,
    );
  }

  function addStats(tl: gsap.core.Timeline, at: number): void {
    tl.add(staggerUp(statTiles, { y: 24, stagger: 0.1, duration: 0.62 }), at);
    stats.forEach((stat, index) => {
      tl.add(
        countUp({
          el: stat.el,
          value: stat.value,
          decimals: stat.decimals,
          suffix: stat.suffix,
          duration: 1.05,
        }),
        at + 0.12 + index * 0.1,
      );
    });
  }

  function addTable(tl: gsap.core.Timeline, at: number): void {
    tl.fromTo(
      table,
      { opacity: 0, y: 20, visibility: 'visible' },
      { opacity: 1, y: 0, duration: 0.58, ease: EASE.enter, immediateRender: false },
      at,
    );
    tl.add(staggerUp(tableRows, { y: 14, stagger: 0.09, duration: 0.48 }), at + 0.12);
  }

  function addGpu(tl: gsap.core.Timeline, at: number): void {
    tl.fromTo(
      gpuSection,
      { opacity: 0, y: 24, visibility: 'visible' },
      { opacity: 1, y: 0, duration: 0.6, ease: EASE.enter, immediateRender: false },
      at,
    );
    gpuCards.forEach((item, index) => {
      const start = at + 0.18 + index * 0.14;
      tl.to(item.barFill, { width: `${logBarPct(item.target).toFixed(2)}%`, duration: 0.95, ease: 'power2.out' }, start);
      tl.add(
        countUp({
          el: item.valueEl,
          value: item.target,
          decimals: item.target % 1 === 0 ? 0 : 2,
          duration: 0.95,
        }),
        start,
      );
    });
  }

  function killProgressive(): void {
    if (progressive) {
      progressive.kill();
      progressive = null;
    }
  }

  /* --- 对外动画 ---------------------------------------------------------- */
  function reveal(i: number): gsap.core.Timeline {
    const tl = pageTimeline();
    if (i <= 0) {
      reset();
      addHeader(tl, 0);
      addStats(tl, 0.22);
      addTable(tl, 0.5);
      return tl;
    }
    killProgressive();
    addGpu(tl, 0);
    return tl;
  }

  /** 镜头飞进主板时的一气呵成式渐进呈现：标题 → 核心数字 → 三次测量 → GPU 对比条 */
  function revealProgressive(duration?: number): gsap.core.Timeline {
    reset();
    const tl = pageTimeline();
    addHeader(tl, 0);
    addStats(tl, 0.5);
    addTable(tl, 1.45);
    addGpu(tl, 2.25);
    const natural = tl.duration();
    if (duration && duration > 0) {
      tl.timeScale(Math.max(0.05, natural / Math.max(0.4, duration)));
    }
    progressive = tl;
    tl.eventCallback('onComplete', () => {
      if (progressive === tl) progressive = null;
    });
    return tl;
  }

  function settleReveal(i: number): void {
    killProgressive();
    show(header);
    stats.forEach((stat, index) => {
      stat.el.textContent = `${stat.value.toFixed(stat.decimals)}${stat.suffix}`;
      show(statTiles[index]);
    });
    show(statTiles);
    show(table);
    show(tableRows);
    if (i <= 0) {
      gsap.set(gpuSection, { opacity: 0, visibility: 'hidden', y: 24 });
      gpuCards.forEach((item) => {
        gsap.set(item.barFill, { width: '0%' });
        item.valueEl.textContent = '0';
      });
      return;
    }
    show(gpuSection);
    show(gpuCards.map((item) => item.card));
    gpuCards.forEach((item) => {
      gsap.set(item.barFill, { width: `${logBarPct(item.target).toFixed(2)}%` });
      item.valueEl.textContent = item.target.toFixed(item.target % 1 === 0 ? 0 : 2);
    });
  }

  return { el: root, reveal, revealProgressive, settleReveal, revealCount: 2 };
}
