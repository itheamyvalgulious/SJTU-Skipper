# fx-particles — 教室粒子化 → 冰蓝发光标题（深空 3D 场景）

`world/fx-particles` 把整个教室（课桌、笔记本、学生、讲台、幕布、墙面）作为**正在转化为半透明淡蓝线框的 3D 世界本体**：稀疏粒子从线框表面逐点原地浮出、轻轻挣脱，成股漩涡飞散后汇聚拼成**悬浮在深空中的冰蓝发光标题**。全部运动在 GPU 顶点着色器里完成：**一次 instanced draw call**，每帧 CPU 只更新少量 uniform。默认 28,000 颗（steps-3d 推荐 24,000–30,000）。

视觉要点（第五轮升级：淡蓝线框世界 → 稀疏星尘原地析出 → 深空凝聚冰蓝标题）：
- **加权主体采样**：`sampleObject3D` 默认 `weighting: "subject"`——跳过 godRays / lightPools / sunPatch / screenSpill / 接触阴影 / sky / corridor / windowGlass 等特效与背景网格；对面积做 0.62 次幂压缩（抬升小物件、压低大墙），再按 `mesh.name` 给人物/笔记本/屏幕/讲台/白板 2.0–2.8×、课桌/椅子 1.7×，墙体/天花/地板压低到 0.08×。p=0 附近的点云本身就能看清课桌排、学生、讲台与幕布。
- **三阶段时间线**（`setProgress(p)`）：
  - `p 0.00 → 0.22` **原地析出**：每颗粒子按确定性 scatter 延迟 `iDelay ∈ [0,1]`（14cm/4.8cm 体素颗粒 + 轻微四周向中心波前）在线框本体表面逐点浮现，保持清澈的淡蓝发光星尘色（96% 冰蓝光晕），带轻微上浮/外弹后轻轻挣脱；起步点径收细到 0.46× 保持颗粒分明；
  - `p 0.22 → 0.58` **漩涡飞散**：粒子成股旋转脱离教室几何体（chaos 点由源位置经同手性旋转+径向扩张得到），颜色过渡为冰蓝 `#E2F3FF / #66B8FF / #2E8BFF`，深空背景、少量视差星尘、网格地平线与双环在 `p 0.12 → 0.56` 渐显；
  - `p 0.58 → 1.00` **凝聚成形**：汇聚成 0.42m 真实 3D 厚度、冰蓝自发光的标题立体字，保持高斯亮核 + 淡蓝光晕 + 缓慢呼吸；28k 下点径/亮度已重新配平（终态 `size≈0.088`、`minSize≈0.0032`、`maxSize≈0.020`、终态光晕增益 1.10、核心亮度 ×1.18），大屏依然饱满通透。
- **与教室线框交接**：教室调用 `classroom.setWireframeTransition(w)`（`0` = 纯净实体，`0.25` = 线框峰值，`0.85` = 完全淡隐）；不再有 `discard` 体素溶解着色器。
- **近景淡出放宽**：`uNearStart / uNearEnd` 默认 `0.25 / 0.85 m`（旧版 1.0 / 2.6 会吃掉眼前 1–2.5m 的学生和课桌），只防止镜头 25cm 内的巨型粒子挡屏。

此前轮次的视觉要点（冰蓝发光 + 深空）：
- **发光字**：每颗粒子 = 高斯亮核 + 宽幅淡蓝光晕，加法混合叠加出光学辉光（不依赖 Bloom 后处理）；核心冰蓝白 `#E2F3FF`、边缘 `#B8E0FF`、光晕 `#66B8FF → #2E8BFF`；光晕只在标题凝结后期绽放（混沌阶段保持锐利光尘）。
- **真实 3D 厚度**：标题有 0.42m 纵深——72% 的粒子是贴近平面的亮核层，28% 是更靠后、更大更暗的背光层；整块标题还会缓慢 3D 摇摆（yaw/pitch 正弦），镜头微动时能感到体积。
- **科幻深空**：屏幕空间深海军蓝径向背景（`#030814` 边缘 → `#0A1D3A` 中心，含抖动防色带）、三层视差星尘（远景微星 / 中景缓慢流动尘埃 / 近景虚化大颗光斑）、极淡透视网格地平线、两圈 0.09–0.14 透明度的冰蓝能量环——全部随粒子汇聚渐显。

