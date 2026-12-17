# SJTU-Skipper 演示网页（presentation/）

PPT 演讲大赛用的演示网页：不是线性 PPT，而是一条"浏览器屏幕 → 阶梯教室 → 功能演示 → 笔记本内部 → 地球"的长镜头故事线。**每个步骤展示完后由演讲者点击一次进入下一步**。

- 技术栈：Vite + TypeScript(strict) + three.js + GSAP + KaTeX，原生 DOM/CSS，无框架；
- 逻辑分辨率 **1920×1080**，`#stage` 按视口等比缩放 + 黑边居中；
- 所有资源本地打包，**禁止运行时 CDN**（教室可能离线）；
- 目标机器：Intel 核显 + 1080p，目标 60fps（最低 30）。

## 快速开始

```bash
cd presentation
bun install

bun run dev        # http://127.0.0.1:5180
bun run typecheck  # tsc --noEmit
bun run build      # 产物在 dist/（base './'）
bun run preview    # http://127.0.0.1:5181 静态服务器（推荐演示用这个）
```

正式演示：用 `bun run preview` 或任意静态服务器（`python3 -m http.server` 等）通过 **localhost** 打开 `dist/`。
**不要用 `file://` 直接打开**：WebGL 纹理与 `getUserMedia` 都会受浏览器限制。

## 快捷键 / 交互

| 操作 | 行为 |
| --- | --- |
| 点击任意处 / `空格` / `→` / `PageDown` | 下一步 |
| 动画进行中再次触发 | **快进当前动画到完成态**（不跳步） |
| `←` / `PageUp` | 上一步（直接跳到完成态，不播动画） |
| `G` | 步骤跳转菜单（半透明列表，Esc 关闭） |
| `#step=<id>`（URL） | 直达某一步的完成态 |
| `M` | 麦克风音量驱动 ⇄ 固定节拍（~100 BPM） |
| `F` | 全屏 |
| `D` | 调试面板（FPS / 三角面数 / 当前步骤） |
| `H` | 隐藏/显示真实鼠标指针（演示态防双光标） |

> 点击动作由虚拟鼠标演示，真实鼠标点击永远只用于"推进步骤"；虚拟鼠标层 `pointer-events: none`，不会误触。

## 目录结构

```
presentation/
├─ index.html            # 图层骨架：#gl → #ui → #overlay → #cursor（+ #boot）
├─ vite.config.ts        # base './'，dev 5180 / preview 5181
├─ src/
│  ├─ main.ts            # 启动：Stage/Cursor/Audio/Director 装配
│  ├─ style.css          # 全局样式（图层、光标、菜单、占位步骤）
│  ├─ core/              # 引擎（本目录为 scaffold-core 的职责范围）
│  │  ├─ stage.ts        # 唯一 WebGLRenderer、帧循环、可选暗角+颗粒后处理
│  │  ├─ director.ts     # 步骤机：next/prev/goto/快进/深链/跳转菜单/按键
│  │  ├─ timeline.ts     # 步骤动画时间线（gsap 封装，支持 finish() 快进）
│  │  ├─ tween.ts        # 独立 tween/delay 工具 + 缓动别名
│  │  ├─ cursor.ts       # 虚拟鼠标（贝塞尔移动、点击涟漪、框选）
│  │  ├─ audio.ts        # AudioMeter：麦克风 RMS / 固定节拍 fallback
│  │  ├─ scaling.ts      # 1920×1080 逻辑坐标 ↔ 屏幕坐标
│  │  └─ debug.ts        # D 键调试面板
│  ├─ ui/                # 仿 Skipper 界面 DOM 组件（recon-ui / UI worker）
│  ├─ world/             # 3D 模块：figures / classroom / fx-particles / space / laptop-internals
│  └─ steps/             # 每个演示步骤的编排（当前为占位 index.ts）
├─ public/assets/        # 图片、视频、字体等随包资源（public/assets/** → dist/assets/**）
├─ dev/                  # 各 3D 模块独立调试页：/dev/<name>.html（Vite dev 直接访问）
└─ docs/
   ├─ ui-spec.md …       # 规格/清单
   └─ shots/<worker>/    # 验证截图
```

## 模块约定（所有 worker 请遵守）

