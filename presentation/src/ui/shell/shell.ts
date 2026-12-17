/* ==========================================================================
   应用壳：浏览器外框 + 顶栏 + 课程树 + 页面页签 + 右侧生成面板 + 状态栏
   --------------------------------------------------------------------------
   所有动画工厂返回 **未播放** 的 gsap timeline；同步 settle* 方法负责幂等完成态。
   交互一律通过显式方法触发（不依赖真实 DOM click）。
   ========================================================================== */
import { gsap } from 'gsap';
import '../styles/tokens.css';
import '../styles/components.css';
import './shell.css';
import { brandLogo, icon } from './icons';
import {
  CLASS_STATUS_LABEL,
  COURSES,
  DEFENSE_CLASS,
  DEFENSE_COURSE_ID,
  DEMO_CLASS,
  DEMO_COURSE_ID,
  type CourseNode,
} from './data';

export type ShellLayout = 'all' | 'center-only' | 'center+right' | 'full' | 'left+center';
export type ViewMenuItemAnchor =
  | 'view-menu-overview'
  | 'view-menu-segments'
  | 'view-menu-fullnotes'
  | 'view-menu-manim'
  | 'view-menu-review';
export type CourseFocusMode = 'defense' | 'live-class';
export type SkTimeline = ReturnType<typeof gsap.timeline>;
export type RightTab = 'class' | 'notes';

export interface ShellOptions {
  /** 是否绘制浏览器外框（默认 false） */
  browserChrome?: boolean;
  /** 初始布局（默认 'all'） */
  layout?: ShellLayout;
  /** 初始页签（默认 ['课次']） */
  tabs?: string[];
  /** 初始激活页签（默认第一个） */
  activeTab?: string;
  /** 右面板初始页签 */
  rightTab?: RightTab;
  /** 课程树数据（默认内置真实课程） */
  courses?: CourseNode[];
  /** 初始选中的课次 */
  selectedClassId?: string;
  /** 地址栏文字 */
  address?: string;
  /** 顶栏用户显示名 */
  userName?: string;
  /** 是否创建“退出全屏”按钮（默认 true，仅在 setFullscreen(true) 时显示） */
  exitButton?: boolean;
  /** 初始底部状态栏状态 */
  status?: ShellStatusUpdate;
  className?: string;
}

export interface OpenTabOptions {
  activate?: boolean;
  closable?: boolean;
  wide?: boolean;
  icon?: import('./icons').IconName;
}

export interface PoolUsage {
  used: number;
  total: number;
}

export type PoolKey = 'llm' | 'stt' | 'vlm';

export interface ShellStatusPoolsPatch {
  /** 形如 "12/32" 的资源池占用文本 */
  llm?: string;
  stt?: string;
  vlm?: string;
  /** 兼容旧版单条进度：llm 进度条填充比例（0..1，亦可传 0..100） */
  ratio?: number;
}

export interface ShellStatusState {
  running: number;
  queued: number;
  pools: Record<PoolKey, PoolUsage>;
}

export interface ShellStatusUpdate {
  running?: number;
  queued?: number;
  pools?: ShellStatusPoolsPatch;
}

export interface ExitFullscreenOptions {
  duration?: number;
  targetEl?: HTMLElement;
  fadeOut?: boolean;
  keepHidden?: boolean;
  endRadius?: number;
  onComplete?: () => void;
}

export interface ShellView {
  el: HTMLElement;
  /** 顶栏 / 左栏 / 中间主区 / 右栏根节点 */
  topbar: HTMLElement;
  left: HTMLElement;
  center: HTMLElement;
  right: HTMLElement;
  /** 中间页面滚动容器（pagebody） */
  centerBody: HTMLElement;
  /** 中间页面页签容器 */
  centerTabs: HTMLElement;
  /** 右面板“课次”卡槽 */
  classPanelHost: HTMLElement;
  /** 右面板“笔记”卡槽 */
  notesPanelHost: HTMLElement;
  /** 浏览器外框根节点（未启用时为 null） */
  browserChrome: HTMLElement | null;
  /** 底部状态栏根节点 */
  statusbar: HTMLElement;
  /** 动态更新底部状态栏（运行中 / 排队 / 资源池） */
  setStatus(status: ShellStatusUpdate): void;
  /** 当前底部状态栏快照 */
  getStatus(): ShellStatusState;
  /** 当前激活页的滚动容器 */
  activePage(): HTMLElement | null;
  /** 取得（必要时创建）某页签的内容宿主 */
  pageHost(title: string): HTMLElement;
  /** 替换某页签的内容 */
  mountPage(title: string, el: HTMLElement | null): void;
  openTab(title: string, opts?: OpenTabOptions): SkTimeline;
  closeTab(title: string): SkTimeline;
  activateTab(title: string): SkTimeline;
  setActiveTab(title: string): void;
  settleTab(title: string): void;
  hasTab(title: string): boolean;
  setLayout(layout: ShellLayout): void;
  animateLayout(layout: ShellLayout, opts?: { duration?: number }): SkTimeline;
  settleLayout(layout?: ShellLayout): void;
  getLayout(): ShellLayout;
  setLeftCollapsed(collapsed: boolean): void;
  animateLeftCollapsed(collapsed: boolean): SkTimeline;
  setRightCollapsed(collapsed: boolean): void;
  animateRightCollapsed(collapsed: boolean): SkTimeline;
  setRightTab(tab: RightTab): void;
  activateRightTab(tab: RightTab): SkTimeline;
  selectClass(classId: string): SkTimeline;
  settleSelectClass(classId: string): void;
  setCourseOpen(courseId: string, open: boolean): void;
  /** 切换课程树焦点：「答辩」默认选中答辩主线；「live-class」展开数学分析并选中实时直播课次 */
  setCourseFocus(mode: CourseFocusMode): void;
  /** 打开/收起顶栏「视图」下拉菜单 */
  openViewMenu(open: boolean): void;
  /** 高亮（或清除）视图下拉菜单中的某一项，传 null 清除 */
  hoverViewMenuItem(anchor: string | null): void;
  scrollTo(
    target: number | HTMLElement,
    opts?: { duration?: number; offset?: number },
  ): SkTimeline;
  settleScroll(target: number | HTMLElement, offset?: number): void;
  pressAnchor(anchor: string): SkTimeline;
  /** pressAnchor 的别名，语义更贴近“按下按钮” */
  pressButton(anchor: string): SkTimeline;
  setFullscreen(on: boolean): void;
  isFullscreen(): boolean;
  animateExitFullscreen(fromEl?: HTMLElement | null, opts?: ExitFullscreenOptions): SkTimeline;
  settleExitFullscreen(): void;
  /** 中间内容区（页面主体）的屏幕矩形，供全屏内容收缩定位 */
  centerRect(): DOMRect;
  settle(): void;
  dispose(): void;
}