调试页：`http://127.0.0.1:5180/dev/particles.html`（进度滑条 + 播放按钮 3.5s + 教室开关）

---

## 1. API

```ts
import { createParticleMorph, prepareTitleFont, sampleObject3D } from "@/world/fx-particles";

// 0) 等粗体 CJK 字重（900）解码完再光栅化标题（缺了这一步字形可能先按回退字体成形）
await prepareTitleFont(undefined, 900, "核心功能");

// 1) 从教室场景采样世界坐标点（支持 Mesh / InstancedMesh / SkinnedMesh）
//    默认 subject 加权：课桌/人物/讲台/幕布多、墙面/天花/地板少，并自动跳过特效片
const samples = sampleObject3D(classroomRoot, 28_000, { seed: 7 });
// → { positions: Float32Array, colors: Float32Array }

// 2) 建粒子系统
const morph = createParticleMorph({
  count: 28_000,          // 默认 28000，硬上限 maxParticles=120000
  source: samples,        // 世界坐标 + 颜色
  text: "核心功能",
  camera,                 // 文字目标存在相机空间 → 相机运动时标题始终正对镜头
});
scene.add(morph.object3D);

morph.setProgress(p);     // 0 = 源位置（原地浮出），0.22–0.58 = 漩涡飞散，1 = 标题成形
morph.setOpacity(1);      // 粒子自负责浮出淡入；交接映射见 §3
morph.update(dt, t);      // 每帧
morph.dispose();
```

### `ParticleMorphOptions`

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `count` | `28000` | 粒子数，最终上限 `maxParticles`（120k）与源点数 |
| `source` | 必填 | `{ positions, colors? }`，世界坐标采样点 |
| `text` | 必填 | 标题文字，粗体 CJK 字体栈渲染后按像素采样 |
| `font` | `DEFAULT_FONT_STACK` | `"HarmonyOS Sans SC","PingFang SC","Microsoft YaHei","Noto Sans CJK SC",sans-serif` |
| `fontWeight` | `900` | 字形光栅字重（本机命中 Noto Sans CJK Black）；字体迟到时自动重采样一次 |
| `camera` | 必填 | 目标文字放在相机前方 `distance` 处、占视口宽度 `textWidthFraction` |
| `distance` | 自动 `clamp(源包围半径×1.15, 6, 24)` | 文字平面到相机距离（米） |
| `textWidthFraction` | `0.6` | 标题占视口宽度的比例 |
| `textFraction` | `0.8` | 分给字形的粒子比例，其余变星尘/细网格 |
| `chaosSpread` | `1.05` | 混沌云半径 / 源包围半径 |
| `size` / `minSize` / `maxSize` | `0.088` / `0.0032` / `0.020` | 粒子直径（NDC 高度单位·米，与分辨率无关）；28k 配平值；起步阶段再乘以 0.46× 收细，`maxSize` 只作用于标题距离，近景会按景深式锥度缩小并淡出 |
| `trailGate` | `0.55` | 屏幕速度阈值，超过后才有短暂拖尾 |
| `glow` | `['#66B8FF', '#2E8BFF']` | 光晕配色 [内圈, 外圈]；外圈同时用于背光层 |
| `textDepth` | `0.42` | 标题物理厚度（米）：亮核层 ±0.08m、背光层 −0.19..−0.42m |
| `space` | `true` | 深空场景层开关，或 `{ backdrop, stars, dust, bokeh, grid, rings }` 细调（默认 2400/700/48 颗） |
| `tint` | `["#E2F3FF", "#B8E0FF"]` | 标题字亮核 / 轮廓冰蓝白（再向 `#DDF0FF` 冷却） |
| `nearStart` / `nearEnd` | `0.25` / `0.85` | 近景淡出区间（米），只裁剪贴到镜头的粒子 |

### `ParticleMorph`

