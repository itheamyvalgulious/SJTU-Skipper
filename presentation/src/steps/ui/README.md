# steps/ui — UI 步骤编排（cover → … → manim）

`src/steps/ui/` 是核心功能前后两段 UI 步骤的实现（`uiStepsA` + `uiStepsB`），
共 10 个 Step；总装配是
`[...uiStepsA, ...introScene(3d), ...uiStepsB, ...outroScene(3d)]`。

## 步骤清单

| id | 标题 | 内容（一次点击 = 一个 Step） |
| --- | --- | --- |
| `cover` | 封面 | 封面进场（网格/航线/标题擦除），光标隐藏 |
| `ui-intro` | Skipper 是什么 | `left+center` 应用壳入场（左栏聚焦「SJTU-Skipper 答辩」，右侧生成栏关闭）→ 打开「笔记」页签，正中央呈现居中 Skipper 词义卡 |
| `ui-need` | 世界需要 Skipper · 课堂构成与学生心声 | 旧 intro 页先淡出微左移并卸载 → 左栏平滑收起为 `center-only` → need 页滑入淡入；构成条 + 三张心声卡 + 结论一次完整展开（无假点击翻页） |
| `ui-cycle` | 良性循环 | 平滑换页到循环页（无假点击）；50% + 循环图；光点持续匀速转动不停，不截断、不冻结；完成态光标隐藏（供 3d 截图） |
| `seg-notes` | 分段笔记 | 课程树聚焦「数学分析 · 12-09 直播」；从暗处淡入课次页 → 右栏平滑滑入（`center+right`）→ 切「笔记」右栏 → 打开分段笔记页签 → 展开第 2 段 |
| `seg-progress` | 进度条与任务日志 | 切「课次」页签 → 右栏平滑收起（`center-only`）→ 真实进度场景约 5s 流水线跑完 5 条到 100%，光标停在总进度处 |
| `full-notes` | 完整笔记 · 分类浏览 | 右栏平滑滑入（`center+right`，展示真实生成面板 `gen-mode`）→ 打开全宽完整笔记 → 示意概要/详细 → 浏览 通知 → 闲话 → 知识；`enter` 收尾后启动正文 32px/s 持续缓滚（期间点击可直接进入下一步）；`exit` 停缓滚，`settle` 也启动缓滚 |
| `supplement` | 课外补充笔记 | 停止缓滚、右栏平滑收起（`center-only`）、隐藏顶部 lead → `scrollToSupplement(0.2)` 0.2s 精准滚到第一张 `.nt-supp-card` 补充卡片并居中 |
| `ask` | 划词提问 · 流式回答 | 停止残余滚动并把目标句滚到屏幕正中 → 虚拟鼠标清晰缓慢拖选（蓝色高亮逐字扫开）→ 松开浮现菜单 → 悬停快速/深度 → 点快速 → 输入 → 发送 → 宽幅无滚动条回答卡直接展开并流式输出完整回答 |
| `manim` | Manim 视频 | 虚拟鼠标点顶栏「视图」（`menu-view`/兼容 `nav-view`）→ 真实下拉菜单弹出并停顿 → 移到并高亮「Manim 视频」→ 点击关闭菜单并打开页签 → 生成（≈3.6s）→ 预览；`exit`/`settle` 确保菜单关闭 |

每个 Step 的 `settle()` 都幂等，支持深链 `#step=<id>`、`←` 后退、G 菜单跳转；
动画中点击 = 快进（`tl.finish + cursor.finish`）。

## 共享接口（`src/steps/shared/`）

### `layers.ts`

- `setLayerMode(ctx, 'ui'|'gl'|'both', { fade?, at? })`：控制 `#ui` / `#gl`
  的可见性、不透明度与 `pointer-events`；带 `fade` 时动画挂进 `ctx.tl`（可快进）。
- `settleLayerMode(ctx, mode)`：同步完成态（settle 用）。
- `resetStageTop(ctx)`：清掉外部留在 `#ui/#gl` 上的 transform / filter。
- `setOverlay(ctx, content|null)`：overlay 图层（字幕/标题）写入。
- `clearForeignOverlays(ctx)`：移除外来 DOM 覆盖层。

