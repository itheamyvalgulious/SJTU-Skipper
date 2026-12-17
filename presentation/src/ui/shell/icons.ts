/* 内联图标（Lucide 风格线性图标，currentColor）。避免引入额外依赖，离线可用。 */

export type IconName =
  | 'chevron-down'
  | 'chevron-right'
  | 'chevron-left'
  | 'chevron-up'
  | 'arrow-left'
  | 'arrow-right'
  | 'x'
  | 'plus'
  | 'refresh'
  | 'search'
  | 'sun'
  | 'user'
  | 'logout'
  | 'command'
  | 'minimize'
  | 'maximize'
  | 'window-close'
  | 'back'
  | 'forward'
  | 'reload'
  | 'lock'
  | 'star'
  | 'extensions'
  | 'download'
  | 'folder'
  | 'play'
  | 'pause'
  | 'trash'
  | 'file-text'
  | 'list-checks'
  | 'sparkles'
  | 'settings'
  | 'book-open'
  | 'sidebar'
  | 'more'
  | 'fullscreen-exit'
  | 'fullscreen'
  | 'check'
  | 'clock'
  | 'terminal'
  | 'activity'
  | 'mic'
  | 'brain'
  | 'database'
  | 'cpu'
  | 'eye'
  | 'alert'
  | 'grid'
  | 'panel-left'
  | 'circle'
  | 'dot';

const PATHS: Record<IconName, string> = {
  'chevron-down': '<path d="m6 9 6 6 6-6"/>',
  'chevron-right': '<path d="m9 6 6 6-6 6"/>',
  'chevron-left': '<path d="m15 6-6 6 6 6"/>',
  'chevron-up': '<path d="m6 15 6-6 6 6"/>',
  'arrow-left': '<path d="M19 12H5"/><path d="m12 19-7-7 7-7"/>',
  'arrow-right': '<path d="M5 12h14"/><path d="m12 5 7 7-7 7"/>',
  x: '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
  plus: '<path d="M12 5v14"/><path d="M5 12h14"/>',
  refresh:
    '<path d="M21 12a9 9 0 1 1-2.64-6.36"/><path d="M21 3v6h-6"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.6-3.6"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/>',
  user: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
  logout:
    '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="m16 17 5-5-5-5"/><path d="M21 12H9"/>',
  command:
    '<path d="M9 6a3 3 0 1 0-3 3h12a3 3 0 1 0-3-3v12a3 3 0 1 0 3-3H6a3 3 0 1 0 3 3z"/>',
  minimize: '<path d="M5 12h14"/>',
  maximize: '<rect x="5" y="5" width="14" height="14" rx="2"/>',
  'window-close': '<path d="M18 6 6 18"/><path d="m6 6 12 12"/>',
  back: '<path d="M19 12H5"/><path d="m12 19-7-7 7-7"/>',
  forward: '<path d="M5 12h14"/><path d="m12 5 7 7-7 7"/>',
  reload:
    '<path d="M21 12a9 9 0 1 1-2.64-6.36"/><path d="M21 3v6h-6"/>',
  lock: '<rect x="4.5" y="10.5" width="15" height="10" rx="2.5"/><path d="M8 10.5V7a4 4 0 0 1 8 0v3.5"/>',
  star: '<path d="m12 2.8 2.9 5.9 6.5.95-4.7 4.58 1.11 6.47L12 17.64 6.19 20.7 7.3 14.23 2.6 9.65l6.5-.95z"/>',
  extensions:
    '<path d="M4 4h6v6H4z"/><path d="M14 4h6v6h-6z"/><path d="M4 14h6v6H4z"/><path d="M14 14h6v6h-6z"/>',
  download:
    '<path d="M12 3v12"/><path d="m7 10 5 5 5-5"/><path d="M5 21h14"/>',
  folder:
    '<path d="M3 7a2 2 0 0 1 2-2h4l2 3h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  play: '<path d="M7 4.5 20 12 7 19.5z"/>',
  pause: '<rect x="6.5" y="4.5" width="4" height="15" rx="1"/><rect x="13.5" y="4.5" width="4" height="15" rx="1"/>',
  trash:
    '<path d="M4 7h16"/><path d="M9 7V4h6v3"/><path d="m6 7 1 13h10l1-13"/><path d="M10 11v5"/><path d="M14 11v5"/>',
  'file-text':
    '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/><path d="M8 13h8"/><path d="M8 17h8"/>',
  'list-checks':
    '<path d="m3 6 1.5 1.5L7 5"/><path d="m3 12 1.5 1.5L7 11"/><path d="m3 18 1.5 1.5L7 17"/><path d="M11 6h10"/><path d="M11 12h10"/><path d="M11 18h10"/>',
  sparkles:
    '<path d="m12 3 1.9 5.6L19.5 10.5l-5.6 1.9L12 18l-1.9-5.6L4.5 10.5l5.6-1.9z"/><path d="M19 16.5 19.8 19l2.5.8-2.5.8L19 23l-.8-2.4-2.5-.8 2.5-.8z"/>',
  settings:
    '<path d="M4 7h10"/><path d="M18 7h2"/><circle cx="16" cy="7" r="2"/><path d="M4 17h2"/><path d="M10 17h10"/><circle cx="8" cy="17" r="2"/>',
  'book-open':
    '<path d="M2.5 4.5H8a4 4 0 0 1 4 4V21a3.5 3.5 0 0 0-3.5-3.5H2.5z"/><path d="M21.5 4.5H16a4 4 0 0 0-4 4V21a3.5 3.5 0 0 1 3.5-3.5h6z"/>',
  sidebar:
    '<rect x="3" y="4" width="18" height="16" rx="2.5"/><path d="M9 4v16"/>',
  more: '<circle cx="5" cy="12" r="1.4"/><circle cx="12" cy="12" r="1.4"/><circle cx="19" cy="12" r="1.4"/>',
  'fullscreen-exit':
    '<path d="M9 3v4a2 2 0 0 1-2 2H3"/><path d="M21 9h-4a2 2 0 0 1-2-2V3"/><path d="M3 15h4a2 2 0 0 1 2 2v4"/><path d="M15 21v-4a2 2 0 0 1 2-2h4"/>',
  fullscreen:
    '<path d="M3 9V5a2 2 0 0 1 2-2h4"/><path d="M15 3h4a2 2 0 0 1 2 2v4"/><path d="M21 15v4a2 2 0 0 1-2 2h-4"/><path d="M9 21H5a2 2 0 0 1-2-2v-4"/>',
  check: '<path d="M20 6 9 17l-5-5"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.2 2"/>',
  terminal: '<path d="m4 17 6-6-6-6"/><path d="M12 19h8"/>',
  activity: '<path d="M3 12h4l3-8 4 16 3-8h4"/>',
  mic: '<path d="M12 2a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3z"/><path d="M19 10v1a7 7 0 0 1-14 0v-1"/><path d="M12 18v4"/>',
  brain:
    '<path d="M9.5 3.5A3 3 0 0 0 6.6 8 3.2 3.2 0 0 0 5 13.8a3 3 0 0 0 1.4 4.5A3 3 0 0 0 12 20V4.5a3 3 0 0 0-2.5-1z"/><path d="M14.5 3.5A3 3 0 0 1 17.4 8a3.2 3.2 0 0 1 1.6 5.8 3 3 0 0 1-1.4 4.5A3 3 0 0 1 12 20"/>',
  database:
    '<ellipse cx="12" cy="5.5" rx="8" ry="3"/><path d="M4 5.5v6c0 1.66 3.58 3 8 3s8-1.34 8-3v-6"/><path d="M4 11.5v6c0 1.66 3.58 3 8 3s8-1.34 8-3v-6"/>',
  cpu: '<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v3"/><path d="M15 2v3"/><path d="M9 19v3"/><path d="M15 19v3"/><path d="M2 9h3"/><path d="M2 15h3"/><path d="M19 9h3"/><path d="M19 15h3"/>',
  eye: '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7z"/><circle cx="12" cy="12" r="3"/>',
  alert:
    '<path d="M12 3 2.8 19h18.4z"/><path d="M12 9v4"/><path d="M12 17h.01"/>',
  grid: '<rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/>',
  'panel-left':
    '<rect x="3" y="4" width="18" height="16" rx="2.5"/><path d="M9 4v16"/><path d="m5.5 12 1.5-1.5"/><path d="m5.5 12 1.5 1.5"/>',
  circle: '<circle cx="12" cy="12" r="8.5"/>',
  dot: '<circle cx="12" cy="12" r="4" fill="currentColor" stroke="none"/>',
};