```ts
interface ParticleMorph {
  object3D: THREE.Object3D;
  setProgress(p: number): void;   // 0..1
  setOpacity(v: number): void;    // 0..1，默认 1
  update(dt: number, t: number): void;
  dispose(): void;
  readonly particleCount: number;
  readonly textParticleCount: number;
}
```

### 其它导出

- `prepareTitleFont(fontStack?, weight?, sample?)`：等 `document.fonts.load` 完成（建议在过渡开始前 await 一次）。
- `renderTextMask(text, opts?)`：返回 `{ canvas, metrics, ink, edge, pixelCount, edgeCount }`，用于把字形掩膜导出 PNG 自检（调试页 `__app.dumpTextMask()` → `docs/shots/world-fx/textmask.png`）。

### `sampleObject3D(root, n, opts?)`

- 遍历可见对象，只取 `isMesh`（含 InstancedMesh / SkinnedMesh）。
- **默认加权（`weighting: "subject"`）**：
  - 跳过加色/乘色/近零透明特效网格（godRays、lightPools、sunPatch、screenSpill、screenHalo、screenVignette、contact/figure shadows）与 `classroom_sky_*`、`classroom_corridor_*`、`windowGlass`；`skipEffects: false` 可关闭；
  - 每网格采样质量 `mass = area^areaExponent * keyWeight`，默认 `areaExponent = 0.62`（`weighting: "area"` 回到旧版纯面积、指数 1）；
  - 内置名称权重：`heroLaptop*/heroScreen/lecternScreen/*laptopBodies/*laptopScreens` 2.6×；`frontScreen*/whiteboards*/lectern/microphone/stageEdgeLine` 1.8×；人物（`figureBody/placeholderFigure/torso/head/legs`）1.7×；`classroom_desks/deskPanels/chairs` 1.55×；`classroom_walls/ceiling/floorBase` 0.10×、`frontScreenWall` 0.15×、`tiers/stage` 0.5×、门窗/楼板饰条 0.4×、灯具 0.9×；未命名网格按面积回退（>22m² 视为房间壳体 0.2×，其余 1.25×，dev 假教室因此也受益）；
  - 覆盖方式：`weights: { meshName: weight }`（精确名称）或 `weightFor(mesh, info) => weight`（返回 0 跳过该网格）。
- 颜色优先级：`material.color`（含材质数组 + geometry groups）→ 顶点色插值 → `instanceColor`；透明度会轻微压暗颜色。
- SkinnedMesh 用 `getVertexPosition()`（蒙皮姿态），无该 API 时退化为绑定姿态。
- 最坏情况：三角形 > 20 万/网格时按步长抽样建面积直方图。

## 2. 视觉实现（v2 冰蓝发光 + 深空 / v4 三阶段原地碎裂）

