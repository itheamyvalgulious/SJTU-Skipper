# ui-notes · 笔记阅读器（分段 / 完整 / 补充 / 划词提问）

仿 SJTU-Skipper 阅读器的演示视图。浅色、白卡片、大圆角、Google 蓝强调；正文 ≥ 28px，
公式用工程内置 KaTeX；数据来自 `public/assets/content/demo-class/`。

目录：

```
src/ui/notes/
├─ index.ts          # 统一导出
├─ data.ts           # demo 课次数据、分段列表、补充条目
├─ dom.ts            # h()/icon()/clock() 等小工具
├─ lead.ts           # 笔记样式的大字导语块
├─ markdown.ts       # markdown-it + KaTeX + 脚注 + ::: fill/extra + {+...+}
├─ seg-notes.ts      # createSegNotes
├─ full-notes.ts     # createFullNotes（含概要 / 通知 / 闲话）
├─ supplement.ts     # createSupplementSection（完整笔记底部）
├─ ask.ts            # createAsk（划词提问，叠在完整笔记上）
├─ qa.ts             # qa-real.json 加载 + qa 替代品回落
└─ notes.css         # nt-* 样式与 md-body
```

## 设计约定（给编排 worker）

- 每个动画工厂返回 **paused 的 `gsap.core.Timeline`**；`settleXxx()` 同步、幂等。
- 工厂被调用时会把视图 **直接置到目标状态**，timeline 只负责“从视觉起点播到目标”。
  因此可以先把多个 factory 组合到 `ctx.tl`，再统一 `play()`。
- 需要虚拟鼠标的元素都带 `data-anchor`（见下表）。视图不依赖真实 DOM 点击。
- `createSegNotes` / `createFullNotes` 的根节点 `el` 高度 100%，挂到内容区即可；
  `createAsk` 会把浮层 append 到传入的 `root`（完整笔记的 `el`），root 需 `position:relative`
  （`createFullNotes` 已满足）。

## API

### `createSegNotes(opts?: { initialOpen?: number }): SegNotesView`

| 方法 | 说明 |
| --- | --- |
| `el` | 根节点 |
| `openSegment(no)` | 打开第 `no` 段（1-based，与界面“第 n 段”、`seg-n` 一致），返回 timeline |
| `settleOpenSegment(no)` | 直接打开 |
| `closeSegment()` / `settleCloseSegment()` | 收起阅读面板，回到空态 |
| `publishSegment(no)` | 第 `no` 段“生成中 → 已发布”，下一段自动转为生成中 |
| `settlePublishSegment(no)` | 直接完成发布 |
| `listEnter()` / `settleListEnter()` | 列表进场 |
| `currentOpen()` | 当前打开的段号 |

演示数据：第 2 段 = `chunks/0001`（10:00–20:00，含 `::: fill` 与脚注）；第 3 段初始为“生成中”。

### `createFullNotes(opts?: { category?; mode?; includeSupplement? }): FullNotesView`

`category: 'knowledge' | 'notice' | 'gossip'`，`mode: 'summary' | 'detail'`。

| 方法 | 说明 |
| --- | --- |
| `el` / `scroller` / `stageEl` | 根节点 / 内部滚动容器 / 页面容器 |
| `switchCategory(cat)` | 切换页签，内容淡入，返回 timeline |
| `settleCategory(cat)` | 直接切换页签（保留当前 mode） |
| `switchMode(mode)` | 概要 / 详细切换，返回 timeline |
| `settleMode(mode)` | 直接切换 |
| `scrollToAnchor(name, duration=0.8)` | 在内部滚动容器里滚到 `[data-anchor=name]`，返回 timeline |
| `settleScrollToAnchor(name)` | 直接滚动 |
| `scrollToSupplement(duration=0.9)` | 确保切到“知识 · 详细”，再滚到课堂补充笔记 |
| `settleScrollToSupplement()` | 直接完成 |
| `settle(category?, mode?)` | 同时设置分类与模式（预览用） |
| `activeCategory()` / `activeMode()` | 查询当前状态 |

知识详情使用 `note_knowledge.md`（全文，含 15 条脚注），并在 H1 后插入“本课主线”卡；
其选中锚点 `ask-sel-start/end` 专供提问视图划词。完整笔记底部有 `supplement` 区块
（3 条 `supplements.json` 真实补充：方法 / 反例正例 / 前序课联系）。

### `createAsk(opts: { root: HTMLElement }): AskView`

| 方法 | 说明 |
| --- | --- |
| `el` | 浮层根节点（append 到 root） |
| `selectRange(start='ask-sel-start', end='ask-sel-end')` | 按锚点包裹文本高亮，返回 timeline |
| `settleSelectRange(...)` | 直接高亮 |
| `showSelectionMenu()` / `settleShowSelectionMenu()` | 显示“提问（快速）/ 提问（深度）”两个按钮 |
| `hoverMenuAction('instant'\|'research')` / `settleHoverMenuAction(...)` | 虚拟鼠标悬停高亮（配合 cursor.moveToEl） |
| `clearMenuHover()` | 取消悬停高亮 |
| `openAskCard(mode?)` / `settleOpenAskCard(mode?)` | 显示提问卡（引用原文 + 输入框）；`mode` 由点哪个按钮决定 |
| `typeQuestion(text)` / `settleTypeQuestion(text)` | 打字机输入 |
| `openModeMenu()` / `settleOpenModeMenu()` | 卡片内模式下拉（保留能力，主流程不需要） |
| `pickMode('instant' \| 'research')` / `settlePickMode(...)` | 切换模式（与下拉配套） |
| `send()` / `settleSend()` | 发送：提问卡收起，回答卡默认折叠并出现“展开回答” |
| `expandAnswer()` / `settleExpandAnswer()` | 展开回答（等价于 `streamAnswer`） |
| `streamAnswer()` / `settleStreamAnswer()` | 展开并流式出现（逐字 + 分块 + 来源） |
| `getSelectedText()` / `getQuestion()` / `getMode()` | 状态读取 |
| `selectionStart` / `selectionEnd` | 起止元素（不常用；`data-anchor` 已足够） |

