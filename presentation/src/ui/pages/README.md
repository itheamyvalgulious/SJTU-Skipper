# `src/ui/pages/` — 封面 / 需求大字页 / 老师 PPT / Manim / STT / 复习文稿 / Thanks

ui-pages worker 的产出。所有视图都是原生 DOM（无框架）+ GSAP；样式按页分散在
各自目录，类名统一 `pg-` 前缀，只使用 `ui/styles/tokens.css` 的变量。

## 0. 时间线约定（**编排 worker 必读**）

每个动画工厂返回的 `gsap.core.Timeline` 都是本目录的 `pageTimeline()`（见 `anim.ts`）：
它**不会自己播放**，但和 `gsap.timeline({ paused: true })` 有两个重要区别：

1. 它**不是 paused**，只是先挂在一个“永远暂停的停车位”上。原因是 GSAP 实测行为：
   父时间线**不会推进**挂在它下面的 paused 子时间线，而且父时间线首次渲染时会
   把 paused 子时间线当成 0 长度——`parent.add(child); parent.play()` 会让动画完全不播。
2. 直接 `tl.play()` / `tl.restart()` / `tl.resume()` 也能工作（会自动从停车位脱钩）。

组合方式（任选其一，两者都验证过）：

```ts
import { attachTimeline } from '@/ui/timeline-utils';

const view = createNeedPage();
// A) 直接 add（内部已处理暂停语义）
ctx.tl.raw.add(view.reveal(0));
// B) 用项目统一的 attachTimeline（会解除 child 的 paused —— 对本目录时间线是 no-op）
attachTimeline(ctx.tl.raw, view.reveal(1), '+=0.4');
await ctx.tl.play();

// 或者单独播放：await view.reveal(0).play();
// 注意返回的是 thenable（gsap timeline），只有真正播完它才会 resolve，别在没 play 时 await。
```

`settleXxx()` 一律是**同步幂等**的完成态，供导演的“后退 / 跳转 / 快进”收尾。

## 1. 尺寸与挂载方式

界面内页面（intro / need / cycle / manim / review / thanks）**挂在应用壳中间内容区**：

```
createShell({ browserChrome: true, layout: 'center-only' })   // 主用
shell.openTab('完整笔记', { wide: true, closable: false })      // wide 取消 1280 限宽
shell.mountPage('完整笔记', view.el)
```

| 布局 | 中间主区 | 页面根节点（绝对定位填满 + 自带宽 40/48/72 内边距） |
| --- | --- | --- |
| `center-only` + 浏览器外框（主用） | 1868 × 736 | 内容区 **1772 × 624** |
| `center+right` + 浏览器外框 | 1480 × 736 | 内容区 1384 × 624 |
| `all` | 1160 × 852 | 内容区 1064 × 740（容器查询退化为单列） |

页面根节点都是 `position: absolute; inset: 0; padding: 40px 48px 72px; overflow: hidden`，
**不依赖** `.sk-page__inner` 的自适应高度与 1280px 限宽（那条路会把页面压成居中卡片）。
窄容器用 CSS 容器查询降级：`@container (max-width: 1600px)` 收字号，
`@container (max-width: 1320px)` 变单列。

完整 1920×1080 页面：`cover`、`teacher-slide`（+ canvas 版）、`stt`（压在 3D 场景上的玻璃卡）。

## 2. 文件与导出

| 文件 | 导出 | 说明 |
| --- | --- | --- |
| `content.ts` | 全部文案与数字 | 改演示内容只改这里（含使用数据常量 `USAGE`，供地球步骤复用） |
| `anim.ts` | `pageTimeline()` `EASE` `hide/show/staggerUp/riseIn/countUp/writeCount` `charSpans` | 共用动画工具 |
| `dom.ts` | `h/add/html/iconEl/assetUrl` | 共用 DOM 工具（图标复用 `ui/shell/icons`；`assetUrl` 前缀 `BASE_URL`） |
| `cover.ts` | `createCover()` | 封面 |
| `intro.ts` | `createIntroPage()` | 需求一：SJTU-Skipper 是什么 |
| `need.ts` | `createNeedPage()` | 需求二：世界需要一个 SJTU-Skipper |
| `cycle.ts` | `createCyclePage()` | 需求三：良性循环 |
| `note-page.ts` | `createNotePage(opts)` | 三页共用的“笔记页”外壳（左 zone 文字 / 右 zone 视觉） |
| `teacher-slide.ts` | `createTeacherSlide()` / `drawTeacherSlideToCanvas(canvas, p)` | 老师的 PPT（DOM + Canvas 两版同坐标） |
| `manim.ts` | `createManimPage()` | Manim 视频页 |
| `stt.ts` | `createSttPage({ theme })` | 本地算力 / STT 玻璃卡片（dark 默认 / light 备用） |
| `review-doc.ts` | `createReviewDoc()` | 学期总复习文稿（阅读器 + 目录） |
| `thanks.ts` | `createThanks()` | Thanks |
| `index.ts` | 以上全部 re-export | `import { createCover } from '../ui/pages'` |

