# 应用壳 `createShell`

仿 SJTU-Skipper 的三栏应用壳：可选浏览器外框、顶栏、课程树、中间页面页签、右侧“生成”面板、状态栏，以及全屏内容退出动画。

- 源码：`src/ui/shell/shell.ts`、`shell.css`、`data.ts`、`icons.ts`
- 分辨率：填满父容器（演示中为 1920×1080）
- 依赖：`styles/tokens.css`、`styles/components.css`（模块内部已 import）

## 快速使用

```ts
import { createShell, attachTimeline } from '@/ui/shell';
import { createCoursePage } from '@/ui/course';

const shell = createShell({
  browserChrome: true,      // 是否画浏览器外框
  layout: 'all',            // all | center-only | center+right | full
  tabs: ['课次'],           // 中间页签
  rightTab: 'class',        // class | notes
});

// 中间内容页
const course = createCoursePage({
  rightHosts: { class: shell.classPanelHost, notes: shell.notesPanelHost },
});
shell.mountPage('课次', course.el);

document.querySelector('#ui')!.appendChild(shell.el);

// 播放：所有动画工厂返回未播放的 gsap timeline
await shell.activateTab('课次').play();
// 或者组合进步骤主时间线（子 timeline 是 paused，必须用 attachTimeline 解 paused）
attachTimeline(ctx.tl.raw, shell.animateLayout('center+right', { duration: 0.8 }));
```

## `createShell(options)`

| 选项 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `browserChrome` | `boolean` | `false` | 绘制 Chrome 风格外框（一个标签页 + 地址栏 + 窗口按钮） |
| `layout` | `'all' \| 'center-only' \| 'center+right' \| 'full'` | `'all'` | 初始布局 |
| `tabs` | `string[]` | `['课次']` | 初始中间页签 |
| `activeTab` | `string` | 第一个 | 初始激活页签 |
| `rightTab` | `'class' \| 'notes'` | `'class'` | 右面板初始页签 |
| `courses` | `CourseNode[]` | 内置真实课程 | 课程树数据 |
| `selectedClassId` | `string` | demo 课次 | 初始选中课次 |
| `address` | `string` | `127.0.0.1:8765` | 地址栏文字 |
| `userName` | `string` | `陈同学` | 顶栏用户显示名 |
| `exitButton` | `boolean` | `true` | 创建“退出全屏”按钮（默认隐藏） |
| `status` | `ShellStatusUpdate` | — | 初始底部状态栏（运行中 / 排队 / 资源池） |
| `className` | `string` | — | 附加类名 |

### 布局语义

- `all`：课程树 320px + 中间内容 + 右侧面板 388px；
- `center+right`：收起课程树；
- `center-only`：左右面板都收起；
- `full`：沉浸模式，隐藏浏览器框、顶栏、状态栏、两栏，中间内容铺满。

折叠后的侧栏边缘会出现贴边展开按钮（`expand-left` / `expand-right`）。

## `ShellView` API

| 成员 | 返回 | 说明 |
| --- | --- | --- |
| `el` | `HTMLElement` | 壳根节点 |
| `topbar` / `left` / `center` / `right` | `HTMLElement` | 各区域根节点 |
| `centerBody` | `HTMLElement` | 中间页面滚动容器 |
| `centerTabs` | `HTMLElement` | 中间页签容器 |
| `browserChrome` | `HTMLElement \| null` | 浏览器外框根节点 |
| `statusbar` | `HTMLElement` | 底部状态栏根节点 |
| `setStatus(patch)` | `void` | 动态更新状态栏：`{running?, queued?, pools?: {llm?: string, stt?: string, vlm?: string, ratio?: number}}` |
| `getStatus()` | `ShellStatusState` | 当前状态栏快照 |
| `classPanelHost` / `notesPanelHost` | `HTMLElement` | 右面板“课次/笔记”卡槽 |
| `pageHost(title)` | `HTMLElement` | 取得/创建某页签的内容宿主 |
| `mountPage(title, el)` | `void` | 替换某页签内容（不播放动画） |
| `openTab(title, opts?)` | `Timeline` | 新建页签；`opts.activate=false` 只创建不激活，`opts.wide=true` 取消内容区 1280px 限宽（大字演讲页用），`opts.closable=false` 隐藏关闭按钮 |
| `closeTab(title)` | `Timeline` | 关闭页签（至少保留一个） |
| `activateTab(title)` | `Timeline` | 切换页签（淡出旧页 + 淡入新页） |
| `setActiveTab(title)` | `void` | 立即切换 |
| `settleTab(title)` | `void` | 幂等完成态：确保页签存在并激活 |
| `hasTab(title)` | `boolean` | — |
| `setLayout(layout)` | `void` | 立即切换布局（无动画） |
| `animateLayout(layout, {duration})` | `Timeline` | 平滑切换布局 |
| `settleLayout(layout?)` | `void` | 立即应用布局（默认当前） |
| `getLayout()` | `ShellLayout` | — |
| `setLeftCollapsed(bool)` / `animateLeftCollapsed(bool)` | `void` / `Timeline` | 单独收起/展开课程树 |
| `setRightCollapsed(bool)` / `animateRightCollapsed(bool)` | `void` / `Timeline` | 单独收起/展开右侧面板 |
| `setRightTab('class'\|'notes')` | `void` | 立即切换右面板页签 |
| `activateRightTab(tab)` | `Timeline` | 带淡入切换 |
| `selectClass(classId)` | `Timeline` | 选中课程树课次（自动展开课程） |
| `settleSelectClass(classId)` | `void` | 同步选中态 |
| `setCourseOpen(courseId, open)` | `void` | 展开/收起课程 |
| `scrollTo(y \| el, {duration, offset})` | `Timeline` | 当前页平滑滚动 |
| `settleScroll(y \| el, offset?)` | `void` | 立即滚动到目标 |
| `pressAnchor(anchor)` / `pressButton(anchor)` | `Timeline` | 按下反馈（缩放回弹） |
| `setFullscreen(on)` | `void` | 隐藏壳内容 / 显示“退出全屏”按钮 |
| `isFullscreen()` | `boolean` | — |
| `animateExitFullscreen(fromEl?, opts?)` | `Timeline` | 全屏内容收缩到中间内容区 + 壳淡入 |
| `settleExitFullscreen()` | `void` | 幂等完成态 |
| `centerRect()` | `DOMRect` | 中间内容区屏幕矩形 |
| `settle()` | `void` | 把壳恢复为一致完成态 |
| `dispose()` | `void` | 清理并移除 |