回答卡里的“快速 / 深度”两张说明卡各带一条真实示例（引用 + 问题 + 回答摘要），
优先读 `public/assets/content/demo-class/qa-real.json`（recorder 产出，instant + research
两条）；文件不存在时用 `qa-substitute-teaching-...jsonl` 回落。

## Anchors

| anchor | 位置 |
| --- | --- |
| `seg-1` … `seg-5` | 分段列表项（第 2 段 = `seg-2`，openSegment(2)） |
| `cat-knowledge` `cat-notice` `cat-gossip` | 完整笔记分类页签 |
| `mode-summary` `mode-detail` | 概要 / 详细分段控件 |
| `supplement` | 课堂补充笔记区块 |
| `ask-sel-start` / `ask-sel-end` | “本课主线”卡里的选区起止（完整笔记 · 知识 · 详细） |
| `sel-menu-ask` | “提问（快速）”按钮（instant 别名） |
| `sel-menu-ask-instant` | “提问（快速）”按钮内部的精确点击点 |
| `sel-menu-ask-research` | “提问（深度）”按钮 |
| `ask-input` | 提问输入框 |
| `ask-mode` | 卡片内模式下拉触发器（保留） |
| `ask-mode-instant` / `ask-mode-research` | 模式下拉的两个选项（保留） |
| `ask-send` | 发送按钮 |
| `ask-expand` | 回答折叠时的“展开回答”按钮 |

## 推荐编排

### 分段笔记

```ts
const seg = createSegNotes();
ui.append(seg.el);
seg.settleListEnter();
await cursor.moveToEl(seg.el.querySelector('[data-anchor="seg-2"]')!);
await cursor.click();
ctx.tl.add(seg.openSegment(2));
await ctx.tl.play();
// 讲完这段后：
await cursor.click(); // 或点第 3 段状态
await seg.publishSegment(3).play();
```

### 完整笔记 + 补充

```ts
const full = createFullNotes();
ui.append(full.el);
full.settle('knowledge', 'detail');

await cursor.clickEl(full.el.querySelector('[data-anchor="cat-notice"]')!);
await full.switchCategory('notice').play();
await full.switchCategory('knowledge').play();
await full.switchMode('summary').play();
await full.switchMode('detail').play();
// 先滚到补充笔记，再把鼠标移过去（元素可能在滚动容器视野外）
await full.scrollToSupplement(1.0).play();
await cursor.moveToEl(full.el.querySelector('[data-anchor="supplement"]')!, 'top');
```

### 划词提问

```ts
const full = createFullNotes();
ui.append(full.el);
full.settle('knowledge', 'detail');

const ask = createAsk({ root: full.el });
await cursor.dragSelect(
  ask.selectionStart ?? full.el.querySelector('[data-anchor="ask-sel-start"]')!,
  ask.selectionEnd ?? full.el.querySelector('[data-anchor="ask-sel-end"]')!,
  { duration: 0.55 },
);
await ask.selectRange().play();
await ask.showSelectionMenu().play();
// 虚拟鼠标依次悬停两个按钮，再点“提问（快速）”
await cursor.moveToEl(full.el.querySelector('[data-anchor="sel-menu-ask-instant"]')!);
await ask.hoverMenuAction('instant').play();
await cursor.moveToEl(full.el.querySelector('[data-anchor="sel-menu-ask-research"]')!);
await ask.hoverMenuAction('research').play();
await cursor.clickEl(full.el.querySelector('[data-anchor="sel-menu-ask"]')!);
await ask.openAskCard('instant').play();
await ask.typeQuestion('什么是提问功能？').play();
await ask.send().play();
// 回答卡默认折叠；点“展开回答”后流式展开
await cursor.clickEl(full.el.querySelector('[data-anchor="ask-expand"]')!);
await ask.expandAnswer().play();
```

> 深度提问：点 `sel-menu-ask-research`，然后 `openAskCard('research')`。

> 注意：`createAsk` 依赖完整笔记“知识 · 详细”页中的 `ask-sel-*` 锚点；切分类后请先
> `full.settle('knowledge', 'detail')`。问答卡的位置按选区实时计算，拖拽选区后再调
> `openAskCard()`。

## 预览

`/dev/ui.html?view=<name>&state=<state>`：

- `notes-seg`：`start` `list` `open` `published` `generating`
- `notes-full`：`start` `knowledge-detail` `summary` `notice` `notice-detail` `gossip`
  `gossip-detail` `supplement`
- `notes-ask`：`start` `selected` `hover` `card` `typed` `answer-collapsed` `mode-menu`
  `answer` `answer-instant` `answer-research`

预览器支持 `window.__ui.seek(0..1)` 定格 timeline；截图存 `docs/shots/ui-notes/`。