### `app.ts`

- `getShell(ctx): ShellView`（含 `.el`）/ `showShell(ctx)` / `hideShell(ctx)` /
  `shellVisible(ctx)`；`getApp(ctx)` 拿完整 `AppRefs`。
- 视图懒加载单例：`getCover / resetCover / getDoc(ctx,'intro'|'need'|'cycle') /
  getCourse / mountCourse / getSegNotes / getFullNotes / getAsk / resetAsk /
  getManim / getReviewDoc / getThanks / ensureProgress`。
- 页签工具：`ensureTab(app,title,{wide?}) / mountTab(app,title,el,{wrap?,wide?}) /
  activateNow(app,title) / tabEl / pageEl`。
- 应用壳关闭浏览器外框（`browserChrome: false`），完整笔记页签按 `wide: true` 铺满内容区宽度。
- `window.__stepsUiApp` 暴露共享应用引用，供验证脚本在截图时暂停/归一化持续缓滚（不改演示逻辑）。

### `steps/ui/scenes.ts`

- `animateShellLayout(shell, layout, duration=0.36)`：调用 `shell.animateLayout(layout, { duration })` 平滑收放左右栏；
- `transitionDoc(ctx, app, id, opts)`：旧页淡出微左移并卸载 →（可选）平滑切换布局 → 新页滑入淡入；
- `startFullAmbientScroll / stopFullAmbientScroll`：透传 `FullNotesView` 的持续缓滚接口。

### DOM 归属约定（重要）

- `#ui` 图层属于应用壳：`steps-ui` 只在此挂 `.su-app`（壳）/ `.su-veil`（黑幕）/
  `.su-cover`（封面）三个包裹层；
- 其它步骤（3d）如需要往 `#ui` / `#overlay` 挂 DOM，请加 `data-owner="3d"`
  标记（或 `step3d-` 前缀类名），并在自己的 `exit/settle` 里清理；
- UI 步骤每次 enter/settle 会调用 `clearForeignOverlays(ctx)` 兜底：`#ui` 里
  非三个包裹层的子节点、`#overlay` 里 `data-owner="3d"` / `step3d-*` 的节点会被移除，
  保证从 3D 步骤直跳回来时不会残留或黑屏。

## 自测入口与验证

- 临时入口：`bun run dev` → `http://127.0.0.1:5180/dev/steps-ui.html`（只装配 uiStepsA+B）。
- 验证脚本：`node scripts/verify-steps-ui.mjs`

```bash
cd presentation && bun run dev          # 5180
node scripts/verify-steps-ui.mjs                    # 默认 dev 入口（headless swiftshader）
PAGE=app BASE_URL=http://127.0.0.1:5181 node scripts/verify-steps-ui.mjs   # 真实入口（先 bun run build + preview）
ONLY=seg-notes,full-notes node scripts/verify-steps-ui.mjs                 # 只测指定步骤
HEADED=1 DISPLAY=:10 RECORD_ONLY=1 node scripts/verify-steps-ui.mjs        # 只录 walkthrough.webm
```

验证内容：(a) 顺序播放（动画中点 + 完成后截图）；(b) `#step=<id>` 深链；
(c) 从下一步 `←` 后退；(d) 动画中点击快进；(e) 从 3d 步骤（app 入口的 `earth`）直跳；
五路的完成态做像素对比（960×540 下采样，默认阈值 mean≤2.5 / 差异像素≤0.6%；
`ui-cycle` 光点持续旋转、侧栏动画后文本子像素抗锯齿有极小差异，阈值略放宽）。
截图校验时 `shot()` 仅对 `full-notes` 暂停持续缓滚并归一化 `scrollTop`，对 `supplement` 重新居中补充卡片；
演示中的持续缓滚与光点旋转保持真实运行。
产物在 `docs/shots/steps-ui/`（含 `report.json`、`summary.txt`、`walkthrough.webm` 顺序播放录像）。
