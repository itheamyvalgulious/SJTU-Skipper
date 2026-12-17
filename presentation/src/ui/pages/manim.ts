/* ==========================================================================
   Manim 视频页（Skipper 界面风格，参考 plugins/manim/ManimPage.vue + ManimLog.vue）
   --------------------------------------------------------------------------
   状态机：idle → generating（分镜脚本 / 进度 / 日志，压缩到约 3 秒）→ preview
   版式（填满内容区 ≈1772×624）：
     idle       两栏讲义卡 + 底部流程提示
     generating 状态胶囊 + 进度条 + 生成日志（撑满高度）
     preview    播放器（16:9，高度撑满，宽 ≥1000）+ 右栏讲义切换 / 2×2 片段缩略图 / 徽章
   API：
     reveal(0) = idle，reveal(1) = preview（直接落位）
     generate() = idle → generating → preview 的完整动画；settleGenerate() = 预览完成态
     selectLecture(id) / selectClip(id) / nextClip() / playClip() / pauseClip()
   锚点：data-anchor="manim-generate" / "manim-refresh" / "manim-lecture"
   ========================================================================== */
import { gsap } from 'gsap';
import { EASE, countUp, hide, pageTimeline, show, writeCount } from './anim';
import { MANIM_CLIPS, MANIM_INTRO, MANIM_LECTURES, MANIM_LOG_LINES, type ManimClip } from './content';
import { add, assetUrl, h, iconEl } from './dom';
import './manim.css';

export interface ManimView {
  el: HTMLElement;
  reveal(i: number): gsap.core.Timeline;
  settleReveal(i: number): void;
  reset(): void;
  generate(): gsap.core.Timeline;
  settleGenerate(): void;
  selectLecture(id: string): gsap.core.Timeline;
  settleSelectLecture(id: string): void;
  selectClip(id: string): gsap.core.Timeline;
  settleSelectClip(id: string): void;
  nextClip(): gsap.core.Timeline;
  playClip(): void;
  pauseClip(): void;
  readonly activeClipId: string;
  readonly activeLectureId: string;
  readonly revealCount: number;
}

const SHOT_TOTAL = 12;