- **文字排版（不会裁字形）**：字号自适应（≤4096px 画布）→ `measureText().actualBoundingBoxLeft/Right/Ascent/Descent` 得到真实墨迹盒 → 画布 = 墨迹盒 + 15% padding，`textBaseline='alphabetic'` 按实测 ascent 落笔，`textAlign='left'` 从 `pad + left` 起画。自检图 `docs/shots/world-fx/textmask.png`（四字完整、左右上下 margin 一致）。
- **采样 = 蓝噪声**：把墨迹盒切成格子（格距由 `面积/目标数` 决定），每格**随机取一个格内墨迹像素**（不是纯随机撒点）→ 均匀无结块；字形**轮廓单独采样**（默认 42% 的粒子给边缘，格距更小），所以远看轮廓锐利、近看是颗粒。
- **颜色**：核心冰蓝白（调用方 `tint[0]` 再向 `#DDF0FF` 冷却 50%，±12% 亮度抖动），轮廓粒子更蓝 + 1.12× 尺寸；光晕色 `#66B8FF → #2E8BFF`，背光层用外圈色。
- **三阶段时间线与发光曲线**：
  - 顶点着色器用每粒子空间延迟 `d = iDelay ∈ [0,1]`：JS 端复刻教室溶解场 `order = (1 - clamp(‖(x-cx)/Rx,(y-cy)/Ry,(z-cz)/Rz‖/1.35))·0.68 + cdGrain(x,y,z)·0.32`（`R = 包围盒半跨度 × (1.08, 1.28, 1.045)`），取 `d = invSmoothstep(min(1, order/1.02))`，无随机抖动（同体素粒子同拍出现）：
    - 浮出：`emergeStart = 0.005 + 0.120d`，`emerge = smoothstep(emergeStart, emergeStart + 0.028, p)`（在 `uDissolve = smoothstep(0.005, 0.125, p)` 下与对应网格体素 discard 同一时刻浮出；`p=0` 时 alpha=0）；
    - 原地剥离微动：`detach = smoothstep(emergeStart + 0.012, emergeStart + 0.045, p)`，仅 2–4cm 的向外 pop + 上浮，保持贴在 `iSrc`；
    - 飞散：`g1 = smoothstep(0.105 + 0.048d, 0.535, p)`（`iSrc → iChaos`，同手性 0.85rad 旋转 + 径向扩张 0.80–1.35× 的 chaos 点，成股飞散）；
    - 凝聚：`g2 = smoothstep(0.500 + 0.050d, 0.985, p)`（`iChaos → tgt` 相机空间标题）。
  - 颜色：`colorMix = smoothstep(0.14, 0.52, p)`；起步阶段 `coolSource = mix(iSrcColor, (0.88,0.94,1.0), 0.10+0.08·iGlow)`，`sourceLift = mix(0.40, 1.0, smoothstep(0.12, 0.50, p))`，`sourceEnergy = mix(0.68, 1.0, smoothstep(0.10, 0.42, p))`，粒子外壳 `vHalo` 在起步阶段也用采样色，避免点云整体偏蓝；`p≈0.52` 后过渡到冰蓝核心 `iTint` 与蓝色光晕 `iHalo`。
  - 光晕：片元 `a = gauss(r,4.6)·0.92 + gauss(r,1.3)·0.42·uGlowGain`，`uGlowGain = 0.30·smoothstep(p,0.16,0.46) + 0.70·smoothstep(p,0.58,0.96)`（碎裂阶段保持锐利实体色，飞散期微晕，凝聚期全亮）。
- **3D 体积**：72% 粒子在标题平面前后 ±0.08m（亮核），28% 在 −0.19..−0.42m（更大 1.7–2.6×、更暗的背光层）；整块标题按 `yaw=0.095+sin(t·0.16)·0.05`、`pitch=sin(t·0.12)·0.022` 缓慢摇摆，并叠加 1.8cm 的上下浮动。
- **深空场景**（全部随 `reveal = smoothstep(p, 0.08, 0.52)` 渐显，在飞散期 `p=0.55` 前全部就位）：
  - 背景：屏幕空间径向渐变 + 单 hash 星云 + 8bit 抖动（防色带），`uEdge #030814 → uCore #0A1D3A`；
  - 星尘三层：远景 2400 颗（跟随相机 100%，无视差）、中景 700 颗（跟随 90%）、近景 48 颗虚化光斑（跟随 80%，0.014–0.046 NDC 直径）——不同跟随系数产生视差；
  - 网格地平线：170m 平面、1m/10m 双级细线，按 `exp(-0.16d)`/`exp(-0.105d)` 淡出，峰值 alpha ≈0.16；
  - 能量环：4.3m / 6.6m 两圈相机对齐圆环，虚线微调（26/40 段），强度 0.14 / 0.09。