/** 返回一个内联 SVG 字符串（宽高 1em，随 font-size 缩放）。 */
export function icon(name: IconName, className = ''): string {
  const cls = className ? ` class="${className}"` : '';
  return `<svg${cls} viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${PATHS[name]}</svg>`;
}

/** Skipper 云 + 对勾 logo（与 public/assets/brand/logo.svg 同形）。 */
export function brandLogo(className = 'sk-brand-logo'): string {
  return `<svg class="${className}" viewBox="0 0 32 32" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
    <defs>
      <linearGradient id="sk-logo-grad" x1="16" y1="3.5" x2="16" y2="28.5" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stop-color="#38bdf8"/>
        <stop offset="50%" stop-color="#1a73e8"/>
        <stop offset="100%" stop-color="#0b57d0"/>
      </linearGradient>
    </defs>
    <g fill="#1a73e8" opacity="0.28">
      <circle cx="8.8" cy="18.8" r="5.6"/>
      <circle cx="16" cy="13.8" r="6.8"/>
      <circle cx="23.2" cy="18.8" r="5.4"/>
      <rect x="8.4" y="15.2" width="15.2" height="9.2" rx="4.6"/>
    </g>
    <path d="M22.2 5.4C20.2 3.4 17.6 4.4 17 8.6L15 23.4C14.4 27.6 11.8 28.6 9.8 26.6" stroke="url(#sk-logo-grad)" stroke-width="3.2" stroke-linecap="round"/>
  </svg>`;
}