### 页码

三页的 `.pg-note__foot`（`01 — 03`）**绝对定位在页面右下角**（`right: 48px; bottom: 4px`，
落在 72px 的底部安全留白里），正文再长也不会和它碰撞；`main` 只保留 8px 的底部内边距。

## 3. API 与建议的点击分段

`el` 是视图根节点。所有 `reveal(i)` 返回**从第 i-1 段到第 i 段**的时间线
（`settleReveal(i)` = 第 0..i 段全部完成的完成态）。

### 封面 `createCover()`
| 方法 | 说明 |
| --- | --- |
| `intro()` / `settleIntro()` | 网格 + 光晕 + 航线绘制 + 标题擦除进场（航线走文字下方空档） |
| `exit()` / `settleExit()` | 文字上浮淡出 → 整页淡出（自然过渡到浏览器界面） |

### 导言页 `createIntroPage()`
| 段 | 内容 |
| --- | --- |
| `reveal(0)` | 头部（徽章 / 标题逐字 / 引言 / 分隔线 / 页码）+ 两条否定（划线画出） |
| `reveal(1)` | 右栏 Skipper 释义卡（①船长 ②队长 ③skip+-er）+ 点睛句「跳过课堂，直接吸收知识。」 |

### 需求页 `createNeedPage()`
| 段 | 内容 |
| --- | --- |
| `reveal(0)` | 头部 + 120 分钟堆叠条（96px 高、逐段生长、标注全部在条外）+ 密度括号（两个括号的标注是容器级一行、左右两端对齐，不会被 15% 的窄括号裁切） |
| `reveal(1)` | 右栏三张「学生心声」卡（引语 37px）+ 结论行（2 小时 ≈ 18 分钟） |

### 循环页 `createCyclePage()`
| 段 | 内容 |
| --- | --- |
| `reveal(0)` | 头部 + 三条主张 + `50%` 关键数字 + 循环图底盘（虚线圈 + 中心箭头） |
| `reveal(1)` | 四节点卡（220×74，标题 28px / 副标 21px）+ 弧光 + 沿环流动的 4 个光点：先加速（越转越快），随后持续匀速旋转（`repeat: -1`，直径 560 的环） |

### 老师的 PPT `createTeacherSlide()`
| 方法 | 说明 |
| --- | --- |
| `enter()` / `settle()` | 深蓝细条 → 眉标 → 标题 → 细线 → 三栏内容（错落）→ 页脚 |
| `exit()` / `settleExit()` | 整页淡出 |
| `drawTeacherSlideToCanvas(canvas, revealProgress)` | Canvas2D 画同一张（坐标系统一 1920×1080，进度 0..1 逐级揭示），用于 3D 幕布远景贴图 |

### Manim 视频页 `createManimPage()`
| 方法 | 说明 |
| --- | --- |
| `reveal(0)` / `settleReveal(0)` | idle：已发布讲义卡片 + 流程提示条 |
| `generate()` | 点击「生成精简视频」后的完整动画：按钮 busy → 生成中面板（已用秒数、渲染进度、8 行日志依次出现并滚动）→ 约 3.8 s 后切预览并自动无声播放 |
| `settleGenerate()` | 预览完成态 |
| `reveal(1)` / `settleReveal(1)` | 直接落到预览 |
| `selectLecture(id)` / `settleSelectLecture(id)` | 切换讲义（`class:93330` 复分析 / `class:93331` δ 函数） |
| `selectClip(id)` / `settleSelectClip(id)` / `nextClip()` | 切换高光片段（自动播放） |
| `playClip()` / `pauseClip()` | 手动控制无声播放 |

- 锚点：`data-anchor="manim-generate"`（主按钮）、`"manim-refresh"`、`"manim-lecture"`（讲义选择器）。
- 预览态把头部压成一行、少留底部空白：播放器 **1049 × 590**（16:9，在 624 高的内容区里已是最大），
  右栏 560px 放课程切换胶囊（短名 + 30px 内边距）+ **竖排片段列表**（缩略图 150×84 在左、标题/时间在右）
  + 徽章；片段结束自动切下一个（同一讲义内循环）。
- 视频：8 个 6–10 s 高光片段（H.264 / yuv420p / faststart / 去音轨，136–274 KB）在
  `public/assets/video/clips/`；片段元数据在 `content.ts` 的 `MANIM_CLIPS`；
  联系表（每 5 s 一帧的拼图）留在 `docs/manim-contact/`。