- **多余粒子**：变成标题周围缓慢漂浮的稀疏星尘 / 细网格（28% 对齐到 0.046 格距的小网格，其余随机），分布在文字平面 ±0.06d 与更远/更近的深度层。
- **运动 = 成股信息流**：源点 → 混沌点（围绕源中心的**涡旋分布**）→ 相机空间文字点；两段 smoothstep 混合。流场采样值只依赖空间坐标（每粒子种子偏移仅 0.35），因此**相邻粒子速度一致**，中间态读作连贯漩涡而不是各自乱飞；另叠加围绕源中心的缓速旋转位移。
- **景深式近景处理**：粒子在屏幕上永远不会变大——超过 `maxSize` 截断（近景 `capTaper` 0.42→1.0 只压贴脸粒子，起步/标题阶段 `phaseScale = 1.0`，飞散期 0.74），且 `-mv.z < 0.25~0.85m` 才 alpha 渐隐（仅防 25cm 内巨型粒子挡屏，不再吃掉 1–2.5m 的课桌和学生）。
- **拖尾**：仅当屏幕速度超过 `trailGate`（默认 0.55）才出现，最长 2.4×，速度慢时就是干净的点。
- **形态**：字形粒子 97.5% 圆点 / 2% 小方块 / 0.5% 短线段；星尘 88% / 9% / 3%，且方块与线段尺寸更小（iScale 0.4–0.9）。`添加混合 + depthWrite=false + toneMapped=false`，颜色自带 `#include <colorspace_fragment>`。
- **呼吸抖动**：成形后 2~7mm 的正弦抖动（比初版减半）+ 缓慢闪烁（GPU 时间驱动）。
- 粒子直径用 NDC（视口高度比例）表达 → **与分辨率无关**，无需 renderer 尺寸注入。

## 3. 与教室的交接（推荐做法）

1. 调 `sampleObject3D(classroom.object3D, N, { seed: 7 })`（可在过渡开始前一帧做，真实教室含人物约 100–120ms）。默认加权已突出课桌/人物/讲台/幕布。
2. 过渡期间 `morph.setOpacity(1)`（粒子的出现由 `emerge` 空间波负责，不要再乘一层全局 `progress/0.05`，否则起步波会被压暗）；`p = 0` 时所有粒子 alpha=0。
3. 教室本体的转化使用 **`classroom.setWireframeTransition(w)`**（半透明淡蓝线框，无 `discard` 着色器），按粒子进度 `p` 做压缩映射：
   ```ts
   function classroomTransitionValue(p: number): number {
     if (p <= 0) return 0;
     if (p < 0.06) return 0.25 * (p / 0.06);            // 实体 → 线框显现到峰值
     if (p < 0.30) return 0.25 + 0.6 * ((p - 0.06) / 0.24); // 线框随粒子析出渐隐到 0
     return 0.85;                                         // 完全淡隐，可隐藏教室
   }
   // 每帧：classroom.setWireframeTransition(classroomTransitionValue(p));
   // 教室可见性：classroom.object3D.visible = w < 0.85;（w>=0.85 时完全隐藏）
   ```
   - 线框材质内部再分段：`0–0.25` 不透明度升至峰值（结构≈0.21 / 家具≈0.33 / 人物电脑≈0.44），`0.25–0.85` 线性 smooth 渐隐，`>=0.85` 为 0；
   - `p >= 0.30` 后教室本体已隐藏，可同时把 `scene.fog = null` 让位给深空；`morph.setOpacity(1)` 保持全程有效（粒子由 `emerge` 空间波自淡入）。
4. 粒子阶段：`0–0.22` 原地析出、`0.22–0.58` 漩涡飞散、`0.58–1.00` 凝聚标题；`p >= 0.58` 深空层全部就位。
5. 推荐 3.5s 映射曲线（与 `dev/particles.ts` 一致）：
   ```ts
   function progressCurve(u: number): number {
     if (u < 0.30) return 0.22 * (1 - Math.pow(1 - u / 0.30, 1.5));          // 原地析出
     if (u < 0.62) {
       const t = (u - 0.30) / 0.32;
       return 0.22 + 0.36 * (t * t * (3 - 2 * t));                             // 漩涡飞散
     }
     const t = (u - 0.62) / 0.38;
     return 0.58 + 0.42 * (1 - Math.pow(1 - t, 2.1));                          // 凝聚成形
   }
   ```
6. 标题成形后可用 `setOpacity(1 - 离场进度)` 淡出，交给下一步。

> `p=0` 时粒子与教室采样点几何重合（`setProgress(0)` 不产生偏移），但 alpha=0；随 scatter 延迟在 `p 0–0.20` 原地逐点浮现并轻轻上浮挣脱，线框世界在 `p 0.06–0.30` 随粒子脱离优雅渐隐，两者同一世界本体、无缝咬合。

## 4. 性能（实测）