### 步骤 `Step`（`src/steps/`）

```ts
interface Step {
  id: string;                 // URL 深链用的稳定 id
  title: string;              // 跳转菜单显示用
  enter(ctx: StepCtx): Promise<void> | void;
  settle(ctx: StepCtx): void; // 幂等！完成态直跳
  exit?(ctx: StepCtx, next: Step): void;
}
```

- **enter**：先同步设置初始状态，再把本步骤的所有动画**一次性**组合到 `ctx.tl`（或 `await ctx.cursor.*`），最后 `await ctx.tl.play()`。不要 `play()` 之后再追加 tween。
- **settle**：同步把画面设为完成态，**必须幂等**；导演会在「后退/跳转（instant）、快进完成、enter 结束后」调用它做一致性收尾。若步骤没有动画，`enter` 可直接返回、只实现 `settle`。
- **exit**：同步清理（不要做动画）；下一个步骤负责自己的初始状态。
- 快进 = `tl.finish()` + `cursor.finish()`；instant 跳转 = 新 Timeline 以 instant 模式构造，`play()` 直接 snap。

`StepCtx` 提供：`stage`（渲染器）、`ui`/`overlay`（DOM 图层）、`cursor`、`audio`、`tl`（本步时间线）、`worlds`（3D 模块共享注册表，`Record<string, any>`，模块自注册）。

### 虚拟鼠标（`core/cursor.ts`）

- 坐标是 1920×1080 逻辑坐标，随 `#stage` 缩放；
- `moveTo(x, y, { duration?, ease?, arc? })` 沿贝塞尔弧线；
- `moveToEl(el, 'center' | 'top-left' | …)`、`click()`、`clickEl(el)` 均已实现；
- `dragSelect(fromEl | point, toEl | point)` 画蓝色半透明选区；
- 所有方法返回 Promise，可 `await`；快进时自动 snap（不会卡住演讲节奏）。

### 音量（`core/audio.ts`）

`audio.level`（0..1，已平滑）；默认固定节拍，按 `M` 或调用 `audio.enableMic()` 切到麦克风（失败自动回落节拍）。可驱动人物口型/波形等。

### 3D 模块（`src/world/<module>/`）

- 每个模块导出 `create*()` 工厂，自行注册到 `ctx.worlds`（例如 `worlds.classroom = createClassroom(...)`），并暴露 `dispose()`；
- 只允许一个 `WebGLRenderer`（`stage.renderer`）；模块不碰 DOM 图层，UI 走 `ui/`；
- 阴影：全场景最多一盏灯开阴影（1024 贴图），其余用假接触阴影（贴片/渐变）；
- 调试页：`dev/<name>.html` + `src/world/<module>/demo.ts`，`/dev/<name>.html` 独立跑模块。

### 视觉规范（摘要）

- 3D 世界冷峻极简：人物 `#E8EBEE` 哑光，环境 `#2A2F35~#9AA1A9` 冷灰；唯一强调色 Skipper 蓝 `#1F6FEB`；
- ACES tone mapping + sRGB，雾 + 柔和半球光；不要卡通化描边/高饱和；
- UI 层沿用真实 Skipper 界面（浅色、白卡片、圆角、蓝强调，见项目根 `docs/assets/screenshot-*.jpg` 与 `docs/ui-spec.md`），但字号放大：正文 ≥ 28px，标题 56–96px；
- 动画手感：进场 `power3.out` / 位移 `power2.inOut`（见 `core/tween.ts` 的 `Ease`）。

### 性能预算

- `pixelRatio = min(devicePixelRatio, 1.5)`（Stage 已内置）；
- 全场景三角形 < 200k；材质尽量共享、避免每帧 new 对象；
- 后处理只用廉价的：默认 CSS 暗角；需要时 `stage.setPostFx(true)`（暗角+颗粒单 pass）；
- 大纹理必须压缩；视频纹理最多 1 路 1080p。

## 验证

- `bun run typecheck && bun run build` 必须通过；
- 冒烟截图脚本：`python3 scripts/verify-scaffold-core.py`（需要 preview 已启动在 5181；输出到 `docs/shots/scaffold-core/`，同时检查 console 无报错、快进/后退语义）。