interface PageEntry {
  title: string;
  anchor: string;
  tab: HTMLElement;
  page: HTMLElement;
  host: HTMLElement;
  closeBtn: HTMLElement | null;
}

const LEFT_W = '320px';
const RIGHT_W = '388px';

function tl(): SkTimeline {
  return gsap.timeline({ paused: true });
}

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

const TAB_ANCHORS: Record<string, string> = {
  课次: 'page-tab-class',
  完整笔记: 'page-tab-notes',
  分段笔记: 'page-tab-chunks',
  任务队列: 'page-tab-queue',
  日志: 'page-tab-log',
  笔记: 'page-tab-reader',
};

function layoutState(layout: ShellLayout): {
  left: boolean;
  right: boolean;
  immersive: boolean;
} {
  switch (layout) {
    case 'left+center':
      return { left: true, right: false, immersive: false };
    case 'center+right':
      return { left: false, right: true, immersive: false };
    case 'center-only':
      return { left: false, right: false, immersive: false };
    case 'full':
      return { left: false, right: false, immersive: true };
    case 'all':
    default:
      return { left: true, right: true, immersive: false };
  }
}

export function createShell(options: ShellOptions = {}): ShellView {
  const opts = {
    browserChrome: options.browserChrome ?? false,
    layout: options.layout ?? 'all',
    tabs: options.tabs ?? ['课次'],
    activeTab: options.activeTab ?? options.tabs?.[0] ?? '课次',
    rightTab: options.rightTab ?? 'class',
    courses: options.courses ?? COURSES,
    selectedClassId: options.selectedClassId ?? DEFENSE_CLASS.id,
    address: options.address ?? '127.0.0.1:8765',
    userName: options.userName ?? '孔同学',
    exitButton: options.exitButton ?? true,
    status: options.status ?? {},
    className: options.className,
  };

  const root = document.createElement('div');
  root.className = `sk-shell${opts.className ? ` ${opts.className}` : ''}`;
  root.dataset.layout = opts.layout;
  root.dataset.left = layoutState(opts.layout).left ? 'open' : 'collapsed';
  root.dataset.right = layoutState(opts.layout).right ? 'open' : 'collapsed';
  root.dataset.browser = String(opts.browserChrome);

  const userNameInitial = opts.userName.slice(0, 1) || 'S';

  root.innerHTML = `
    <div class="sk-shell__window">
      <div class="sk-browser" data-browser>
        <div class="sk-browser__tabbar">
          <div class="sk-browser__tab is-active" data-anchor="browser-tab">
            <img class="sk-browser__favicon" src="${import.meta.env.BASE_URL}assets/brand/logo.svg" alt="" />
            <span class="sk-browser__tabtitle">SJTU-Skipper</span>
            <span class="sk-browser__tabclose">${icon('x')}</span>
          </div>
          <div class="sk-browser__newtab">${icon('plus')}</div>
          <div class="sk-browser__tabspacer"></div>
          <div class="sk-browser__winbtns">
            <button class="sk-browser__winbtn" type="button" data-anchor="browser-min" aria-label="最小化">${icon('minimize')}</button>
            <button class="sk-browser__winbtn" type="button" data-anchor="browser-max" aria-label="最大化">${icon('maximize')}</button>
            <button class="sk-browser__winbtn sk-browser__winbtn--close" type="button" data-anchor="browser-close" aria-label="关闭">${icon('window-close')}</button>
          </div>
        </div>
        <div class="sk-browser__toolbar">
          <div class="sk-browser__nav">
            <span class="sk-browser__navbtn is-disabled">${icon('back')}</span>
            <span class="sk-browser__navbtn is-disabled">${icon('forward')}</span>
            <span class="sk-browser__navbtn" data-anchor="browser-reload">${icon('reload')}</span>
          </div>
          <div class="sk-browser__address" data-anchor="address">
            ${icon('lock')}
            <span class="sk-browser__url">${escapeHtml(opts.address)}</span>
          </div>
          <div class="sk-browser__toolbarright">
            <span class="sk-browser__navbtn">${icon('star')}</span>
            <span class="sk-browser__navbtn">${icon('extensions')}</span>
            <span class="sk-browser__profile">${escapeHtml(userNameInitial)}</span>
          </div>
        </div>
      </div>

      <div class="sk-app">
        <header class="sk-topbar">
          <div class="sk-brand" data-anchor="brand">
            ${brandLogo()}
            <span class="sk-wordmark">SJTU-Skipper</span>
          </div>
          <nav class="sk-topnav">
            <button class="sk-topnav__item" type="button" data-anchor="menu-courses">课程</button>
            <div class="sk-viewmenu">
              <button class="sk-topnav__item" type="button" data-anchor="menu-view" aria-haspopup="menu" aria-expanded="false">视图</button>
              <div class="sk-dropdown" data-anchor="view-menu" role="menu" aria-label="视图">
                <button class="sk-dropdown__item" type="button" role="menuitem" data-anchor="view-menu-overview" data-view-menu-item="view-menu-overview">
                  <span class="sk-dropdown__icon">${icon('grid')}</span><span class="sk-dropdown__label">课程概览</span>
                </button>
                <button class="sk-dropdown__item" type="button" role="menuitem" data-anchor="view-menu-segments" data-view-menu-item="view-menu-segments">
                  <span class="sk-dropdown__icon">${icon('list-checks')}</span><span class="sk-dropdown__label">分段笔记</span>
                </button>
                <button class="sk-dropdown__item" type="button" role="menuitem" data-anchor="view-menu-fullnotes" data-view-menu-item="view-menu-fullnotes">
                  <span class="sk-dropdown__icon">${icon('file-text')}</span><span class="sk-dropdown__label">完整笔记</span>
                </button>
                <button class="sk-dropdown__item" type="button" role="menuitem" data-anchor="view-menu-manim" data-view-menu-item="view-menu-manim">
                  <span class="sk-dropdown__icon">${icon('play')}</span><span class="sk-dropdown__label">Manim 视频</span>
                </button>
                <button class="sk-dropdown__item" type="button" role="menuitem" data-anchor="view-menu-review" data-view-menu-item="view-menu-review">
                  <span class="sk-dropdown__icon">${icon('sparkles')}</span><span class="sk-dropdown__label">学期总复习</span>
                </button>
              </div>
            </div>
            <button class="sk-topnav__item" type="button" data-anchor="menu-settings">设置</button>
            <button class="sk-topnav__item" type="button" data-anchor="menu-debug">调试</button>
          </nav>
          <div class="sk-topbar__spacer"></div>
          <div class="sk-topbar__right">
            <button class="sk-topbar__item" type="button" data-anchor="top-theme">${icon('sun')}<span>浅色</span></button>
            <button class="sk-topbar__item" type="button" data-anchor="top-command">${icon('search')}<span>命令</span></button>
            <span class="sk-topbar__sep"></span>
            <button class="sk-topbar__user" type="button" data-anchor="top-user">
              <span class="sk-avatar">${escapeHtml(userNameInitial)}</span>
              <span class="sk-topbar__username">${escapeHtml(opts.userName)}</span>
              ${icon('chevron-down')}
            </button>
          </div>
        </header>

        <div class="sk-workspace">
          <aside class="sk-panel sk-panel--left">
            <div class="sk-panel__inner">
              <div class="sk-panel__head">
                <h2 class="sk-panel__title">课程</h2>
                <div class="sk-panel__actions">
                  <button class="sk-icon-btn sk-icon-btn--sm" type="button" data-anchor="refresh-courses" aria-label="刷新课程">${icon('refresh')}</button>
                  <button class="sk-icon-btn sk-icon-btn--sm" type="button" data-anchor="collapse-left" aria-label="收起课程栏">${icon('x')}</button>
                </div>
              </div>
              <div class="sk-panel__body sk-scroll" data-course-tree></div>
            </div>
          </aside>

          <main class="sk-main">
            <div class="sk-pagetabs">
              <div class="sk-pagetabs__list" data-tabs></div>
              <div class="sk-pagetabs__tools">
                <button class="sk-icon-btn sk-icon-btn--sm" type="button" data-anchor="new-tab" aria-label="新页签">${icon('plus')}</button>
                <button class="sk-icon-btn sk-icon-btn--sm" type="button" data-anchor="page-more" aria-label="更多">${icon('more')}</button>
              </div>
            </div>
            <div class="sk-pages" data-pages></div>
            <button class="sk-sidebar-restore sk-sidebar-restore--left" type="button" data-anchor="expand-left" aria-label="展开课程栏">${icon('chevron-right')}</button>
            <button class="sk-sidebar-restore sk-sidebar-restore--right" type="button" data-anchor="expand-right" aria-label="展开生成栏">${icon('chevron-left')}</button>
          </main>

          <aside class="sk-panel sk-panel--right">
            <div class="sk-panel__inner">
              <div class="sk-panel__head">
                <h2 class="sk-panel__title">生成</h2>
                <div class="sk-panel__actions">
                  <button class="sk-icon-btn sk-icon-btn--sm" type="button" data-anchor="collapse-right" aria-label="收起生成栏">${icon('x')}</button>
                </div>
              </div>
              <div class="sk-tabs sk-tabs--pill sk-righttabs">
                <button class="sk-tab${opts.rightTab === 'class' ? ' is-active' : ''}" type="button" data-anchor="right-tab-class" data-right-tab="class">课次</button>
                <button class="sk-tab${opts.rightTab === 'notes' ? ' is-active' : ''}" type="button" data-anchor="right-tab-notes" data-right-tab="notes">笔记</button>
              </div>
              <div class="sk-panel__body sk-scroll">
                <div class="sk-rightpane${opts.rightTab === 'class' ? ' is-active' : ''}" data-right-pane="class"></div>
                <div class="sk-rightpane${opts.rightTab === 'notes' ? ' is-active' : ''}" data-right-pane="notes"></div>
              </div>
            </div>
          </aside>
        </div>

        <footer class="sk-statusbar">
          <span class="sk-statusbar__spacer"></span>
          <span class="sk-statusbar__group sk-statusbar__counts">
            <span class="sk-statusbar__muted">运行中</span><b class="sk-num" data-status-running>1</b>
            <span class="sk-statusbar__sep"></span>
            <span class="sk-statusbar__muted">排队</span><b class="sk-num" data-status-queued>0</b>
          </span>
          <span class="sk-statusbar__sep"></span>
          <span class="sk-statusbar__group sk-statusbar__pools">
            <span class="sk-statusbar__muted">资源池</span>
            ${(['llm', 'stt', 'vlm'] as const)
              .map(
                (key) => `
              <span class="sk-pool" data-pool="${key}">
                <span class="sk-pool__name">${key}</span>
                <b class="sk-num" data-pool-text></b>
                <span class="sk-statusbar__meter" role="progressbar" aria-label="${key} 资源池" aria-valuemin="0" data-pool-meter>
                  <span class="sk-statusbar__meterfill" data-pool-fill></span>
                </span>
              </span>`,
              )
              .join('')}
          </span>
        </footer>
      </div>
    </div>
    ${
      opts.exitButton
        ? `<button class="sk-exitfs" type="button" data-anchor="exit-fullscreen" aria-label="退出全屏">
             <span class="sk-exitfs__icon">${icon('fullscreen-exit')}</span>
             <span>退出全屏</span>
           </button>`
        : ''
    }
  `;

  const $ = <T extends HTMLElement>(selector: string): T => {
    const el = root.querySelector<T>(selector);
    if (!el) throw new Error(`[shell] 缺少节点 ${selector}`);
    return el;
  };

  const windowEl = $<HTMLElement>('.sk-shell__window');
  const browserEl = root.querySelector<HTMLElement>('[data-browser]');
  const topbar = $<HTMLElement>('.sk-topbar');
  const statusbar = $<HTMLElement>('.sk-statusbar');
  const statusRunningEl = $<HTMLElement>('[data-status-running]');
  const statusQueuedEl = $<HTMLElement>('[data-status-queued]');
  const poolEls: Record<PoolKey, { text: HTMLElement; fill: HTMLElement; meter: HTMLElement }> = {
    llm: {
      text: $<HTMLElement>('[data-pool="llm"] [data-pool-text]'),
      fill: $<HTMLElement>('[data-pool="llm"] [data-pool-fill]'),
      meter: $<HTMLElement>('[data-pool="llm"] [data-pool-meter]'),
    },
    stt: {
      text: $<HTMLElement>('[data-pool="stt"] [data-pool-text]'),
      fill: $<HTMLElement>('[data-pool="stt"] [data-pool-fill]'),
      meter: $<HTMLElement>('[data-pool="stt"] [data-pool-meter]'),
    },
    vlm: {
      text: $<HTMLElement>('[data-pool="vlm"] [data-pool-text]'),
      fill: $<HTMLElement>('[data-pool="vlm"] [data-pool-fill]'),
      meter: $<HTMLElement>('[data-pool="vlm"] [data-pool-meter]'),
    },
  };

  const statusState: ShellStatusState = {
    running: 1,
    queued: 0,
    pools: {
      llm: { used: 12, total: 32 },
      stt: { used: 1, total: 2 },
      vlm: { used: 1, total: 2 },
    },
  };
  const poolTextOverride: Record<PoolKey, string | null> = {
    llm: null,
    stt: null,
    vlm: null,
  };
  let llmRatioOverride: number | null = null;

  function clampCount(value: number): number {
    return Number.isFinite(value) ? Math.max(0, Math.round(value)) : 0;
  }

  function parsePoolText(text: string): PoolUsage | null {
    const match = text.trim().match(/^(\d+)\s*\/\s*(\d+)$/);
    if (!match) return null;
    return { used: Number(match[1]), total: Number(match[2]) };
  }

  function applyStatus(): void {
    statusRunningEl.textContent = String(statusState.running);
    statusQueuedEl.textContent = String(statusState.queued);
    for (const key of ['llm', 'stt', 'vlm'] as const) {
      const pool = statusState.pools[key];
      const total = Math.max(0, pool.total);
      const used = Math.max(0, pool.used);
      const parsedRatio = total > 0 ? Math.min(1, used / total) : 0;
      const ratio = key === 'llm' && llmRatioOverride !== null ? llmRatioOverride : parsedRatio;
      const refs = poolEls[key];
      refs.text.textContent = poolTextOverride[key] ?? `${used}/${total}`;
      refs.fill.style.width = `${(ratio * 100).toFixed(1)}%`;
      refs.meter.setAttribute('aria-valuemax', String(total || 100));
      refs.meter.setAttribute('aria-valuenow', String(Math.min(used, total)));
    }
  }

  function setStatus(update: ShellStatusUpdate): void {
    if (!update || typeof update !== 'object') return;
    if (update.running !== undefined) statusState.running = clampCount(update.running);
    if (update.queued !== undefined) statusState.queued = clampCount(update.queued);
    if (update.pools && typeof update.pools === 'object') {
      for (const key of ['llm', 'stt', 'vlm'] as const) {
        const next = update.pools[key] as unknown;
        if (typeof next === 'string' && next.trim().length > 0) {
          const parsed = parsePoolText(next);
          poolTextOverride[key] = next.trim();
          if (parsed) {
            statusState.pools[key] = {
              used: clampCount(parsed.used),
              total: clampCount(parsed.total),
            };
          }
        } else if (next && typeof next === 'object') {
          const usage = next as Partial<PoolUsage>;
          if (usage.used !== undefined || usage.total !== undefined) {
            const prev = statusState.pools[key];
            statusState.pools[key] = {
              used: clampCount(usage.used ?? prev.used),
              total: clampCount(usage.total ?? prev.total),
            };
            poolTextOverride[key] = null;
          }
        }
      }
      if (typeof update.pools.ratio === 'number' && Number.isFinite(update.pools.ratio)) {
        const raw = update.pools.ratio;
        llmRatioOverride = Math.min(1, Math.max(0, raw > 1 ? raw / 100 : raw));
      }
    }
    applyStatus();
  }

  function getStatus(): ShellStatusState {
    return {
      running: statusState.running,
      queued: statusState.queued,
      pools: {
        llm: { ...statusState.pools.llm },
        stt: { ...statusState.pools.stt },
        vlm: { ...statusState.pools.vlm },
      },
    };
  }

  applyStatus();
  setStatus(opts.status ?? {});

  const workspace = $<HTMLElement>('.sk-workspace');
  const left = $<HTMLElement>('.sk-panel--left');
  const right = $<HTMLElement>('.sk-panel--right');
  const leftInner = $<HTMLElement>('.sk-panel--left .sk-panel__inner');
  const rightInner = $<HTMLElement>('.sk-panel--right .sk-panel__inner');
  const courseTree = $<HTMLElement>('[data-course-tree]');
  const main = $<HTMLElement>('.sk-main');
  const tabsList = $<HTMLElement>('[data-tabs]');
  const pagesRoot = $<HTMLElement>('[data-pages]');
  const centerBody = pagesRoot;
  const classHost = $<HTMLElement>('[data-right-pane="class"]');
  const notesHost = $<HTMLElement>('[data-right-pane="notes"]');
  const rightTabs = Array.from(root.querySelectorAll<HTMLElement>('[data-right-tab]'));
  const rightPanes = Array.from(root.querySelectorAll<HTMLElement>('[data-right-pane]'));
  const exitBtn = root.querySelector<HTMLElement>('.sk-exitfs');
  const viewTrigger = $<HTMLElement>('[data-anchor="menu-view"]');
  const viewMenu = $<HTMLElement>('[data-anchor="view-menu"]');
  const viewMenuItems = Array.from(root.querySelectorAll<HTMLElement>('[data-view-menu-item]'));

  left.style.width = layoutState(opts.layout).left ? LEFT_W : '0px';
  right.style.width = layoutState(opts.layout).right ? RIGHT_W : '0px';
  leftInner.style.opacity = layoutState(opts.layout).left ? '1' : '0';
  rightInner.style.opacity = layoutState(opts.layout).right ? '1' : '0';
  root.classList.toggle('is-immersive', layoutState(opts.layout).immersive);
  gsap.set(viewMenu, { autoAlpha: 0, y: -8, scale: 0.98 });
  let viewMenuOpen = false;

  let currentLayout: ShellLayout = opts.layout;
  let selectedClassId = opts.selectedClassId;
  let activeTabTitle = '';
  let rightTab: RightTab = opts.rightTab;
  const pages = new Map<string, PageEntry>();
  let immersiveLike = currentLayout === 'full';

  let pendingRestore: {
    el: HTMLElement;
    parent: Node | null;
    next: Node | null;
    prevStyle: string | null;
    prevClass: string | null;
  } | null = null;

  const reducedMotion =
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  /* ---------------------------------------------------------------- 课程树 */
  function classRowHtml(course: CourseNode, cls: CourseNode['classes'][number]): string {
    const selected = cls.id === selectedClassId;
    const status =
      cls.status === 'running' || cls.status === 'live'
        ? `<span class="sk-class__status sk-class__status--${cls.status}"><i></i>${CLASS_STATUS_LABEL[cls.status]}</span>`
        : '';
    return `
      <button class="sk-class${selected ? ' is-selected' : ''}" type="button"
        data-class-id="${escapeHtml(cls.id)}" data-anchor="class-${escapeHtml(cls.id)}"
        aria-pressed="${selected}">
        <span class="sk-class__main">
          <span class="sk-class__label">${escapeHtml(cls.label)}</span>
          <span class="sk-class__meta">
            <span class="sk-class__sub">${escapeHtml(cls.subtitle)}</span>
            ${status}
          </span>
        </span>
      </button>`;
  }

  function renderCourseTree(): void {
    courseTree.innerHTML = opts.courses
      .map((course) => {
        const open = course.defaultOpen || course.classes.some((c) => c.id === selectedClassId);
        return `
          <div class="sk-course${open ? ' is-open' : ''}" data-course-id="${escapeHtml(course.id)}">
            <button class="sk-course__row" type="button" data-anchor="course-${escapeHtml(course.id)}" aria-expanded="${open}">
              <span class="sk-course__text">
                <strong>${escapeHtml(course.name)}</strong>
                <small>${escapeHtml(course.subtitle)}</small>
              </span>
              <span class="sk-course__chevron">${icon('chevron-down')}</span>
            </button>
            <div class="sk-course__classes">
              ${course.classes.map((cls) => classRowHtml(course, cls)).join('')}
            </div>
          </div>`;
      })
      .join('');
  }

  renderCourseTree();

  /* ----------------------------------------------------------------- 页签 */
  function anchorForTitle(title: string): string {
    return TAB_ANCHORS[title] ?? `page-tab-${title.replace(/[^\w\u4e00-\u9fa5]+/g, '-')}`;
  }

  function ensurePage(title: string, options: OpenTabOptions = {}): PageEntry {
    const existing = pages.get(title);
    if (existing) {
      if (options.wide) existing.page.classList.add('is-wide');
      return existing;
    }
    const anchor = anchorForTitle(title);
    const tab = document.createElement('button');
    tab.className = 'sk-tab';
    tab.type = 'button';
    tab.dataset.anchor = anchor;
    tab.dataset.page = title;
    tab.innerHTML = `
      ${options.icon ? `<span class="sk-tab__icon">${icon(options.icon)}</span>` : ''}
      <span class="sk-tab__label">${escapeHtml(title)}</span>
      <span class="sk-tab__close" aria-hidden="true">${icon('x')}</span>`;

    const page = document.createElement('section');
    page.className = 'sk-page';
    page.dataset.page = title;
    if (options.wide) page.classList.add('is-wide');
    const host = document.createElement('div');
    host.className = 'sk-page__inner';
    page.appendChild(host);

    const entry: PageEntry = {
      title,
      anchor,
      tab,
      page,
      host,
      closeBtn: tab.querySelector<HTMLElement>('.sk-tab__close'),
    };
    pages.set(title, entry);
    tabsList.appendChild(tab);
    pagesRoot.appendChild(page);

    if (options.closable === false) entry.closeBtn?.remove();
    return entry;
  }

  function applyActiveTab(title: string): void {
    const entry = pages.get(title);
    if (!entry) return;
    for (const [key, page] of pages) {
      const isTarget = key === title;
      page.tab.classList.toggle('is-active', isTarget);
      page.tab.setAttribute('aria-selected', String(isTarget));
      if (isTarget) {
        page.page.classList.add('is-active');
        page.page.classList.remove('is-leaving');
        page.page.style.display = '';
        page.page.style.opacity = '';
      } else {
        page.page.classList.remove('is-active', 'is-leaving');
        page.page.style.display = 'none';
        page.page.style.opacity = '';
        page.page.style.pointerEvents = '';
      }
    }
    activeTabTitle = title;
  }

  function addActivate(
    timeline: SkTimeline,
    title: string,
    at = 0,
    duration = 0.42,
  ): void {
    const entry = pages.get(title);
    if (!entry) return;
    const previous = activeTabTitle && activeTabTitle !== title ? pages.get(activeTabTitle) : null;

    entry.tab.classList.add('is-active');
    entry.page.classList.add('is-active');
    entry.page.style.display = '';
    if (previous) {
      previous.tab.classList.remove('is-active');
      previous.page.classList.add('is-leaving');
      previous.page.style.pointerEvents = 'none';
      timeline.to(
        previous.page,
        { opacity: 0, duration: Math.max(0.12, duration * 0.4), ease: 'power1.out' },
        at,
      );
      timeline.call(
        () => {
          previous.page.classList.remove('is-leaving');
          previous.page.style.display = 'none';
          previous.page.style.opacity = '';
          previous.page.style.pointerEvents = '';
        },
        undefined,
        at + Math.max(0.12, duration * 0.4),
      );
    }
    timeline.fromTo(
      entry.page,
      { opacity: 0, y: 16 },
      { opacity: 1, y: 0, duration, ease: 'power3.out', immediateRender: false },
      at,
    );
    activeTabTitle = title;
    requestAnimationFrame(() => {
      entry.page.scrollTop = 0;
    });
  }

  /* ------------------------------------------------------------ 布局 / 侧栏 */
  function applyLayout(layout: ShellLayout): void {
    const state = layoutState(layout);
    currentLayout = layout;
    immersiveLike = state.immersive;
    root.dataset.layout = layout;
    root.dataset.left = state.left ? 'open' : 'collapsed';
    root.dataset.right = state.right ? 'open' : 'collapsed';
    root.classList.toggle('is-immersive', state.immersive);
    // 立即应用完成态：先终止运行中的侧栏补间，避免残留 translate/opacity
    gsap.killTweensOf([left, right, leftInner, rightInner]);
    gsap.set(left, { width: state.left ? LEFT_W : '0px' });
    gsap.set(right, { width: state.right ? RIGHT_W : '0px' });
    gsap.set(leftInner, { opacity: state.left ? 1 : 0, x: 0 });
    gsap.set(rightInner, { opacity: state.right ? 1 : 0, x: 0 });
  }

  function animateWidth(
    timeline: SkTimeline,
    target: HTMLElement,
    inner: HTMLElement,
    open: boolean,
    duration: number,
    at: number,
  ): void {
    const isLeft = target === left;
    const targetWidth = open ? (isLeft ? LEFT_W : RIGHT_W) : '0px';
    const shift = isLeft ? -28 : 28;
    const currentWidth = Number(gsap.getProperty(target, 'width'));
    const currentlyOpen = Number.isFinite(currentWidth) && currentWidth > 1;

    // 宽度：平滑收放（父容器 overflow:hidden 裁切内容）；
    // 从折叠态展开时显式使用 fromTo('0px' -> targetWidth)，避免缓存或延迟帧导致闪现
    if (open && !currentlyOpen) {
      gsap.set(target, { width: '0px' });
      timeline.fromTo(
        target,
        { width: '0px' },
        { width: targetWidth, duration, ease: 'power3.out', immediateRender: false },
        at,
      );
    } else {
      timeline.to(
        target,
        { width: targetWidth, duration, ease: 'power2.inOut' },
        at,
      );
    }
    // 内容：opacity + 轻微 translateX 滑入/滑出
    if (open) {
      if (currentlyOpen) {
        timeline.to(
          inner,
          { opacity: 1, x: 0, duration: duration * 0.4, ease: 'power2.out' },
          at,
        );
      } else {
        // 先确保起点隐藏偏移，避免第一帧闪现后再淡入
        gsap.set(inner, { opacity: 0, x: shift });
        timeline.fromTo(
          inner,
          { opacity: 0, x: shift },
          { opacity: 1, x: 0, duration: duration * 0.88, ease: 'power3.out', immediateRender: false },
          at + duration * 0.1,
        );
      }
    } else if (currentlyOpen) {
      timeline.to(
        inner,
        { opacity: 0, x: shift, duration: duration * 0.62, ease: 'power2.in' },
        at,
      );
    }
  }

  /* ------------------------------------------------------------ 右面板页签 */
  function applyRightTab(tab: RightTab): void {
    rightTab = tab;
    for (const btn of rightTabs) {
      btn.classList.toggle('is-active', btn.dataset.rightTab === tab);
    }
    for (const pane of rightPanes) {
      const isTarget = pane.dataset.rightPane === tab;
      pane.classList.toggle('is-active', isTarget);
    }
  }

  applyRightTab(opts.rightTab);

  /* --------------------------------------------------------------- 页签 API */
  function openTab(title: string, options: OpenTabOptions = {}): SkTimeline {
    const existed = pages.has(title);
    const entry = ensurePage(title, options);
    const t = tl();
    if (!existed) {
      t.fromTo(
        entry.tab,
        { opacity: 0, x: -16 },
        { opacity: 1, x: 0, duration: 0.4, ease: 'power3.out', immediateRender: false },
        0,
      );
    }
    if (options.activate !== false) {
      if (activeTabTitle === title) {
        t.to(entry.tab, { opacity: 1, duration: 0.2 }, 0);
      } else {
        addActivate(t, title, 0, 0.42);
      }
    }
    return t;
  }

  function setActiveTab(title: string): void {
    applyActiveTab(title);
  }

  function activateTab(title: string): SkTimeline {
    const t = tl();
    if (!pages.has(title)) {
      ensurePage(title, { activate: false });
    }
    if (activeTabTitle === title) {
      t.to({}, { duration: 0.01 });
      return t;
    }
    addActivate(t, title, 0, 0.42);
    return t;
  }

  function closeTab(title: string): SkTimeline {
    const entry = pages.get(title);
    const t = tl();
    if (!entry) {
      t.to({}, { duration: 0.01 });
      return t;
    }
    if (pages.size === 1) {
      t.to({}, { duration: 0.01 });
      return t;
    }
    const keys = [...pages.keys()];
    const index = keys.indexOf(title);
    const isActive = activeTabTitle === title;
    if (isActive) {
      const nextTitle = keys[index + 1] ?? keys[index - 1] ?? '';
      if (nextTitle) {
        // 内部子时间线：先挂到父时间线，再解除 paused，避免在父时间线播放前自行启动
        const act = gsap.timeline({ paused: true });
        addActivate(act, nextTitle, 0, 0.3);
        t.add(act, 0);
        act.paused(false);
      }
    }
    entry.tab.classList.add('is-closing');
    t.to(entry.tab, { opacity: 0, width: 0, marginRight: 0, duration: 0.32, ease: 'power2.inOut' }, 0.05);
    t.to(entry.page, { opacity: 0, duration: 0.2, ease: 'power1.out' }, 0);
    t.call(() => {
      entry.tab.remove();
      entry.page.remove();
      pages.delete(title);
    });
    return t;
  }

  function pageHost(title: string): HTMLElement {
    return ensurePage(title, { activate: false }).host;
  }

  function mountPage(title: string, el: HTMLElement | null): void {
    const host = pageHost(title);
    host.replaceChildren();
    if (el) host.appendChild(el);
  }

  function activePage(): HTMLElement | null {
    if (!activeTabTitle) return null;
    return pages.get(activeTabTitle)?.page ?? null;
  }

  /* --------------------------------------------------------------- 课程选择 */
  function settleSelectClass(classId: string): void {
    selectedClassId = classId;
    const course = opts.courses.find((c) => c.classes.some((cls) => cls.id === classId));
    if (!course) return;
    const courseEl = courseTree.querySelector<HTMLElement>(`[data-course-id="${CSS.escape(course.id)}"]`);
    if (courseEl && !courseEl.classList.contains('is-open')) {
      courseEl.classList.add('is-open');
      courseEl.querySelector('.sk-course__row')?.setAttribute('aria-expanded', 'true');
    }
    for (const row of courseTree.querySelectorAll<HTMLElement>('.sk-class')) {
      const isTarget = row.dataset.classId === classId;
      row.classList.toggle('is-selected', isTarget);
      row.setAttribute('aria-pressed', String(isTarget));
    }
    // 展开的课程保持可见
    const selected = courseTree.querySelector<HTMLElement>(`.sk-class.is-selected`);
    selected?.scrollIntoView({ block: 'nearest' });
  }

  function selectClass(classId: string): SkTimeline {
    settleSelectClass(classId);
    const t = tl();
    const row = courseTree.querySelector<HTMLElement>(`.sk-class.is-selected`);
    if (row) {
      t.fromTo(row, { scale: 0.985 }, { scale: 1, duration: 0.36, ease: 'back.out(1.7)', immediateRender: false }, 0);
    }
    return t;
  }

  function setCourseOpen(courseId: string, open: boolean): void {
    const courseEl = courseTree.querySelector<HTMLElement>(`[data-course-id="${CSS.escape(courseId)}"]`);
    courseEl?.classList.toggle('is-open', open);
    courseEl?.querySelector('.sk-course__row')?.setAttribute('aria-expanded', String(open));
  }

  function setCourseFocus(mode: CourseFocusMode): void {
    if (mode === 'live-class') {
      setCourseOpen(DEFENSE_COURSE_ID, false);
      setCourseOpen(DEMO_COURSE_ID, true);
      settleSelectClass(DEMO_CLASS.id);
      return;
    }
    setCourseOpen(DEMO_COURSE_ID, false);
    setCourseOpen(DEFENSE_COURSE_ID, true);
    settleSelectClass(DEFENSE_CLASS.id);
  }

  /* ------------------------------------------------------------- 视图下拉菜单 */
  function openViewMenu(open: boolean): void {
    viewMenuOpen = open;
    viewTrigger.classList.toggle('is-open', open);
    viewTrigger.setAttribute('aria-expanded', String(open));
    viewMenu.classList.toggle('is-open', open);
    if (open) {
      gsap.to(viewMenu, {
        autoAlpha: 1,
        y: 0,
        scale: 1,
        duration: reducedMotion ? 0.01 : 0.24,
        ease: 'power3.out',
        overwrite: true,
      });
    } else {
      for (const item of viewMenuItems) item.classList.remove('is-hover');
      gsap.to(viewMenu, {
        autoAlpha: 0,
        y: -8,
        scale: 0.98,
        duration: reducedMotion ? 0.01 : 0.18,
        ease: 'power2.in',
        overwrite: true,
      });
    }
  }

  function hoverViewMenuItem(anchor: string | null): void {
    for (const item of viewMenuItems) item.classList.remove('is-hover');
    if (!anchor) return;
    const normalized = anchor.startsWith('view-menu-') ? anchor : `view-menu-${anchor}`;
    const match =
      viewMenuItems.find((item) => item.dataset.viewMenuItem === normalized) ??
      viewMenuItems.find((item) => item.dataset.anchor === anchor || item.dataset.viewMenuItem === anchor);
    match?.classList.add('is-hover');
  }

  /* ----------------------------------------------------------------- 滚动 */
  function resolveScroll(target: number | HTMLElement, offset = 0): number {
    const page = activePage();
    if (!page) return 0;
    if (typeof target === 'number') return target + offset;
    const pageRect = page.getBoundingClientRect();
    const targetRect = target.getBoundingClientRect();
    const scale = page.clientWidth > 0 && pageRect.width > 0 ? pageRect.width / page.clientWidth : 1;
    return page.scrollTop + (targetRect.top - pageRect.top) / scale + offset;
  }

  function scrollTo(
    target: number | HTMLElement,
    scrollOptions: { duration?: number; offset?: number } = {},
  ): SkTimeline {
    const t = tl();
    const page = activePage();
    if (!page) {
      t.to({}, { duration: 0.01 });
      return t;
    }
    const y = resolveScroll(target, scrollOptions.offset ?? 0);
    if (reducedMotion) {
      t.call(() => {
        page.scrollTop = y;
      });
      return t;
    }
    t.to(page, {
      scrollTop: y,
      duration: scrollOptions.duration ?? 0.9,
      ease: 'power2.inOut',
    });
    return t;
  }

  function settleScroll(target: number | HTMLElement, offset = 0): void {
    const page = activePage();
    if (!page) return;
    page.scrollTop = resolveScroll(target, offset);
  }

  /* --------------------------------------------------------------- 按钮反馈 */
  function pressAnchor(anchor: string): SkTimeline {
    const el =
      root.querySelector<HTMLElement>(`[data-anchor="${CSS.escape(anchor)}"]`) ??
      document.querySelector<HTMLElement>(`[data-anchor="${CSS.escape(anchor)}"]`);
    const t = tl();
    if (!el) {
      t.to({}, { duration: 0.12 });
      return t;
    }
    t.call(() => el.classList.add('is-pressed'));
    t.to(el, { scale: 0.955, duration: 0.08, ease: 'power2.out' }, 0);
    t.call(() => el.classList.remove('is-pressed'), undefined, 0.18);
    t.to(el, { scale: 1, duration: 0.24, ease: 'back.out(2)' }, 0.12);
    return t;
  }

  /* --------------------------------------------------------------- 全屏 API */
  function setFullscreen(on: boolean): void {
    root.classList.toggle('is-fullscreen', on);
    if (!on) {
      windowEl.style.opacity = '';
      if (exitBtn) exitBtn.style.opacity = '';
    }
  }

  function centerRect(): DOMRect {
    return centerBody.getBoundingClientRect();
  }

  function animateExitFullscreen(
    fromEl?: HTMLElement | null,
    exitOptions: ExitFullscreenOptions = {},
  ): SkTimeline {
    const duration = reducedMotion ? 0.01 : (exitOptions.duration ?? 1.25);
    const targetEl = exitOptions.targetEl ?? centerBody;
    const target = targetEl.getBoundingClientRect();
    const t = tl();

    // 从全屏退出：应用立即变可见但先透明，随后淡入
    root.classList.remove('is-fullscreen');
    windowEl.style.opacity = '0';
    if (exitBtn) exitBtn.style.opacity = '0';

    t.to(windowEl, { opacity: 1, duration: Math.max(0.45, duration * 0.62), ease: 'power2.out' }, 0.08);

    if (fromEl) {
      const start = fromEl.getBoundingClientRect();
      const parent = fromEl.parentNode;
      const next = fromEl.nextSibling;
      const prevStyle = fromEl.getAttribute('style');
      const prevClass = fromEl.getAttribute('class');
      pendingRestore = { el: fromEl, parent, next, prevStyle, prevClass };

      // 移到 body 以获得不受 stage transform 影响的 fixed 坐标
      document.body.appendChild(fromEl);
      Object.assign(fromEl.style, {
        position: 'fixed',
        left: `${start.left}px`,
        top: `${start.top}px`,
        width: `${start.width}px`,
        height: `${start.height}px`,
        margin: '0',
        transform: 'none',
        transformOrigin: 'top left',
        zIndex: '1900',
        borderRadius: '0px',
        overflow: 'hidden',
        willChange: 'left, top, width, height, border-radius',
      });
      fromEl.classList.add('sk-exitfs-flying');

      t.to(
        fromEl,
        {
          left: target.left,
          top: target.top,
          width: target.width,
          height: target.height,
          borderRadius: exitOptions.endRadius ?? 24,
          duration,
          ease: 'power3.inOut',
        },
        0,
      );
      if (exitOptions.fadeOut !== false) {
        const fade = Math.min(0.32, duration * 0.24);
        t.to(
          fromEl,
          { opacity: 0, duration: fade, ease: 'power1.out' },
          Math.max(0, duration - fade),
        );
      }
      t.call(
        () => {
          finishExitRestore(exitOptions.keepHidden !== false);
          windowEl.style.opacity = '';
          if (exitBtn) exitBtn.style.opacity = '';
          exitOptions.onComplete?.();
        },
        undefined,
        duration + 0.02,
      );
    } else {
      const page = activePage();
      if (page) {
        t.fromTo(
          page,
          { opacity: 0, scale: 1.035 },
          { opacity: 1, scale: 1, duration: Math.max(0.5, duration * 0.8), ease: 'power3.out' },
          0.1,
        );
      }
      t.call(
        () => {
          windowEl.style.opacity = '';
          if (exitBtn) exitBtn.style.opacity = '';
          exitOptions.onComplete?.();
        },
        undefined,
        duration,
      );
    }

    return t;
  }

  function finishExitRestore(keepHidden: boolean): void {
    if (!pendingRestore) return;
    const { el, parent, next, prevStyle, prevClass } = pendingRestore;
    el.classList.remove('sk-exitfs-flying');
    if (keepHidden) {
      el.style.cssText = 'display: none;';
    } else if (prevStyle === null) {
      el.removeAttribute('style');
    } else {
      el.setAttribute('style', prevStyle);
    }
    if (prevClass === null) el.removeAttribute('class');
    else el.setAttribute('class', prevClass);
    if (parent) parent.insertBefore(el, next);
    pendingRestore = null;
  }

  function settleExitFullscreen(): void {
    root.classList.remove('is-fullscreen');
    windowEl.style.opacity = '';
    if (exitBtn) exitBtn.style.opacity = '';
    finishExitRestore(true);
    const page = activePage();
    if (page) {
      page.style.opacity = '';
      gsap.set(page, { scale: 1 });
    }
  }

  function settle(): void {
    applyLayout(currentLayout);
    applyRightTab(rightTab);
    for (const [title, entry] of pages) {
      entry.tab.classList.remove('is-closing');
      entry.tab.style.opacity = '';
      entry.tab.style.width = '';
      entry.tab.style.marginRight = '';
      entry.page.style.opacity = '';
      if (title !== activeTabTitle) entry.page.style.display = 'none';
    }
    if (activeTabTitle) applyActiveTab(activeTabTitle);
    const page = activePage();
    if (page) gsap.set(page, { opacity: 1, scale: 1 });
    if (viewMenuOpen) openViewMenu(false);
    gsap.set(viewMenu, { autoAlpha: 0, y: -8, scale: 0.98 });
    viewMenuOpen = false;
    viewTrigger.classList.remove('is-open');
    viewTrigger.setAttribute('aria-expanded', 'false');
    for (const item of viewMenuItems) item.classList.remove('is-hover');
    if (exitBtn) exitBtn.style.opacity = '';
    windowEl.style.opacity = '';
  }

  function dispose(): void {
    gsap.killTweensOf(root.querySelectorAll('*'));
    root.remove();
  }

  /* ------------------------------------------------------------- 初始化页签 */
  const initialTabs = opts.tabs.length ? opts.tabs : ['课次'];
  for (const title of initialTabs) ensurePage(title, { activate: false });
  const initialActive = pages.has(opts.activeTab) ? opts.activeTab : initialTabs[0];
  applyActiveTab(initialActive);

  // 初始布局（若 full 则进入沉浸）
  if (opts.layout === 'full') {
    root.classList.add('is-immersive');
  }

  const view: ShellView = {
    el: root,
    topbar,
    left,
    center: main,
    right,
    centerBody,
    centerTabs: tabsList,
    classPanelHost: classHost,
    notesPanelHost: notesHost,
    browserChrome: browserEl,
    statusbar,
    setStatus,
    getStatus,
    activePage,
    pageHost,
    mountPage,
    openTab,
    closeTab,
    activateTab,
    setActiveTab,
    settleTab(title) {
      if (!pages.has(title)) ensurePage(title, { activate: false });
      applyActiveTab(title);
    },
    hasTab: (title) => pages.has(title),
    setLayout: applyLayout,
    animateLayout(layout, animateOptions = {}) {
      const duration = reducedMotion ? 0.01 : (animateOptions.duration ?? 0.36);
      const target = layoutState(layout);
      const t = tl();
      const wasImmersive = immersiveLike;
      const chromeParts = [browserEl, topbar, statusbar].filter(Boolean) as HTMLElement[];

      if (target.immersive) {
        t.to(chromeParts, { opacity: 0, duration: duration * 0.55, ease: 'power2.inOut' }, 0);
        animateWidth(t, left, leftInner, false, duration, 0);
        animateWidth(t, right, rightInner, false, duration, 0);
        t.call(() => applyLayout(layout), undefined, duration);
      } else {
        if (wasImmersive) {
          root.classList.remove('is-immersive');
          gsap.set(chromeParts, { opacity: 0 });
          t.to(chromeParts, { opacity: 1, duration: duration * 0.7, ease: 'power2.out' }, 0.05);
        } else {
          t.to(chromeParts, { opacity: 1, duration: 0.2 }, 0);
        }
        // 先更新 data 属性，保证贴边展开按钮/布局标识正确，侧栏本身由 GSAP 平滑补间
        currentLayout = layout;
        immersiveLike = false;
        root.dataset.left = target.left ? 'open' : 'collapsed';
        root.dataset.right = target.right ? 'open' : 'collapsed';
        root.dataset.layout = layout;
        animateWidth(t, left, leftInner, target.left, duration, 0);
        animateWidth(t, right, rightInner, target.right, duration, 0);
        t.call(
          () => {
            applyLayout(layout);
          },
          undefined,
          duration,
        );
      }
      return t;
    },
    settleLayout(layout = currentLayout) {
      applyLayout(layout);
    },
    getLayout: () => currentLayout,
    setLeftCollapsed(collapsed) {
      root.dataset.left = collapsed ? 'collapsed' : 'open';
      gsap.killTweensOf([left, leftInner]);
      gsap.set(left, { width: collapsed ? '0px' : LEFT_W });
      gsap.set(leftInner, { opacity: collapsed ? 0 : 1, x: 0 });
    },
    animateLeftCollapsed(collapsed) {
      const t = tl();
      root.dataset.left = collapsed ? 'collapsed' : 'open';
      animateWidth(t, left, leftInner, !collapsed, reducedMotion ? 0.01 : 0.36, 0);
      return t;
    },
    setRightCollapsed(collapsed) {
      root.dataset.right = collapsed ? 'collapsed' : 'open';
      gsap.killTweensOf([right, rightInner]);
      gsap.set(right, { width: collapsed ? '0px' : RIGHT_W });
      gsap.set(rightInner, { opacity: collapsed ? 0 : 1, x: 0 });
    },
    animateRightCollapsed(collapsed) {
      const t = tl();
      root.dataset.right = collapsed ? 'collapsed' : 'open';
      animateWidth(t, right, rightInner, !collapsed, reducedMotion ? 0.01 : 0.36, 0);
      return t;
    },
    setRightTab(tab) {
      applyRightTab(tab);
    },
    activateRightTab(tab) {
      const t = tl();
      const currentPane = rightPanes.find((p) => p.classList.contains('is-active'));
      const nextPane = rightPanes.find((p) => p.dataset.rightPane === tab);
      applyRightTab(tab);
      if (nextPane && currentPane !== nextPane) {
        t.fromTo(nextPane, { opacity: 0, y: 12 }, { opacity: 1, y: 0, duration: 0.36, ease: 'power3.out', immediateRender: false });
      }
      return t;
    },
    selectClass,
    settleSelectClass,
    setCourseOpen,
    setCourseFocus,
    openViewMenu,
    hoverViewMenuItem,
    scrollTo,
    settleScroll,
    pressAnchor,
    pressButton: pressAnchor,
    setFullscreen,
    isFullscreen: () => root.classList.contains('is-fullscreen'),
    animateExitFullscreen,
    settleExitFullscreen,
    centerRect,
    settle,
    dispose,
  };

  return view;
}
