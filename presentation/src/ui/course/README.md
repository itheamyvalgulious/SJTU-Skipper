# 课次页 / 任务队列 / 进度演示

复刻 SJTU-Skipper 的课次处理页与处理进度可视化。

- `course-page.ts` — 课次页（中间进度卡 + 右侧“课次处理/笔记/处理队列”卡）
- `queue-log.ts` — Phase → StepGroup → Step 状态列表 + 实时执行日志
- `progress.ts` — 进度演示同屏场景 + 5 秒进度时间线 + 数据加载
- `*.css` — 各视图样式（类名分别以 `cp-`、`ql-`、`pg-` 前缀）

## 课次页 `createCoursePage(options)`

```ts
import { createCoursePage } from '@/ui/course';

const course = createCoursePage({
  // title 默认：「数学分析（荣誉）III 12-09 07:55-09:45 录播」
  preset: 'processing',      // processing | done | progress-start | progress-end
  compact: false,
  rightHosts: { class: shell.classPanelHost, notes: shell.notesPanelHost },
});
shell.mountPage('课次', course.el);
```

| 选项 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| `title` | `string` | demo 课次标题 | 页面大标题 |
| `durationLabel` | `string` | `1:49:53` | 媒体总时长 |
| `chunks` | `number` | `12` | 分段笔记段数 |
| `mediaSize` | `string` | `1.5GB` | 下载总量 |
| `preset` | `CoursePreset` | `processing` | 初始状态 |
| `compact` | `boolean` | `false` | 紧凑模式（进度演示左栏 / 浏览器框内） |
| `rightHosts` | `{ class, notes }` | — | 提供时自动挂载右面板卡片 |
| `buildRight` | `boolean` | `true` | 是否构建右面板卡片 |

### `CoursePageView`

| 成员 | 说明 |
| --- | --- |
| `el` | 中间页根节点 |
| `rightClass` / `rightNotes` | 右面板“课次/笔记”卡片根节点 |
| `titleEl` / `statusEl` / `sideStatusEl` | 标题与状态胶囊 |
| `rows` | `total / download / stt / vlm / chunk` 每行的 `card/valueEl/percentEl/fillEl` |
| `setPreset(preset)` | 同步整页状态 |
| `setRow(key, {value?, percent})` | 单行更新（百分比写入进度条与右侧数字） |
| `setStatus('running'\|'done'\|'warn'\|'idle', label)` | 同时更新页头与右卡状态胶囊 |
| `setChunkCount(done, total)` | 分段笔记行 |
| `setGenerationMode('detail' \| 'summary')` | 切换右栏笔记生成模式（同步 `data-anchor="gen-mode"` 下拉） |
| `getGenerationMode()` / `setSupplementLevel(level)` / `getSupplementLevel()` | 生成配置读写 |
| `animateRowsTo(targets, {duration})` | 数字/进度条动画（paused timeline） |
| `settleRows(targets)` | 同步把多行设为完成态 |
| `pressButton(anchor)` | 按钮按下反馈 |
| `scrollIntoView(el)` | 平滑滚动到元素 |
| `dispose()` | 清理 |

预设：
- `processing`：总 16% / 下载 100% / STT 16% / VLM 32% / 分段 0/12（贴合参考截图）；
- `done` / `progress-end`：全部 100%，状态“已结束”；
- `progress-start`：五条进度（总/下载/STT/VLM/分段）全部从 0 起步，由时间线驱动。

### 右面板卡片与锚点

- **课次处理**卡：状态胶囊（处理中 / 已结束）、`打开课次`、`取消处理`（结束后变“开始处理”）、两个复选框；
- **处理队列**卡：蓝色竖条 + 课次 + `18:00 / 1:49:53（16%）` + 暂停/取消；
- **笔记**页签：**完整笔记**卡（已结束 / 笔记生成模式 `gen-mode` / 课外补充范围 `gen-supplement` / 重新生成笔记 `gen-notes-btn` / 打开完整笔记 / 查看日志）与**分段笔记**卡（开关 / 已发布至 6594 秒 / 打开分段笔记）。

