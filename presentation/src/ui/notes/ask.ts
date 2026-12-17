import { gsap } from 'gsap';

import { clamp, h, icon, reflow } from './dom';
import { fallbackQaExamples, loadQaExamples, type QaExample } from './qa';
import './notes.css';

export type AskMode = 'instant' | 'research';

export interface AskOptions {
  /** 完整笔记视图根节点（position: relative） */
  root: HTMLElement;
  startAnchor?: string;
  endAnchor?: string;
  /** 初始选中文本（没有 selection anchors 时使用） */
  quote?: string;
}

interface SelectionBox {
  left: number;
  top: number;
  right: number;
  bottom: number;
  width: number;
  height: number;
}

export interface AskView {
  el: HTMLElement;
  selectRange(startAnchor?: string, endAnchor?: string): gsap.core.Timeline;
  settleSelectRange(startAnchor?: string, endAnchor?: string): void;
  showSelectionMenu(): gsap.core.Timeline;
  settleShowSelectionMenu(): void;
  hoverMenuAction(mode: AskMode): gsap.core.Timeline;
  settleHoverMenuAction(mode: AskMode): void;
  clearMenuHover(): gsap.core.Timeline;
  openAskCard(mode?: AskMode): gsap.core.Timeline;
  settleOpenAskCard(mode?: AskMode): void;
  typeQuestion(text: string): gsap.core.Timeline;
  settleTypeQuestion(text: string): void;
  openModeMenu(): gsap.core.Timeline;
  settleOpenModeMenu(): void;
  pickMode(mode: AskMode): gsap.core.Timeline;
  settlePickMode(mode: AskMode): void;
  send(): gsap.core.Timeline;
  settleSend(): void;
  expandAnswer(): gsap.core.Timeline;
  settleExpandAnswer(): void;
  streamAnswer(): gsap.core.Timeline;
  settleStreamAnswer(): void;
  getSelectedText(): string;
  getQuestion(): string;
  getMode(): AskMode;
  readonly selectionStart: HTMLElement | null;
  readonly selectionEnd: HTMLElement | null;
}

const MODE_LABEL: Record<AskMode, string> = { instant: '快速', research: '深度' };
const MODE_FULL_LABEL: Record<AskMode, string> = { instant: '快速提问', research: '深度提问' };
const DEFAULT_QUOTE = '先建立算子范数与有界线性算子，再用它们定义 Fréchet 导数。';
const ANSWER_LEAD = '提问有两种模式。';
const HIGHLIGHT_GRADIENT = 'linear-gradient(rgba(31, 111, 235, 0.28), rgba(31, 111, 235, 0.28))';