export function createManimPage(): ManimView {
  const root = h('section', 'pg-manim');
  root.dataset.state = 'idle';

  /* --- 头部 -------------------------------------------------------------- */
  const title = h('h1', 'pg-manim__title', MANIM_INTRO.title);
  const lead = h('p', 'pg-manim__lead', MANIM_INTRO.lead);
  const headline = add(h('div', 'pg-manim__headline'), title, lead);

  const selectLabel = h('span', 'pg-manim__select-label', MANIM_INTRO.lectureField);
  const select = h('button', 'sk-select pg-manim__select');
  select.type = 'button';
  select.dataset.anchor = 'manim-lecture';
  const selectText = h('span', 'pg-manim__select-text', MANIM_LECTURES[0].selectLabel);
  add(select, selectText);
  const selectField = add(h('div', 'pg-manim__selectfield'), selectLabel, select);

  const generateBtn = h('button', 'sk-btn sk-btn--primary');
  generateBtn.type = 'button';
  generateBtn.dataset.anchor = 'manim-generate';
  const generateIcon = iconEl('sparkles', 30);
  add(generateBtn, generateIcon, h('span', 'pg-manim__btn-text', MANIM_INTRO.generateLabel));

  const refreshBtn = h('button', 'sk-icon-btn pg-manim__refresh');
  refreshBtn.type = 'button';
  refreshBtn.dataset.anchor = 'manim-refresh';
  refreshBtn.appendChild(iconEl('refresh', 28));

  const actions = add(h('div', 'pg-manim__actions'), selectField, generateBtn, refreshBtn);
  const head = add(h('header', 'pg-manim__head'), headline, actions);

  /* --- idle：已发布讲义 --------------------------------------------------- */
  const lectureCards = MANIM_LECTURES.map((lecture) => {
    const card = add(
      h('div', 'pg-manim__lecture'),
      add(
        h('div', 'pg-manim__lecture-top'),
        add(h('span', 'pg-manim__lecture-icon'), iconEl('film', 34)),
        h('span', 'sk-status sk-status--done pg-manim__lecture-status', '已发布'),
      ),
      h('div', 'pg-manim__lecture-name', lecture.label),
      h('div', 'pg-manim__lecture-note', lecture.statement),
      add(
        h('div', 'pg-manim__lecture-meta'),
        h('span', 'pg-manim__lecture-dur', lecture.duration),
        h('span', 'pg-manim__lecture-src', lecture.source),
      ),
    );
    card.dataset.lecture = lecture.id;
    return card;
  });
  const idleHint = add(
    h('div', 'pg-manim__idle-hint'),
    h('span', 'pg-manim__idle-step', '讲义'),
    h('span', 'pg-manim__idle-arrow', '→'),
    h('span', 'pg-manim__idle-step', '分镜脚本'),
    h('span', 'pg-manim__idle-arrow', '→'),
    h('span', 'pg-manim__idle-step', '渲染'),
    h('span', 'pg-manim__idle-arrow', '→'),
    h('span', 'pg-manim__idle-step pg-manim__idle-step--on', '可播放的视频'),
  );
  const idle = add(h('div', 'pg-manim__idle'), add(h('div', 'pg-manim__cards'), ...lectureCards), idleHint);

  /* --- generating --------------------------------------------------------- */
  const statusPill = add(
    h('span', 'sk-status sk-status--running pg-manim__status'),
    h('i', 'sk-status__dot'),
    h('span', '', MANIM_INTRO.generatingStatus),
  );
  const elapsedEl = h('span', 'pg-manim__elapsed pg-num');
  const genHead = add(h('div', 'pg-manim__gen-head'), statusPill, elapsedEl);

  const progressLabel = h('span', 'pg-manim__progress-label', MANIM_INTRO.progressLabel);
  const progressValue = h('span', 'pg-manim__progress-value pg-num');
  const progressBar = h('div', 'sk-progress sk-progress--lg pg-manim__progress-bar');
  const progressFill = h('div', 'sk-progress__fill');
  progressFill.style.width = '0%';
  add(progressBar, add(h('div', 'sk-progress__track'), progressFill));
  const progressRow = add(
    h('div', 'pg-manim__progress'),
    add(h('div', 'pg-manim__progress-head'), progressLabel, progressValue),
    progressBar,
  );

  const logLines = MANIM_LOG_LINES.map((line) =>
    add(
      h('div', 'pg-manim__logline'),
      h('span', 'pg-manim__logtime pg-num', line.at),
      h('span', 'pg-manim__logstage', line.stage),
      h('span', 'pg-manim__logtext', line.text),
    ),
  );
  const logInner = add(h('div', 'pg-manim__log-inner'), ...logLines);
  const logPanel = add(
    h('div', 'pg-manim__log'),
    add(
      h('div', 'pg-manim__log-head'),
      add(h('span', 'pg-manim__log-title'), iconEl('terminal', 26), h('span', '', MANIM_INTRO.logTitle)),
    ),
    add(h('div', 'pg-manim__log-viewport'), logInner),
  );
  const generating = add(h('div', 'pg-manim__gen'), genHead, progressRow, logPanel);

  /* --- preview ------------------------------------------------------------ */
  const sideNote = h('div', 'pg-manim__side-note', MANIM_INTRO.previewNote);

  const video = document.createElement('video');
  video.className = 'pg-manim__video';
  video.muted = true;
  video.playsInline = true;
  video.preload = 'metadata';
  video.loop = false;
  const videoOverlay = h('div', 'pg-manim__video-overlay');
  const overlayTitle = h('div', 'pg-manim__video-title');
  const overlayRange = h('span', 'pg-manim__video-range pg-num');
  add(videoOverlay, add(h('div', 'pg-manim__video-caption'), overlayTitle, overlayRange));
  const player = add(h('div', 'pg-manim__player'), video, videoOverlay);

  const thumbs = MANIM_CLIPS.map((clip) => {
    const img = h('img', 'pg-manim__thumb-img');
    img.src = assetUrl(clip.poster);
    img.alt = clip.title;
    const thumb = add(
      h('button', 'pg-manim__thumb'),
      img,
      add(
        h('span', 'pg-manim__thumb-text'),
        h('span', 'pg-manim__thumb-title', clip.title),
        h('span', 'pg-manim__thumb-range pg-num', clip.range),
      ),
    );
    thumb.type = 'button';
    thumb.dataset.clip = clip.id;
    return thumb;
  });
  const strip = add(h('div', 'pg-manim__strip'), ...thumbs);

  const lecturePills = MANIM_LECTURES.map((lecture) => {
    const pill = h('button', 'pg-manim__lecture-pill', lecture.pillLabel);
    pill.type = 'button';
    pill.dataset.lecture = lecture.id;
    return pill;
  });
  const lectureSwitch = add(h('div', 'pg-manim__lecture-switch'), ...lecturePills);

  const side = add(
    h('div', 'pg-manim__side'),
    sideNote,
    lectureSwitch,
    strip,
    add(
      h('div', 'pg-manim__badges'),
      h('span', 'sk-badge', '1080p60'),
      h('span', 'sk-badge sk-badge--muted', '中文字幕'),
      h('span', 'sk-badge sk-badge--muted', '无音轨'),
    ),
  );

  const preview = add(
    h('div', 'pg-manim__preview'),
    add(h('div', 'pg-manim__preview-main'), player),
    side,
  );

  const stage = add(h('div', 'pg-manim__stage'), idle, generating, preview);
  add(root, head, stage);

  /* --- 状态与同步操作 ------------------------------------------------------ */
  let lectureId = MANIM_LECTURES[0].id;
  let clipId =
    MANIM_CLIPS.find((clip) => clip.lecture === lectureId && clip.id.endsWith('-2'))?.id ??
    MANIM_CLIPS[0].id;

  function clipsOf(id: string): ManimClip[] {
    return MANIM_CLIPS.filter((clip) => clip.lecture === id);
  }

  function applyLecture(id: string): void {
    if (!MANIM_LECTURES.some((lecture) => lecture.id === id)) return;
    applyLectureOnly(id);
    const first = clipsOf(id)[1] ?? clipsOf(id)[0];
    if (first) applyClip(first.id);
  }

  /** 只更新讲义 UI（不递归触发 clip 切换）。 */
  function applyLectureOnly(id: string): void {
    lectureId = id;
    const lecture = MANIM_LECTURES.find((item) => item.id === id);
    selectText.textContent = lecture ? lecture.selectLabel : '';
    lecturePills.forEach((pill) => pill.classList.toggle('is-active', pill.dataset.lecture === id));
    lectureCards.forEach((card) => card.classList.toggle('is-active', card.dataset.lecture === id));
    syncThumbs(id);
  }

  /** 缩略图条只保留当前讲义的 4 个片段（其余隐藏，避免网格出现第二行）。 */
  function syncThumbs(id: string): void {
    thumbs.forEach((thumb) => {
      const clip = MANIM_CLIPS.find((item) => item.id === thumb.dataset.clip);
      thumb.style.display = clip && clip.lecture === id ? '' : 'none';
    });
  }

  function applyClip(id: string): void {
    const clip = MANIM_CLIPS.find((item) => item.id === id);
    if (!clip) return;
    clipId = id;
    if (clip.lecture !== lectureId) applyLectureOnly(clip.lecture);
    video.poster = assetUrl(clip.poster);
    const source = assetUrl(clip.src);
    if (!video.src.endsWith(source)) {
      video.src = source;
      try {
        video.load();
      } catch {
        /* 忽略：本地文件缺失时只是黑屏 */
      }
    }
    overlayTitle.textContent = clip.title;
    overlayRange.textContent = `${clip.range} · ${clip.seconds}s`;
    thumbs.forEach((thumb) => thumb.classList.toggle('is-active', thumb.dataset.clip === id));
  }

  function playClip(): void {
    const attempt = video.play();
    if (attempt && typeof attempt.catch === 'function') attempt.catch(() => undefined);
  }

  function pauseClip(): void {
    video.pause();
  }

  video.addEventListener('ended', () => {
    const list = clipsOf(lectureId);
    const index = list.findIndex((clip) => clip.id === clipId);
    const next = list[(index + 1) % list.length];
    if (next) {
      applyClip(next.id);
      playClip();
    }
  });

  for (const thumb of thumbs) {
    thumb.addEventListener('click', () => {
      const id = thumb.dataset.clip;
      if (id) {
        applyClip(id);
        playClip();
      }
    });
  }
  for (const pill of lecturePills) {
    pill.addEventListener('click', () => {
      const id = pill.dataset.lecture;
      if (id) applyLecture(id);
    });
  }

  applyLecture(lectureId);
  selectText.textContent = MANIM_LECTURES[0].selectLabel;

  /* --- 进度 / 数值文本 ---------------------------------------------------- */
  const elapsedSpec = { el: elapsedEl, value: 34, decimals: 0, prefix: '已用 ', suffix: ' 秒' };
  const progressLabelSpec = {
    el: progressValue,
    value: SHOT_TOTAL,
    decimals: 0,
    suffix: ` / ${SHOT_TOTAL} 镜头`,
  };
  writeCount(elapsedSpec, 0);
  writeCount(progressLabelSpec, 0);

  function setState(state: 'idle' | 'generating' | 'preview'): void {
    root.dataset.state = state;
  }

  /* --- 初始状态 ---------------------------------------------------------- */
  function resetGeneratingState(): void {
    gsap.killTweensOf([generating, preview, progressFill, logInner, ...logLines]);
    gsap.set(generating, { opacity: 0, visibility: 'hidden', y: 18 });
    gsap.set(preview, { opacity: 0, visibility: 'hidden', y: 22 });
    gsap.set(logLines, { opacity: 0, x: -14 });
    gsap.set(logInner, { y: 0 });
    gsap.set(progressFill, { width: '0%' });
    writeCount(elapsedSpec, 0);
    writeCount(progressLabelSpec, 0);
  }

  function reset(): void {
    pauseClip();
    generateBtn.classList.remove('is-busy');
    gsap.killTweensOf([idle, generateBtn, ...lectureCards, idleHint]);
    setState('idle');
    gsap.set(generateBtn, { opacity: 1 });
    gsap.set(idle, { opacity: 1, y: 0, visibility: 'visible' });
    hide([...lectureCards, idleHint], 26);
    resetGeneratingState();
  }

  reset();

  /* --- 动画 -------------------------------------------------------------- */
  function reveal(i: number): gsap.core.Timeline {
    const tl = pageTimeline();
    if (i <= 0) {
      reset();
      tl.add(
        gsap.fromTo(
          lectureCards,
          { opacity: 0, y: 26, visibility: 'visible' },
          { opacity: 1, y: 0, duration: 0.62, ease: EASE.enter, stagger: 0.12, immediateRender: false },
        ),
        0,
      );
      tl.add(
        gsap.fromTo(
          idleHint,
          { opacity: 0, y: 18, visibility: 'visible' },
          { opacity: 1, y: 0, duration: 0.5, ease: EASE.enter, immediateRender: false },
        ),
        0.32,
      );
      return tl;
    }
    settleGenerate();
    return tl;
  }

  function settleReveal(i: number): void {
    if (i <= 0) {
      pauseClip();
      generateBtn.classList.remove('is-busy');
      setState('idle');
      gsap.set(generateBtn, { opacity: 1 });
      show([...lectureCards, idleHint]);
      gsap.set(idle, { opacity: 1, y: 0, visibility: 'visible' });
      resetGeneratingState();
      return;
    }
    settleGenerate();
  }

  function generate(): gsap.core.Timeline {
    resetGeneratingState();
    const tl = pageTimeline();
    const logShift = Math.max(0, MANIM_LOG_LINES.length * 58 - 300);
    /* 1) 按钮 → busy，idle 淡出 */
    tl.call(() => {
      generateBtn.classList.add('is-busy');
      setState('generating');
    }, undefined, 0);
    tl.to(generateBtn, { opacity: 0.6, duration: 0.2 }, 0);
    tl.to(idle, { opacity: 0, y: -14, duration: 0.32, ease: EASE.exit }, 0);
    tl.set(idle, { visibility: 'hidden' });
    /* 2) 生成中面板 */
    tl.to(generating, { opacity: 1, y: 0, visibility: 'visible', duration: 0.4, ease: EASE.enter }, 0.24);
    tl.add(countUp(elapsedSpec), 0.4);
    tl.add(countUp(progressLabelSpec), 0.5);
    tl.to(progressFill, { width: '100%', duration: 2.3, ease: 'power1.inOut' }, 0.55);
    logLines.forEach((line, index) => {
      tl.to(line, { opacity: 1, x: 0, duration: 0.3, ease: EASE.enter }, 0.62 + index * 0.3);
    });
    tl.to(logInner, { y: -logShift, duration: 0.8, ease: EASE.move }, 2.6);
    /* 3) 切到预览 */
    tl.call(() => setState('preview'), undefined, 3.2);
    tl.to(generating, { opacity: 0, y: -16, duration: 0.34, ease: EASE.exit }, 3.2);
    tl.set(generating, { visibility: 'hidden' });
    tl.to(preview, { opacity: 1, y: 0, visibility: 'visible', duration: 0.5, ease: EASE.enter }, 3.42);
    tl.call(() => {
      generateBtn.classList.remove('is-busy');
    }, undefined, 3.4);
    tl.to(generateBtn, { opacity: 1, duration: 0.3 }, 3.5);
    tl.call(() => {
      playClip();
    }, undefined, 3.6);
    return tl;
  }

  function settleGenerate(): void {
    generateBtn.classList.remove('is-busy');
    setState('preview');
    gsap.set(generateBtn, { opacity: 1 });
    gsap.set(idle, { opacity: 0, visibility: 'hidden' });
    gsap.set(generating, { opacity: 0, visibility: 'hidden', y: 0 });
    gsap.set(preview, { opacity: 1, y: 0, visibility: 'visible' });
    gsap.set(progressFill, { width: '100%' });
    gsap.set(logLines, { opacity: 1, x: 0 });
    writeCount(elapsedSpec, elapsedSpec.value);
    writeCount(progressLabelSpec, progressLabelSpec.value);
    playClip();
  }

  function selectLecture(id: string): gsap.core.Timeline {
    const tl = pageTimeline();
    tl.call(() => applyLecture(id));
    tl.fromTo(player, { opacity: 0.35 }, { opacity: 1, duration: 0.5, ease: EASE.enter }, 0);
    tl.call(() => {
      playClip();
    }, undefined, 0.3);
    return tl;
  }

  function settleSelectLecture(id: string): void {
    applyLecture(id);
    gsap.set(player, { opacity: 1 });
    playClip();
  }

  function selectClip(id: string): gsap.core.Timeline {
    const tl = pageTimeline();
    tl.call(() => applyClip(id));
    tl.fromTo(player, { opacity: 0.35 }, { opacity: 1, duration: 0.45, ease: EASE.enter }, 0);
    tl.call(() => {
      playClip();
    }, undefined, 0.2);
    return tl;
  }

  function settleSelectClip(id: string): void {
    applyClip(id);
    gsap.set(player, { opacity: 1 });
    playClip();
  }

  function nextClip(): gsap.core.Timeline {
    const list = clipsOf(lectureId);
    const index = list.findIndex((clip) => clip.id === clipId);
    const next = list[(index + 1) % list.length];
    return selectClip(next.id);
  }

  return {
    el: root,
    reveal,
    settleReveal,
    reset,
    generate,
    settleGenerate,
    selectLecture,
    settleSelectLecture,
    selectClip,
    settleSelectClip,
    nextClip,
    playClip,
    pauseClip,
    get activeClipId() {
      return clipId;
    },
    get activeLectureId() {
      return lectureId;
    },
    revealCount: 2,
  };
}