| anchor | 位置 |
| --- | --- |
| `refresh-class` | 页头刷新 |
| `open-class` | 页脚与右卡“打开课次” |
| `view-processing-log` | 页脚“查看处理日志” |
| `cancel-processing` | 课次处理卡主操作（处理中时） |
| `open-full-notes` | 完整笔记卡（需先把右面板切到 `notes` 页签） |
| `view-log` | 完整笔记卡“查看日志”（notes 页签） |
| `toggle-seg-notes` | 分段笔记开关（notes 页签） |
| `open-seg-notes` | 分段笔记卡（notes 页签） |
| `pause-queue` / `cancel-queue` | 处理队列卡 |

## 任务队列 `createQueueLog(options)`

```ts
const queue = createQueueLog({
  preset: 'processing',                 // processing | done | progress-start
  compact: false,
  showPool: true,
  classTitle: '数学分析（荣誉）III',
  classSubtitle: '12-09 07:55-09:45 录播',
  openGroups: ['chunks', 'writing', 'review'],
  lines: [],                            // 初始日志
});

queue.setStatus('running', '处理中');
queue.setStep('chunk_note', { status: 'running', progress: 0.58, duration: '3.4s' });
queue.setGroupProgress('chunks', 7, 12, 'running');
queue.appendLog({ time: '16:10:02', level: 'ok', text: 'chunk_note_0001 完成' });
```

| 选项 | 说明 |
| --- | --- |
| `compact` | 紧凑模式（进度演示右栏） |
| `showPool` / `logHeight` | 资源池 / 日志区高度 |
| `classTitle` / `classSubtitle` | 队列标题下方课次信息 |
| `preset` | 默认数据初始状态 |
| `phases` | 自定义 Phase/StepGroup/Step 数据 |
| `openGroups` | 初始展开的 StepGroup |
| `lines` | 初始日志行 |

### `QueueLogView`

| 成员 | 说明 |
| --- | --- |
| `el` / `queueEl` / `logEl` / `statusEl` | 根节点 / 队列滚动区 / 日志滚动区 / 状态胶囊 |
| `setStatus(state, label)` | 处理中 / 已结束；同步“实时/已结束”标记 |
| `setPhaseStatus(key, status)` | Phase 状态（`idle/queued/running/done/warn/error/skipped`） |
| `setPhaseCollapsed(key, collapsed)` | 折叠整个 Phase（进度演示进入完整笔记阶段时收起“预处理”） |
| `setGroupProgress(key, done, total, status?)` | StepGroup 进度、百分比、bar |
| `setStep(key, {status,duration,progress,range,name})` | Step 行 |
| `setGroupOpen(key, open)` | 展开/收起 StepGroup |
| `appendLog(line, {animate, scroll, level})` | 插入一行日志并自动滚到底部 |
| `setLog(lines)` / `clearLog()` | 全量替换 / 清空 |
| `setPool(used, limit)` | 资源池 |
| `reset()` | 恢复初始数据与日志空态 |
| `settleEnd()` | 全部完成、状态“已结束”、队列滚到底部 |
| `pressButton(anchor)` | 按钮反馈 |
| `dispose()` | 清理 |

日志级别颜色：`info` 灰、`ok` 绿、`warn` 琥珀、`error` 红、`debug` 浅灰。时间戳为等宽字体。

| anchor | 位置 |
| --- | --- |
| `refresh-queue` | 队列刷新 |
| `group-<groupKey>` | StepGroup 头 |
| `step-<stepKey>` | Step 行 |

默认 StepGroup：`media`（下载/音频）、`stt`、`vlm`、`chunks`（分段笔记 + 合并）、`outline`、`writing`（整合写作/补充自测）、`review`（审阅/修订）、`publish`。

## 进度演示 `createProgressScene` + `buildProgressTimeline`