export function createAsk(options: AskOptions): AskView {
  const root = options.root;
  const startAnchor = options.startAnchor ?? 'ask-sel-start';
  const endAnchor = options.endAnchor ?? 'ask-sel-end';

  let selectionStartEl: HTMLElement | null = null;
  let selectionEndEl: HTMLElement | null = null;
  let selectedText = options.quote ?? DEFAULT_QUOTE;
  let question = '';
  let mode: AskMode = 'instant';
  let sent = false;
  let marks: HTMLElement[] = [];
  let selectionBox: SelectionBox | null = null;
  let lastRect: DOMRect | null = null;
  let highlightPhase: 'idle' | 'animating' | 'done' = 'idle';
  let highlightTimeline: gsap.core.Timeline | null = null;

  const layer = h('div', 'nt-ask-layer');

  /* ---------------- 选区浮层（两个按钮：快速 / 深度） ---------------- */
  const menu = h('div', 'nt-sel-menu');
  menu.style.display = 'none';
  const menuActions = new Map<AskMode, HTMLButtonElement>();

  function buildMenuAction(key: AskMode): HTMLButtonElement {
    const button = h('button', `nt-sel-action nt-sel-action--${key}`);
    button.type = 'button';
    button.dataset.mode = key;
    button.dataset.anchor = key === 'instant' ? 'sel-menu-ask' : 'sel-menu-ask-research';
    const actionIcon = h('span', 'nt-sel-action-icon');
    actionIcon.append(icon(key === 'instant' ? 'bolt' : 'search', 21));
    const label = h('span', 'nt-sel-action-label');
    label.textContent = key === 'instant' ? '提问（快速）' : '提问（深度）';
    if (key === 'instant') label.dataset.anchor = 'sel-menu-ask-instant';
    button.append(actionIcon, label);
    menu.append(button);
    menuActions.set(key, button);
    return button;
  }

  buildMenuAction('instant');
  buildMenuAction('research');
  layer.append(menu);

  /* ---------------- 提问 / 回答线程 ---------------- */
  const thread = h('div', 'nt-ask-thread');
  thread.style.display = 'none';

  const askCard = h('form', 'nt-ask-card');
  const askHead = h('header', 'nt-ask-head');
  const askBadge = h('span', 'nt-ask-badge');
  askBadge.textContent = '问';
  const askTitle = h('h3', 'nt-ask-title');
  askTitle.textContent = '提问';
  const askModeBadge = h('span', 'nt-ask-mode-badge');
  askModeBadge.textContent = MODE_LABEL.instant;
  askHead.append(askBadge, askTitle, askModeBadge);

  const quote = h('blockquote', 'nt-ask-quote');
  quote.textContent = DEFAULT_QUOTE;

  const inputWrap = h('div', 'nt-ask-input-wrap');
  inputWrap.dataset.anchor = 'ask-input';
  inputWrap.setAttribute('role', 'textbox');
  inputWrap.setAttribute('aria-label', '输入问题');
  const inputText = h('span', 'nt-ask-input-text');
  const caret = h('span', 'nt-ask-caret');
  const placeholder = h('span', 'nt-ask-placeholder');
  placeholder.textContent = '输入问题';
  inputWrap.append(inputText, caret, placeholder);

  const actions = h('div', 'nt-ask-actions');
  const modeWrap = h('div', 'nt-ask-mode-wrap');
  const modeTrigger = h('button', 'nt-ask-mode');
  modeTrigger.type = 'button';
  modeTrigger.dataset.anchor = 'ask-mode';
  const modeDot = h('span', 'nt-ask-mode-dot');
  const modeLabel = h('span', 'nt-ask-mode-label');
  modeLabel.textContent = MODE_LABEL.instant;
  const modeChevron = h('span', 'nt-ask-mode-chevron');
  modeChevron.append(icon('chevron', 18));
  modeTrigger.append(modeDot, modeLabel, modeChevron);

  const modeMenu = h('div', 'nt-ask-mode-menu');
  modeMenu.style.display = 'none';
  const modeOptions = new Map<AskMode, HTMLButtonElement>();
  for (const key of ['instant', 'research'] as AskMode[]) {
    const option = h('button', 'nt-ask-mode-option');
    option.type = 'button';
    option.dataset.mode = key;
    option.dataset.anchor = `ask-mode-${key}`;
    const optionIcon = h('span', 'nt-ask-mode-option-icon');
    optionIcon.append(icon(key === 'instant' ? 'bolt' : 'search', 22));
    const textWrap = h('span', 'nt-ask-mode-option-text');
    const optionTitle = h('strong');
    optionTitle.textContent = MODE_LABEL[key];
    const optionDesc = h('span');
    optionDesc.textContent = key === 'instant' ? '秒级，就地回答' : '深入检索，带来源';
    textWrap.append(optionTitle, optionDesc);
    const check = h('span', 'nt-ask-mode-check');
    check.append(icon('check', 18));
    option.append(optionIcon, textWrap, check);
    modeMenu.append(option);
    modeOptions.set(key, option);
  }
  modeWrap.append(modeTrigger, modeMenu);

  const cancelBtn = h('button', 'nt-ask-cancel');
  cancelBtn.type = 'button';
  cancelBtn.textContent = '取消';
  const sendBtn = h('button', 'nt-ask-send');
  sendBtn.type = 'button';
  sendBtn.dataset.anchor = 'ask-send';
  const sendIcon = h('span', 'nt-ask-send-icon');
  sendIcon.append(icon('send', 20));
  const sendLabel = h('span');
  sendLabel.textContent = '发送';
  sendBtn.append(sendIcon, sendLabel);
  actions.append(modeWrap, cancelBtn, sendBtn);

  const compactQuestion = h('div', 'nt-ask-compact');
  const compactMode = h('span', 'nt-ask-compact-mode');
  const compactText = h('span', 'nt-ask-compact-text');
  compactQuestion.append(compactMode, compactText);

  askCard.append(askHead, quote, inputWrap, actions, compactQuestion);

  /* ---------------- 回答卡 ---------------- */
  const answerCard = h('article', 'nt-answer-card');
  answerCard.style.display = 'none';
  const answerHead = h('header', 'nt-answer-head');
  const answerBadge = h('span', 'nt-answer-badge');
  answerBadge.textContent = '答';
  const answerTitle = h('h3', 'nt-answer-title');
  answerTitle.textContent = MODE_FULL_LABEL.instant;
  const answerStatus = h('span', 'nt-answer-status');
  answerStatus.innerHTML = '<span class="nt-answer-status-icon"></span><span class="nt-answer-status-text">正在回答</span>';
  const answerMode = h('span', 'nt-answer-mode-tag sk-mono');
  answerMode.textContent = 'instant';
  answerHead.append(answerBadge, answerTitle, answerStatus, answerMode);

  const answerExpand = h('button', 'nt-answer-expand');
  answerExpand.type = 'button';
  answerExpand.dataset.anchor = 'ask-expand';
  const answerExpandIcon = h('span', 'nt-answer-expand-icon');
  answerExpandIcon.append(icon('chevron', 18));
  const answerExpandText = h('span');
  answerExpandText.textContent = '展开回答';
  answerExpand.append(answerExpandText, answerExpandIcon);

  const stream = h('div', 'nt-answer-stream');
  const streamLead = h('p', 'nt-answer-lead');
  const streamChars: HTMLSpanElement[] = [];
  for (const ch of ANSWER_LEAD) {
    const span = h('span', 'nt-answer-char');
    span.textContent = ch;
    streamChars.push(span);
    streamLead.append(span);
  }
  const streamCaret = h('span', 'nt-answer-caret');

  const compare = h('div', 'nt-mode-compare');
  const instantCard = buildModeCard('instant', {
    icon: 'bolt',
    title: '快速',
    subtitle: 'instant',
  });
  const researchCard = buildModeCard('research', {
    icon: 'search',
    title: '深度',
    subtitle: 'research',
  });
  compare.append(instantCard, researchCard);

  function applyModeExample(card: HTMLElement, item: QaExample): void {
    const box = card.querySelector<HTMLElement>('.nt-mode-card-example');
    if (!box) return;
    box.classList.toggle('is-real', item.real);
    const quote = box.querySelector<HTMLElement>('.nt-mode-card-example-quote');
    if (quote) quote.textContent = item.quote;
    const question = box.querySelector<HTMLElement>('.nt-mode-card-example-question');
    if (question) question.textContent = item.question;
    const answer = box.querySelector<HTMLElement>('.nt-mode-card-example-answer');
    if (answer) answer.textContent = item.summary;
  }

  const fallbackExamples = fallbackQaExamples();
  applyModeExample(instantCard, fallbackExamples.instant);
  applyModeExample(researchCard, fallbackExamples.research);
  void loadQaExamples().then((examples) => {
    applyModeExample(instantCard, examples.instant);
    applyModeExample(researchCard, examples.research);
  });

  streamLead.append(streamCaret);
  const streamItems: HTMLElement[] = [streamLead, compare];
  stream.append(streamLead, compare);

  answerCard.append(answerHead, answerExpand, stream);
  thread.append(askCard, answerCard);
  layer.append(thread);

  root.append(layer);

  function buildModeCard(
    key: AskMode,
    data: { icon: 'bolt' | 'search'; title: string; subtitle: string },
  ): HTMLElement {
    const card = h('div', `nt-mode-card nt-mode-card--${key}`);
    card.dataset.mode = key;
    const head = h('div', 'nt-mode-card-head');
    const iconWrap = h('span', 'nt-mode-card-icon');
    iconWrap.append(icon(data.icon, 28));
    const title = h('h4', 'nt-mode-card-title');
    title.textContent = data.title;
    const sub = h('span', 'nt-mode-card-sub');
    sub.textContent = data.subtitle;
    head.append(iconWrap, title, sub);

    const example = h('div', 'nt-mode-card-example');
    const exampleHead = h('div', 'nt-mode-card-example-head');
    const exampleLabel = h('span', 'nt-mode-card-example-label');
    exampleLabel.textContent = '真实记录';
    exampleHead.append(exampleLabel);
    const exampleQuote = h('blockquote', 'nt-mode-card-example-quote');
    const exampleQuestion = h('p', 'nt-mode-card-example-question');
    const exampleAnswer = h('p', 'nt-mode-card-example-answer');
    example.append(exampleHead, exampleQuote, exampleQuestion, exampleAnswer);

    card.append(head, example);
    return card;
  }

  function rootRect(): DOMRect {
    return root.getBoundingClientRect();
  }

  /** #stage 被 CSS transform:scale(s) 缩放时，把 getBoundingClientRect 屏幕像素换算回逻辑像素。 */
  function rootScale(): number {
    const rr = rootRect();
    if (root.offsetWidth > 0 && rr.width > 0) return rr.width / root.offsetWidth;
    const stageEl = document.getElementById('stage');
    if (stageEl) {
      const s = parseFloat(stageEl.style.getPropertyValue('--stage-scale'));
      if (Number.isFinite(s) && s > 0) return s;
    }
    return 1;
  }

  function rootLogicalSize(): { width: number; height: number } {
    const rr = rootRect();
    const s = rootScale();
    return {
      width: root.offsetWidth || rr.width / s,
      height: root.offsetHeight || rr.height / s,
    };
  }

  function clearMarks(): void {
    if (highlightTimeline) {
      highlightTimeline.kill();
      highlightTimeline = null;
    }
    highlightPhase = 'idle';
    for (const mark of marks) {
      const parent = mark.parentElement;
      mark.replaceWith(...mark.childNodes);
      parent?.normalize();
    }
    marks = [];
  }

  function wrapSelection(startEl: HTMLElement, endEl: HTMLElement): HTMLElement[] {
    const range = document.createRange();
    range.setStart(startEl, 0);
    range.setEnd(endEl, endEl.childNodes.length);
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const nodes: Text[] = [];
    let node = walker.nextNode();
    while (node) {
      if (node.nodeType === Node.TEXT_NODE && range.intersectsNode(node)) {
        const text = node as Text;
        if (text.data.trim().length) nodes.push(text);
      }
      node = walker.nextNode();
    }
    const quoteText = range.toString().replace(/\s+/g, ' ').trim();
    const created: HTMLElement[] = [];
    for (const textNode of nodes) {
      const mark = h('mark', 'nt-sel-mark');
      mark.textContent = textNode.data;
      textNode.replaceWith(mark);
      created.push(mark);
    }
    selectedText = quoteText || selectedText;
    return created;
  }

  function selectionBounds(): SelectionBox | null {
    if (!marks.length) return null;
    const rr = rootRect();
    const s = rootScale();
    let left = Number.POSITIVE_INFINITY;
    let top = Number.POSITIVE_INFINITY;
    let right = Number.NEGATIVE_INFINITY;
    let bottom = Number.NEGATIVE_INFINITY;
    for (const mark of marks) {
      const rect = mark.getBoundingClientRect();
      if (rect.width === 0 && rect.height === 0) continue;
      left = Math.min(left, rect.left);
      top = Math.min(top, rect.top);
      right = Math.max(right, rect.right);
      bottom = Math.max(bottom, rect.bottom);
      lastRect = rect;
    }
    if (!Number.isFinite(left)) return null;
    return {
      left: (left - rr.left) / s,
      top: (top - rr.top) / s,
      right: (right - rr.left) / s,
      bottom: (bottom - rr.top) / s,
      width: (right - left) / s,
      height: (bottom - top) / s,
    };
  }

  function positionMenu(): void {
    selectionBox = selectionBounds() ?? selectionBox;
    if (!selectionBox) return;
    menu.style.display = 'flex';
    reflow(menu);
    const rr = rootRect();
    const s = rootScale();
    const size = rootLogicalSize();
    const width = menu.offsetWidth;
    const height = menu.offsetHeight;
    const anchorX = lastRect ? (lastRect.right - rr.left) / s : selectionBox.right;
    let left = anchorX - width / 2;
    let top = selectionBox.top - height - 14;
    if (top < 16) top = selectionBox.bottom + 14;
    left = clamp(left, 16, Math.max(16, size.width - width - 16));
    top = clamp(top, 16, Math.max(16, size.height - height - 16));
    menu.style.left = `${left}px`;
    menu.style.top = `${top}px`;
  }

  /** 提问框紧贴标出文字的右上方（绝不遮挡选区高亮，也不受 #stage 缩放错位）。 */
  function positionThreadNearSelection(): void {
    selectionBox = selectionBounds() ?? selectionBox;
    const size = rootLogicalSize();
    const width = Math.min(720, size.width - 64);
    thread.style.width = `${width}px`;
    thread.style.display = 'flex';
    reflow(thread);
    const height = thread.offsetHeight;
    const box = selectionBox;
    let left: number;
    let top: number;
    if (box) {
      // 水平方向以标出文字右半段为起点向右延展，垂直方向紧贴标出文字正上方 14px
      left = box.left + box.width * 0.35;
      if (left + width > size.width - 24) {
        left = Math.max(24, box.right - width + 40);
      }
      top = box.top - height - 14;
      if (top < 16) {
        top = Math.min(size.height - height - 16, box.bottom + 16);
      }
    } else {
      left = (size.width - width) / 2;
      top = (size.height - height) / 2;
    }
    left = clamp(left, 20, Math.max(20, size.width - width - 20));
    top = clamp(top, 16, Math.max(16, size.height - height - 16));
    thread.style.left = `${left}px`;
    thread.style.top = `${top}px`;
  }

  function positionThreadForAnswer(): void {
    const size = rootLogicalSize();
    const width = Math.min(1160, Math.max(320, size.width - 64));
    thread.style.width = `${width}px`;
    thread.style.display = 'flex';
    thread.classList.add('is-answer');
    reflow(thread);
    const height = thread.offsetHeight;
    const left = Math.max(16, (size.width - width) / 2);
    const maxTop = Math.max(16, size.height - height - 16);
    const top = clamp((size.height - height) / 2, 16, maxTop);
    thread.style.left = `${left}px`;
    thread.style.top = `${top}px`;
  }

  function updateModeUi(): void {
    modeLabel.textContent = MODE_LABEL[mode];
    askModeBadge.textContent = MODE_LABEL[mode];
    modeTrigger.dataset.mode = mode;
    answerMode.textContent = mode;
    answerTitle.textContent = MODE_FULL_LABEL[mode];
    for (const [key, option] of modeOptions) {
      option.classList.toggle('is-selected', key === mode);
      option.setAttribute('aria-checked', key === mode ? 'true' : 'false');
    }
    answerCard.dataset.mode = mode;
    askCard.dataset.mode = mode;
  }

  function setQuestion(text: string): void {
    question = text;
    inputText.textContent = text;
    placeholder.style.display = text ? 'none' : 'block';
    inputWrap.classList.toggle('has-text', Boolean(text));
  }

  function setAnswerStatus(state: 'streaming' | 'done'): void {
    answerStatus.className = `nt-answer-status nt-answer-status--${state}`;
    const iconEl = answerStatus.querySelector<HTMLElement>('.nt-answer-status-icon');
    const textEl = answerStatus.querySelector<HTMLElement>('.nt-answer-status-text');
    if (iconEl) {
      iconEl.innerHTML = '';
      iconEl.append(icon(state === 'done' ? 'check' : 'loader', 18));
    }
    if (textEl) textEl.textContent = state === 'done' ? '已回答' : '正在回答';
  }

  function setAnswerExpanded(expanded: boolean): void {
    answerCard.classList.toggle('is-collapsed', !expanded);
  }

  function ensureAnswerContent(): void {
    updateModeUi();
    setAnswerStatus('streaming');
    for (const item of streamItems) item.style.opacity = '1';
    for (const char of streamChars) char.style.opacity = '1';
  }

  function applySentState(): void {
    if (sent) {
      ensureAnswerContent();
      return;
    }
    sent = true;
    ensureAnswerContent();
    const fromLeft = thread.offsetLeft;
    const fromTop = thread.offsetTop;
    askCard.classList.add('is-sent');
    compactMode.textContent = MODE_LABEL[mode];
    compactText.textContent = question || '什么是提问功能？';
    answerCard.style.display = 'flex';
    setAnswerExpanded(true);
    positionThreadForAnswer();
    thread.dataset.fromX = String(fromLeft - thread.offsetLeft);
    thread.dataset.fromY = String(fromTop - thread.offsetTop);
    reflow(thread);
  }

  function resetThread(): void {
    sent = false;
    question = '';
    setQuestion('');
    quote.textContent = selectedText;
    askCard.classList.remove('is-sent');
    answerCard.style.display = 'none';
    thread.classList.remove('is-answer');
    setAnswerExpanded(false);
    updateModeUi();
    modeMenu.style.display = 'none';
    menu.style.display = 'none';
    thread.style.display = 'none';
    thread.style.removeProperty('width');
    thread.style.removeProperty('left');
    thread.style.removeProperty('top');
    for (const item of streamItems) item.style.opacity = '1';
    for (const char of streamChars) char.style.opacity = '1';
    setAnswerStatus('streaming');
  }

  /* ---------- 选区高亮：拖拽期间自左向右平滑铺开、停留后不消失 ---------- */
  function paintMarkStart(mark: HTMLElement): void {
    mark.style.backgroundImage = HIGHLIGHT_GRADIENT;
    mark.style.backgroundRepeat = 'no-repeat';
    mark.style.backgroundPosition = '0 0';
    mark.style.backgroundSize = '0% 100%';
    mark.style.backgroundColor = 'transparent';
  }

  function paintMarkFinal(mark: HTMLElement): void {
    mark.style.backgroundImage = HIGHLIGHT_GRADIENT;
    mark.style.backgroundRepeat = 'no-repeat';
    mark.style.backgroundPosition = '0 0';
    mark.style.backgroundSize = '100% 100%';
    mark.style.backgroundColor = 'transparent';
  }

  function ensureSelectionMarks(start = startAnchor, end = endAnchor): boolean {
    const s = root.querySelector<HTMLElement>(`[data-anchor="${start}"]`);
    const e = root.querySelector<HTMLElement>(`[data-anchor="${end}"]`);
    if (!s || !e) return false;
    if (
      selectionStartEl === s &&
      selectionEndEl === e &&
      marks.length > 0 &&
      marks.every((mark) => mark.isConnected)
    ) {
      selectionBox = selectionBounds();
      quote.textContent = selectedText;
      return true;
    }
    clearMarks();
    selectionStartEl = s;
    selectionEndEl = e;
    marks = wrapSelection(s, e);
    selectionBox = selectionBounds();
    quote.textContent = selectedText;
    return marks.length > 0;
  }

  function buildHighlightTimeline(duration: number, animate: boolean): gsap.core.Timeline {
    const tl = gsap.timeline({ paused: true });
    const ordered = marks.filter((mark) => mark.isConnected);
    if (!ordered.length) return tl;
    if (!animate) {
      ordered.forEach(paintMarkFinal);
      return tl;
    }
    ordered.forEach(paintMarkStart);
    const widths = ordered.map((mark) => Math.max(1, mark.getBoundingClientRect().width));
    const total = widths.reduce((sum, width) => sum + width, 0) || 1;
    let at = 0;
    ordered.forEach((mark, index) => {
      const segmentDuration = Math.max(0.04, duration * (widths[index] / total));
      const proxy = { p: 0 };
      tl.to(
        proxy,
        {
          p: 1,
          duration: segmentDuration,
          ease: 'none',
          onUpdate: () => {
            mark.style.backgroundSize = `${(proxy.p * 100).toFixed(2)}% 100%`;
          },
          onComplete: () => paintMarkFinal(mark),
        },
        at,
      );
      at += segmentDuration;
    });
    return tl;
  }

  function startHighlight(duration: number, animate: boolean): gsap.core.Timeline {
    if (highlightTimeline) {
      highlightTimeline.kill();
      highlightTimeline = null;
    }
    if (!animate) {
      marks.forEach(paintMarkFinal);
      highlightPhase = 'done';
      return gsap.timeline({ paused: true });
    }
    const tl = buildHighlightTimeline(duration, true);
    highlightPhase = 'animating';
    highlightTimeline = tl;
    tl.eventCallback('onComplete', () => {
      marks.forEach(paintMarkFinal);
      highlightPhase = 'done';
      if (highlightTimeline === tl) highlightTimeline = null;
    });
    return tl;
  }

  function selectRange(start = startAnchor, end = endAnchor): gsap.core.Timeline {
    menu.style.display = 'none';
    if (!ensureSelectionMarks(start, end)) {
      clearMarks();
      selectedText = options.quote ?? DEFAULT_QUOTE;
      return gsap.timeline({ paused: true });
    }
    if (highlightPhase === 'animating' || highlightPhase === 'done') {
      return gsap.timeline({ paused: true });
    }
    return startHighlight(0.42, true);
  }

  function settleSelectRange(start = startAnchor, end = endAnchor): void {
    menu.style.display = 'none';
    if (!ensureSelectionMarks(start, end)) return;
    if (highlightTimeline) {
      highlightTimeline.kill();
      highlightTimeline = null;
    }
    marks.forEach(paintMarkFinal);
    highlightPhase = 'done';
  }

  /* 监听虚拟鼠标 dragSelect 生成的 .vcur-select：选区一被按下就开始真实文字范围高亮 */
  function maybeStartDragHighlight(): void {
    if (!root.isConnected || !layer.isConnected) return;
    if (highlightPhase !== 'idle') return;
    const s = root.querySelector<HTMLElement>(`[data-anchor="${startAnchor}"]`);
    const e = root.querySelector<HTMLElement>(`[data-anchor="${endAnchor}"]`);
    if (!s || !e) return;
    const rr = rootRect();
    const sr = s.getBoundingClientRect();
    const er = e.getBoundingClientRect();
    if (sr.bottom < rr.top || er.top > rr.bottom) return;
    if (!ensureSelectionMarks(startAnchor, endAnchor)) return;
    const tl = startHighlight(0.55, true);
    highlightTimeline = tl;
    tl.play();
  }

  const selectObserver = new MutationObserver((mutations) => {
    if (!layer.isConnected) {
      selectObserver.disconnect();
      return;
    }
    for (const mutation of mutations) {
      for (const node of Array.from(mutation.addedNodes)) {
        if (!(node instanceof HTMLElement)) continue;
        if (node.classList.contains('vcur-select') || node.querySelector('.vcur-select')) {
          maybeStartDragHighlight();
          return;
        }
      }
    }
  });
  if (document.body) selectObserver.observe(document.body, { childList: true, subtree: true });

  function hoverMenuAction(next: AskMode): gsap.core.Timeline {
    const target = menuActions.get(next);
    const tl = gsap.timeline({ paused: true });
    for (const [key, button] of menuActions) {
      button.classList.toggle('is-hover', key === next);
      if (key !== next) {
        tl.to(button, { scale: 1, y: 0, duration: 0.16, ease: 'power2.out' }, 0);
      }
    }
    if (target) {
      tl.to(target, { scale: 1.035, y: -2, duration: 0.2, ease: 'power2.out' }, 0);
    }
    return tl;
  }

  function settleHoverMenuAction(next: AskMode): void {
    for (const [key, button] of menuActions) {
      button.classList.toggle('is-hover', key === next);
      gsap.set(button, { scale: 1, y: 0 });
    }
    const target = menuActions.get(next);
    if (target) gsap.set(target, { scale: 1.035, y: -2 });
  }

  function clearMenuHover(): gsap.core.Timeline {
    const tl = gsap.timeline({ paused: true });
    for (const button of menuActions.values()) {
      button.classList.remove('is-hover');
      tl.to(button, { scale: 1, y: 0, duration: 0.16, ease: 'power2.out' }, 0);
    }
    return tl;
  }

  function showSelectionMenu(): gsap.core.Timeline {
    positionMenu();
    const tl = gsap.timeline({ paused: true });
    tl.fromTo(
      menu,
      { opacity: 0, y: 8, scale: 0.96 },
      { opacity: 1, y: 0, scale: 1, duration: 0.28, ease: 'power3.out' },
    );
    return tl;
  }

  function settleShowSelectionMenu(): void {
    positionMenu();
    gsap.set(menu, { opacity: 1, y: 0, scale: 1 });
  }

  function openAskCard(nextMode?: AskMode): gsap.core.Timeline {
    menu.style.display = 'none';
    resetThread();
    if (nextMode) {
      mode = nextMode;
      updateModeUi();
    }
    quote.textContent = selectedText;
    positionThreadNearSelection();
    const tl = gsap.timeline({ paused: true });
    tl.fromTo(
      thread,
      { opacity: 0, y: 18, scale: 0.985 },
      { opacity: 1, y: 0, scale: 1, duration: 0.38, ease: 'power3.out' },
    );
    tl.fromTo(
      quote,
      { opacity: 0, y: 6 },
      { opacity: 1, y: 0, duration: 0.26, ease: 'power2.out' },
      0.08,
    );
    return tl;
  }

  function settleOpenAskCard(nextMode?: AskMode): void {
    menu.style.display = 'none';
    resetThread();
    if (nextMode) {
      mode = nextMode;
      updateModeUi();
    }
    quote.textContent = selectedText;
    thread.style.display = 'flex';
    thread.style.opacity = '1';
    positionThreadNearSelection();
    gsap.set(thread, { opacity: 1, y: 0, scale: 1 });
  }

  function typeQuestion(text: string): gsap.core.Timeline {
    setQuestion(text);
    const tl = gsap.timeline({ paused: true });
    const proxy = { n: text.length };
    tl.fromTo(
      proxy,
      { n: 0 },
      {
        n: text.length,
        duration: clamp(text.length * 0.075, 0.6, 2.6),
        ease: 'none',
        onUpdate: () => {
          inputText.textContent = text.slice(0, Math.round(proxy.n));
          placeholder.style.display = 'none';
          inputWrap.classList.add('has-text');
        },
        onComplete: () => setQuestion(text),
      },
    );
    tl.fromTo(
      caret,
      { opacity: 1 },
      { opacity: 1, duration: 0.2 },
      0,
    );
    return tl;
  }

  function settleTypeQuestion(text: string): void {
    setQuestion(text);
    placeholder.style.display = 'none';
    inputWrap.classList.add('has-text');
    gsap.set(caret, { opacity: 1 });
  }

  function openModeMenu(): gsap.core.Timeline {
    modeMenu.style.display = 'flex';
    reflow(modeMenu);
    const tl = gsap.timeline({ paused: true });
    tl.fromTo(
      modeMenu,
      { opacity: 0, y: -6, scale: 0.98 },
      { opacity: 1, y: 0, scale: 1, duration: 0.24, ease: 'power3.out' },
    );
    tl.fromTo(
      modeChevron,
      { rotate: 0 },
      { rotate: 180, duration: 0.24, ease: 'power2.out' },
      0,
    );
    return tl;
  }

  function settleOpenModeMenu(): void {
    modeMenu.style.display = 'flex';
    gsap.set(modeMenu, { opacity: 1, y: 0, scale: 1 });
    gsap.set(modeChevron, { rotate: 180 });
  }

  function pickMode(next: AskMode): gsap.core.Timeline {
    mode = next;
    updateModeUi();
    modeMenu.style.display = 'none';
    const tl = gsap.timeline({ paused: true });
    tl.fromTo(
      modeTrigger,
      { scale: 0.94, backgroundColor: '#d3e3fd' },
      { scale: 1, backgroundColor: '#ffffff', duration: 0.3, ease: 'back.out(1.5)' },
    );
    tl.fromTo(
      modeLabel,
      { y: -4, opacity: 0.4 },
      { y: 0, opacity: 1, duration: 0.24, ease: 'power2.out' },
      0,
    );
    if (sent && answerCard.style.display !== 'none') {
      tl.fromTo(
        answerMode,
        { scale: 0.9, opacity: 0.5 },
        { scale: 1, opacity: 1, duration: 0.3, ease: 'back.out(1.5)' },
        0,
      );
    }
    tl.set(modeChevron, { rotate: 0 }, 0.12);
    return tl;
  }

  function settlePickMode(next: AskMode): void {
    mode = next;
    updateModeUi();
    modeMenu.style.display = 'none';
    gsap.set(modeChevron, { rotate: 0 });
    gsap.set(modeTrigger, { scale: 1 });
  }

  function send(): gsap.core.Timeline {
    const tl = gsap.timeline({ paused: true });
    if (sent) {
      tl.fromTo(sendBtn, { scale: 0.94 }, { scale: 1, duration: 0.28, ease: 'back.out(1.6)' });
      return tl;
    }
    applySentState();
    const fromX = Number(thread.dataset.fromX ?? 0);
    const fromY = Number(thread.dataset.fromY ?? 0);
    sendBtn.classList.add('is-busy');
    tl.fromTo(
      thread,
      { x: fromX, y: fromY },
      { x: 0, y: 0, duration: 0.55, ease: 'power3.inOut' },
    );
    tl.fromTo(
      answerCard,
      { opacity: 0, y: 14 },
      { opacity: 1, y: 0, duration: 0.36, ease: 'power3.out' },
      0.24,
    );
    tl.call(() => sendBtn.classList.remove('is-busy'), undefined, 0.5);
    tl.call(() => setAnswerStatus('done'), undefined, 0.62);
    tl.fromTo(
      sendBtn,
      { scale: 0.92 },
      { scale: 1, duration: 0.3, ease: 'back.out(1.7)' },
      0.02,
    );
    return tl;
  }

  function settleSend(): void {
    applySentState();
    setAnswerExpanded(true);
    thread.style.transform = 'none';
    gsap.set(thread, { x: 0, y: 0 });
    gsap.set(answerCard, { opacity: 1, y: 0 });
    sendBtn.classList.remove('is-busy');
    setAnswerStatus('done');
  }

  function streamAnswer(): gsap.core.Timeline {
    if (!sent) {
      applySentState();
    }
    ensureAnswerContent();
    answerCard.style.display = 'flex';
    setAnswerExpanded(true);
    const tl = gsap.timeline({ paused: true });
    tl.call(() => setAnswerStatus('streaming'), undefined, 0);
    tl.set([instantCard, researchCard], { opacity: 0, y: 10 }, 0);
    tl.set(streamChars, { opacity: 0 }, 0);
    tl.to(streamChars, { opacity: 1, duration: 0.06, stagger: 0.055, ease: 'none' }, 0.08);
    tl.to(streamCaret, { opacity: 0, duration: 0.2 }, 0.08 + ANSWER_LEAD.length * 0.055 + 0.1);
    tl.to(
      [instantCard, researchCard],
      { opacity: 1, y: 0, duration: 0.36, stagger: 0.2, ease: 'power3.out' },
      0.55,
    );
    tl.call(() => setAnswerStatus('done'), undefined, 1.35);
    return tl;
  }

  function settleStreamAnswer(): void {
    if (!sent) applySentState();
    ensureAnswerContent();
    answerCard.style.display = 'flex';
    setAnswerExpanded(true);
    for (const item of streamItems) {
      item.style.opacity = '1';
      item.style.transform = 'none';
    }
    for (const char of streamChars) char.style.opacity = '1';
    gsap.set(streamChars, { opacity: 1 });
    gsap.set([instantCard, researchCard], { opacity: 1, y: 0 });
    gsap.set(streamCaret, { opacity: 0 });
    setAnswerStatus('done');
  }

  updateModeUi();
  setQuestion('');
  setAnswerStatus('streaming');

  return {
    el: layer,
    selectRange,
    settleSelectRange,
    showSelectionMenu,
    settleShowSelectionMenu,
    hoverMenuAction,
    settleHoverMenuAction,
    clearMenuHover,
    openAskCard,
    settleOpenAskCard,
    typeQuestion,
    settleTypeQuestion,
    openModeMenu,
    settleOpenModeMenu,
    pickMode,
    settlePickMode,
    send,
    settleSend,
    expandAnswer: streamAnswer,
    settleExpandAnswer: settleStreamAnswer,
    streamAnswer,
    settleStreamAnswer,
    getSelectedText: () => selectedText,
    getQuestion: () => question,
    getMode: () => mode,
    get selectionStart() {
      return selectionStartEl;
    },
    get selectionEnd() {
      return selectionEndEl;
    },
  };
}