### 本地算力 / STT `createSttPage({ theme: 'dark' | 'light' })`
| 段 | 内容 |
| --- | --- |
| `reveal(0)` | 头部 + 四个关键数字（countUp：37.09 s / 1620.14 s / 43.69× / 20.7 GiB）+ 三组条件对比表 |
| `reveal(1)` | 两张 GPU 卡（RTX 4080 SUPER 43.69×、GTX 1650 实时 2 倍）+ 实时倍率条（含「1× 实时」参照线）+ 结论与显存口径脚注 |

### 学期总复习文稿 `createReviewDoc()`
| 方法 | 说明 |
| --- | --- |
| `reveal(0)` / `settleReveal()` | 显示文稿（滚动到顶、进度条归零、目录高亮复位） |
| `slowScroll(duration = 42)` / `settleScroll()` | 匀速缓慢滚动到底（可被快进）；`maxScroll` 可读 |

- 内容：`public/assets/content/review-section.md`（学期复习总纲 **3.6–3.7 节**节选，30 行，
  来源 `data/agent/users/1/courses/98447/phases/semester/note_semester_review.md`，全文只读）。
  通过 `?raw` 直接 import（相对路径指向 public），**改内容只改这一个文件**（已验证 build 里可解析）。
- Markdown/KaTeX 复用 `ui/notes/markdown.ts` 的 `renderMarkdown`；本页做
  「定理 / 证 / 例」分块（左侧色条 + 胶囊标签）+ 右栏目录（随滚动高亮）+ 正文 30px。
- 全文约 2300 px（约 3.7 屏，视口 447 px），慢滚 42 s；演讲中点击可快进到底。

### Thanks `createThanks()`
`enter()` / `settleEnter()`（logo + 大字渐变 Thanks + 细线 + 副标题 + 成员）、`exit()` / `settleExit()`。

## 4. 预览与截图

预览台已注册（`dev/ui-previews/ui-pages.ts`）——界面内页面**在真实应用壳里**预览：

```bash
cd presentation && bun run dev
/dev/ui.html?worker=ui-pages&view=cover&play=1
/dev/ui.html?worker=ui-pages&view=intro&state=start|end
/dev/ui.html?worker=ui-pages&view=need&state=start|end
/dev/ui.html?worker=ui-pages&view=cycle&state=start|end
/dev/ui.html?worker=ui-pages&view=manim&state=idle|generating|preview      # play=1 走完整流程
/dev/ui.html?worker=ui-pages&view=review&state=start|mid|end
/dev/ui.html?worker=ui-pages&view=thanks&state=end
/dev/ui.html?worker=ui-pages&view=teacher&state=end
/dev/ui.html?worker=ui-pages&view=teacher-canvas&state=end
/dev/ui.html?worker=ui-pages&view=stt&state=end[&theme=light]
# 布局可用 URL 覆盖：&layout=center-only（默认）或 &layout=center%2Bright
```

截图脚本（Playwright，1920×1080，检查 console 无报错）：

```bash
python3 scripts/ui-pages-shots.py            # 全部 → docs/shots/ui-pages/*.png
python3 scripts/ui-pages-shots.py cover need # 指定
```

## 5. 注意事项 / 遗留

- 不要改 `src/core/**`、`src/main.ts`、`src/steps/**`、`src/world/**`、
  `src/ui/styles|shell|course|notes/**`、`package.json`；本目录只读依赖它们。
- 封面/thanks 的渐变大字**不要逐字拆 span**：`background-clip: text` 会因每个字符
  独立合成层而失效（实测只剩透明）。封面标题改用 `clip-path` 擦除进场。
- SVG 上做旋转/缩放一律用 GSAP 的 `svgOrigin`（`transformOrigin` 在 SVG 上会被换算错，
  实测循环图的光点被甩到环外）。
- 资源 URL 一律走 `assetUrl()`（`import.meta.env.BASE_URL` 前缀），dev（`/dev/ui.html`）
  与 build（base `./`）两种情况下都能取到 `public/assets/...`。
- 文案里的数字如需改动，请同步 `content.ts` 的注释来源（`docs/content.md` 有出处）。
- 老师 PPT 的「不是一条更正确的路」是把原话“不是相比传统课堂更正确的路”压缩到
  单行标题，正文保留原意，未改信息。
- STT 表格里 `21,234 MiB` 与 `20.7 GiB` 是同一数字的不同单位（原文如此）。
- `center+right` 布局（内容宽 1384）下：循环页省略脚注一句、字号略收；
  `all` 布局（1064）下三页退化为单列。