测试机：Intel UHD Graphics 630（核显，Mesa 26.1.6 + ANGLE/OpenGL），1920×1080，Chromium；数字为 `requestAnimationFrame` 间隔均值（120 帧滑窗，60k 粒子，steps-3d 参数）。

| 场景 | 帧时 | 备注 |
| --- | --- | --- |
| 60k 粒子（54k 在字上）+ 深空场景 + 假教室 | **16.7 – 19.7 ms（51–60 fps，vsync 受限）** | 第四轮稳态/滑窗 p=0/0.05/0.12/0.25/0.55/1.0：51–52 / 50.8–52 / 57–58 / 60 / 59–60 / 57.5–60 fps |
| 60k 粒子 + 深空场景（隐藏教室，真实源 p=0.08） | **16.7 ms（60 fps，同步测 GPU ≈5.1 ms）** | 粒子着色器本身不构成瓶颈；shatter 阶段跳过多余 trig/矩阵运算 |
| 真实教室 hallWide + 82 人物（`setDissolve`）**教室单独** p=0.08 | **≈22.7 ms（44 fps）** | 真实教室本体（72 人物 Skinning + discard）已接近 45fps 门槛 |
| 真实教室 + 粒子 **同屏** p=0.08 | **≈30.1 ms（33 fps）** | 教室 ≈22.7 ms + 粒子 ≈7 ms；瓶颈在教室本体（粒子单独 60fps）。若需过渡全程 ≥45fps，建议在 0.85s 溶解期临时降 pixelRatio / 简化人物 LOD（`world`/`classroom` 侧） |
| 真实教室 hallWide + 人物 60k p=0.25/0.55/1.0 | **16.7 ms（60 fps）** | 教室隐藏后纯粒子 |
| 每帧 CPU（`morph.update`） | **0.01 – 0.07 ms** | 只有少量 uniform 更新 + 相机矩阵同步 |
| `sampleObject3D(60000)` | 假教室 **23 – 39 ms**；真实教室 + 82 人物 **83 – 135 ms** | 一次性 |
| `createParticleMorph` | **105 – 125 ms**（四字标题 + 蓝噪声采样） | 一次性；建议在过渡开始前预建 |
| `createClassroom({shadows:false})` + `populate`（82 人物） | **约 0.9–1.0 s** | 一次性 |
| 120k 粒子上限 | 预算内可配（核显上建议 ≤80k，当前 60k） | 顶点工作量线性增长 |

分布：推荐总时长 3.5s，按 §3 的 `progressCurve`：前 26% 原地碎裂（p→0.16）、26–56% 漩涡飞散（p→0.55）、56–100% 凝聚成形（p→1）。

## 5. 文件

| 文件 | 说明 |
| --- | --- |
| `ParticleMorph.ts` | 粒子系统（顶点/片元着色器内联） |
| `sampleObject3D.ts` | 场景表面采样 |
| `textMask.ts` | 标题 → 点云（canvas 光栅 + 加权采样 + `mulberry32` 确定性 RNG） |
| `index.ts` | 导出 |
| `dev/particles.html` / `dev/particles.ts` | 独立调试页 |

## 6. 已知限制

- 渲染顺序依赖调用方：粒子使用 `AdditiveBlending + depthWrite=false`、`renderOrder=20`；起步阶段真实采样色已乘 `sourceLift·sourceEnergy`（约 0.20 线性系数）抑制加色叠白，但若背景教室仍以多层半透明材质淡出，亮部仍会被教室自身叠亮，请按 §3 使用 discard 溶解。
- 空间延迟按包围盒中心做椭圆径向归一化（默认系数对齐 `world/classroom` 的溶解场 `cdField`）；对非教室场景仍是「四周先、中心后 + 体素颗粒」的碎裂节奏，但不会与别的网格溶解场逐体素对齐（可改 `ParticleMorph` 内场参数或自行传 `weightFor` 不影响延迟）。
- 采样源点若少于 `count`，粒子数会被降到源点数并 `console.warn`。
- 文字采样用系统字体栈，缺字时退化为 tofu（演示机需安装 CJK 字体；本机与渲染机均有 Noto Sans CJK）。
