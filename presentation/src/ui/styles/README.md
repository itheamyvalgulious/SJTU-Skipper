# 共享样式与组件

给所有 UI 视图使用的基础层。只读使用，修改请找 ui-shell。

- `tokens.css` — 浅色主题 token + 大屏字号/间距/圆角/阴影/层级
- `components.css` — `.sk-*` 共享组件
- 预览：`/dev/ui.html?view=components`（组件总览截图）

## 使用方式

```ts
// 视图入口 import 一次即可（Vite 会去重）
import '../styles/tokens.css';
import '../styles/components.css';
```

根字号 / 字体：

```css
.my-view {
  font-family: var(--font-sans); /* 已含 HarmonyOS Sans SC / PingFang SC / Microsoft YaHei / Noto Sans CJK SC */
  color: var(--fg);
  font-size: var(--fs-body);     /* 30px */
}
```

## Token 速查

| 类别 | 变量 |
| --- | --- |
| 表面 | `--surface` `--surface-subtle` `--surface-raised` `--layer` `--layer-2` `--layer-3` |
| 文字 | `--fg` `--muted` `--muted-2` `--on-accent` `--selected-text` |
| 线框 | `--border` `--border-subtle` `--border-strong` |
| 主色 | `--accent` `--accent-hover` `--accent-soft` `--accent-soft-2` `--accent-soft-3` `--hover` `--hover-strong` `--focus-ring` |
| 语义 | `--success` `--success-soft` `--warning` `--warning-soft` `--error` `--error-soft` `--live` |
| 阴影 | `--shadow-sm` `--shadow-md` `--shadow-lg` `--shadow-xl` `--shadow-accent` |
| 品牌 | `--brand-gradient` `--brand-gradient-h` `--brand-gradient-soft` `--brand-text-gradient` `--brand-sheen` `--surface-glow` |
| 圆角 | `--radius-sm` `--radius-md` `--radius-lg` `--radius-xl` `--radius-pill` |
| 字号 | `--fs-caption` 22 / `--fs-sm` 24 / `--fs-label` 26 / `--fs-body` 30 / `--fs-progress` 30 / `--fs-tab` 32 / `--fs-title` 34 / `--fs-h1` 64 / `--fs-h2` 56 / `--fs-display` 88 / `--fs-brand` 40 |
| 间距 | `--space-1` 8 / `--space-2` 16 / `--space-3` 24 / `--space-4` 32 / `--space-5` 48 / `--space-6` 64 |
| 控件 | `--control-h` 68 / `--control-h-sm` 52 / `--control-h-lg` 76 |
| 布局 | `--topbar-h` 96 / `--statusbar-h` 48 / `--left-w` 320 / `--right-w` 388 / `--content-max` 1280 |
| 动效 | `--ease` `--ease-out` `--ease-in-out` `--dur-fast/base/slow` |
| 层级 | `--z-drawer` 100 / `--z-popover` 200 / `--z-toast` 300 / `--z-fullscreen` 1000 |

## 组件类

### 按钮（全胶囊）

```html
<button class="sk-btn sk-btn--primary">开始处理</button>
<button class="sk-btn sk-btn--outline">打开课次</button>
<button class="sk-btn sk-btn--secondary">暂停处理</button>
<button class="sk-btn sk-btn--danger">删除输出</button>
<button class="sk-btn sk-btn--danger-solid">删除笔记</button>
<button class="sk-btn sk-btn--text">查看日志</button>
<button class="sk-btn sk-btn--outline sk-btn--icon">…</button>
```

尺寸：默认 68px / `.sk-btn--sm` 52px / `.sk-btn--lg` 76px / `.sk-btn--icon` 正方形。
状态：`.is-pressed`、`.is-busy`、`disabled`。

### 状态胶囊

```html
<span class="sk-status sk-status--running"><span class="sk-status__dot"></span>处理中</span>
<span class="sk-status sk-status--done">已结束</span>
```

变体：`--running`（蓝 + 呼吸点）/ `--done`（绿）/ `--warn` / `--error` / `--idle` / `--live`（红）。
徽章：`.sk-badge` + `--muted` / `--success` / `--warning` / `--outline`。

### 页签

```html
<div class="sk-tabs">
  <button class="sk-tab is-active">课次</button>
  <button class="sk-tab">完整笔记</button>
</div>
<div class="sk-tabs sk-tabs--pill">
  <button class="sk-tab is-active">课次</button>
  <button class="sk-tab">笔记</button>
</div>
```

### 卡片 / 进度 / 表单

- `.sk-card`（`__head` `__title` `__sub` `__actions` `__body` `__footer`；`--flush` `--soft` `--raised` `--accent` `--brandline`）
- `.sk-progress` > `.sk-progress__track` > `.sk-progress__fill`（内联 width）；`--lg` `--sm` `--still` `--done`；默认带品牌渐变流光
- `.sk-progress-row`（`__label` `__value` `__bar`，右对齐等宽数字）
- `.sk-switch`（加 `.is-on`，内部 `.sk-switch__thumb`，可作 `<button role=switch>`）
- `.sk-select`（`--block` / `--sm` / `--open`）、`.sk-input`、`.sk-textarea`
- `.sk-kv`（`__k` `__v`）、`.sk-list` / `.sk-list-item`
- `.sk-empty`、`.sk-avatar`、`.sk-dot`（`--live/--running/--warn/--error`）、`.sk-divider`、`.sk-spinner`
- `.sk-menu` / `.sk-menu__item`（下拉浮层）
- 工具类：`.sk-num`（tabular-nums）、`.sk-mono`、`.sk-muted`、`.sk-grad-text`、`.sk-scroll`

## 约定

1. 所有类名以 `sk-` 开头；视图自己的类名加视图前缀（如 `cp-`、`ql-`、`pg-`）。
2. 不写裸色值；渐变 / 阴影形状除外。语义色只用语义变量。
3. 控件高度优先用 `--control-h*`；按钮圆角一律 `--radius-pill`。
4. 大屏正文 ≥ 28px；面板内可降一档到 20–24px，但页面标题与关键数字保持 28px+。
5. 动画用 GSAP；尊重 `prefers-reduced-motion`（tokens 已把 `--dur-*` 设为 0）。
6. 动画工厂返回 paused timeline；组合时用 `attachTimeline(parent, child)`（`src/ui/timeline-utils.ts`）。