### 全屏退出

```ts
shell.setFullscreen(true);                 // 全屏内容（外部 canvas/div）铺满
const tl = shell.animateExitFullscreen(spaceEl, {
  duration: 1.25,
  fadeOut: true,                           // 缩到中心后淡出，露出中间页
  keepHidden: true,                        // 结束后隐藏 fromEl（默认）
  endRadius: 24,
  onComplete: () => {},
});
await tl.play();
```

`fromEl` 会被临时移到 `document.body` 以获得不受 `#stage` 缩放影响的 fixed 坐标，结束后恢复原父节点并隐藏（`keepHidden: false` 可保留原样式）。再次使用同一元素时需自行恢复 `display`。未传 `fromEl` 时只做中间页缩放淡入。

## 数据锚点 `data-anchor`

| anchor | 位置 |
| --- | --- |
| `browser-tab` / `browser-reload` / `address` / `browser-min` / `browser-max` / `browser-close` | 浏览器外框 |
| `brand` / `menu-courses` / `menu-view` / `menu-settings` / `menu-debug` | 顶栏 |
| `top-theme` / `top-command` / `top-user` | 顶栏右侧 |
| `collapse-left` / `expand-left` / `refresh-courses` | 课程树 |
| `collapse-right` / `expand-right` | 右侧面板 |
| `right-tab-class` / `right-tab-notes` | 右面板页签 |
| `page-tab-class` / `page-tab-notes` / `page-tab-chunks` / `page-tab-queue` / `page-tab-log` | 中间页签（按标题映射；未知标题自动生成） |
| `new-tab` / `page-more` | 页签栏右侧 |
| `course-<courseId>` / `class-<classId>` | 课程树行 |
| `exit-fullscreen` | 退出全屏按钮 |

`openTab` 的页签内部锚点为 `page-tab-<标题>`（常见标题有固定短名），关闭图标无独立 anchor。

## 预览

```text
/dev/ui.html?worker=ui-shell&view=shell&state=browser
/dev/ui.html?worker=ui-shell&view=shell&state=plain
/dev/ui.html?worker=ui-shell&view=shell&state=center-only
/dev/ui.html?worker=ui-shell&view=shell&state=full
/dev/ui.html?worker=ui-shell&view=shell&state=browser&play=1
/dev/ui.html?worker=ui-shell&view=exit-fullscreen&state=start|mid|end
/dev/ui.html?worker=ui-shell&view=exit-fullscreen&play=1
```

`state=center+right` 写在 URL 里时 `+` 会被解析成空格，请写成 `state=center%2Bright`。

`&worker=ui-shell` 只加载本 worker 的预览模块（更快、互不干扰）；不带该参数时会加载全部 `dev/ui-previews/*.ts`。预览台会自动移除 Vite 的全屏错误遮罩，加载失败仍打印在 console。

## 时间线约定

所有动画工厂返回 **paused** gsap timeline，不自动播放：

- 单独播放：`await view.animateLayout('all').play()`；
- 组合进步骤主时间线：使用 `attachTimeline(parent, child, position?)`（会解除 child 的 paused 状态），否则 gsap 嵌套 timeline 不会前进；
- `settle()` / `settleXxx()` 同步设置完成态，幂等。

截图：`docs/shots/ui-shell/shell-browser.png`、`shell-plain.png`、`exit-fullscreen-*.png`。