```ts
import {
  createProgressScene,
  loadProgressSequence,
  buildProgressTimeline,
} from '@/ui/course';

const seq = await loadProgressSequence();       // 优先 progress-real.json
const scene = createProgressScene({ sequence: seq });
document.querySelector('#ui')!.appendChild(scene.el);

// 起始 / 结束态
scene.showStart(seq);
scene.applyAll(seq);                            // 同步回放，用于 state=end

// 5 秒进度时间线（paused）
const tl = scene.buildTimeline(seq, { duration: 5 });
await tl.play();

// 或者直接构建（不传 scene 时自动创建，挂在 tl.scene 上）
const tl2 = buildProgressTimeline(seq, { duration: 5 });
container.appendChild(tl2.scene.el);
```

场景布局：左栏课次页（进度卡 + 状态），右栏任务队列（Phase/Step 状态 + 执行日志），顶部是 12 段刻度、总进度与墙钟时间。动画期间：

- 总进度按“分段完成 → 合并 → 大纲 → 写作 → 补充 → 审阅 → 修订 → 发布”阶段平滑推进；
- 分段计数 1 → 12，顶部刻度逐个点亮；
- “预处理”阶段在进入完整笔记阶段后折叠，聚焦写作/审阅/发布；
- 日志按真实墙钟时间逐行涌入，最终状态为“已结束”且全部 100%。

> 总进度是用于演示的阶段映射；日志内容、时间戳、分段体量与顺序均来自真实 `progress-sequence.json`（仅重采样到约 5 秒），未编造。

### 数据来源与课程标题

- `loadProgressSequence()` 依次尝试 `assets/content/progress-real.json`、`assets/content/progress-sequence.json`（`progress-real.json` 出现后自动优先）。
- `progress-sequence.json` 的真实来源课次是 **初等数论 12-09 09:55-11:50**（媒体 1:54:51、12 段）。因此 `createProgressScene({ sequence })` 默认让左栏标题/时长/段数跟随序列的 `source_class`，保证进度数字与日志一致。
- 若想固定为其他课次，传入预构建的 `course`：

```ts
const course = createCoursePage({
  title: '数学分析（荣誉）III 12-09 07:55-09:45 录播',
  durationLabel: '1:49:53',
  chunks: 12,
  buildRight: false,
});
const scene = createProgressScene({ sequence: seq, course, totalChunks: 12 });
```

### `ProgressSceneView`

| 成员 | 说明 |
| --- | --- |
| `el` / `course` / `queue` | 场景根节点与两个子视图 |
| `reset(seq?)` | 回到“第一段刚产出”的起始态（1/12、总进度 8%） |
| `showStart(seq)` | 起始态 + 第一条完成日志 |
| `setOverall(p)` | 0..1 总进度（写总进度卡 + 顶部百分比） |
| `setChunkCount(done, total)` | 分段计数 + 顶部刻度 |
| `applyEvent(event, seq?, overall?, animate?)` | 应用单条真实事件（日志 + 队列 + 计数） |
| `applyAll(seq)` | 同步回放全部事件并结束 |
| `settleEnd(seq?)` | 全部 100%、状态“已结束” |
| `buildTimeline(seq, {duration})` | 返回 `ProgressTimeline`（`tl.scene` 指向本场景） |
| `dispose()` | 清理 |

## 时间线约定

所有动画方法返回 **paused** gsap timeline：

- 单独播放：`await view.animateRowsTo(...).play()`；
- 组合进步骤主时间线：`attachTimeline(ctx.tl.raw, view.someTimeline())`（解除子 timeline 的 paused 状态），否则嵌套 timeline 不会前进；
- `settleXxx()` 为同步幂等完成态。

## 预览

```text
/dev/ui.html?worker=ui-shell&view=course-page&state=processing|done
/dev/ui.html?worker=ui-shell&view=queue-log&state=start|end
/dev/ui.html?worker=ui-shell&view=progress&state=start|mid|end
/dev/ui.html?worker=ui-shell&view=progress&play=1
```

截图：`docs/shots/ui-shell/course-page.png`、`queue-log.png`、`progress-start/mid/end.png`。
