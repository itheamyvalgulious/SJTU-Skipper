# world/space — 太空中的地球 + 数据数字浮现

故事线的最后一段：镜头从教室快速拉远到太空，冷色地球出现，数据卡片带着细引线浮现在右侧。模块是**纯库**，不持有 renderer；相机由调用方传入、由 `flyIn()` 在动画期间驱动。

调试页：`http://127.0.0.1:5180/dev/space.html`（flyIn 拉远 / wide / 上海近景 / 重播计数 / 数字卡片开关 / 自转开关）

---

## 1. API

```ts
import { createSpace, createSpaceLabel } from "@/world/space";

const space = createSpace({
  camera,                 // 必填才能用 flyIn / applyPreset
  container: overlayEl,   // 数字卡片的 DOM 容器（默认 document.body）
  landDots: 60_000,       // 大陆点阵
  stars: 3_400,
});
scene.add(space.object3D);
await space.ready;                      // 等陆地掩膜加载 + 点阵生成

const label = space.createLabel(128, "已处理课次", { unit: "节" });
const tokens = space.createLabel(3.9, "累计 Token（约）", { unit: "亿", decimals: 1, screenOffset: { x: 290, y: 128 } });

await space.flyIn();                    // 上海近景 → wide 构图（默认 2.6s）
// 每帧：
space.update(dt, t);                    // 相机可由第 3 个参数覆盖
space.dispose();
```

### `createSpace(options)` → `Space`

| 字段 | 说明 |
| --- | --- |
| `object3D` | 包含地球 + 星空 + 大气 的 `Group`（放在场景原点） |
| `earth` | `EarthHandle`：`marker`（上海锚点）、`markerWorldPosition()`、`dotCount`、`setRotationSpeed()`、`ready`、`update`、`dispose` |
| `stars` | `Starfield`（`update(dt, t, camera?)`，会跟随相机做 1.5% 视差） |
| `cameraPresets` | `{ wide, close }`，均为 `{ position, target, quaternion, fov }` |
| `flyIn(fromPosition?, duration?)` | 从 `fromPosition`（默认 close 位姿）拉远到 wide；`update()` 逐帧推进，完成后 resolve；结束时自动 `show()` 已注册的卡片 |
| `applyPreset("wide" \| "close")` | 立即跳到预设位姿 |
| `addLabel(label)` / `createLabel(main, sub, opts)` | 注册卡片（`createLabel` 默认锚定上海光点、`dispose()` 时一并清理） |
| `update(dt, t, camera?)` | 地球、星空、动画、卡片全部更新 |
| `ready` / `flying` | 初始化 Promise / 是否在飞 |

### 预设构图（1920×1080，fov 40）

- **wide**：地球中心落在 NDC `(-0.36, -0.20)`（屏幕 ~32% × 而言 40% 高度处），直径 ≈ 55% 画面高度，**右侧与右上留白给数据卡片**；相机位于上海以东太平洋上空，因此上海（以及中国东岸）正对镜头、偏球面右侧。
- **close**：区域近景 — 相机高度 ≈0.30R（约 1900 km），从东海方向看向上海；画面里是中国东部海岸线 + 点阵大陆 + 上海脉冲光点，`fov 42`。
- `flyIn()` 用「方向 nlerp + 距离 easeOutQuart」的拉远轨迹（避免穿过地球），四元数 slerp、fov 42→40。

### 4 张卡片的推荐布局（调试页实测）

```ts
const X = 292;                                   // 相对上海光点的像素偏移
space.createLabel(24,  "完整笔记",      { unit: "节",   screenOffset: { x: X, y: -288 } });
space.createLabel(3.3, "累计 Token（约）", { unit: "亿",   decimals: 1, screenOffset: { x: X, y: -96 } });
space.createLabel(119, "分段笔记",      { unit: "段",   screenOffset: { x: X, y: 96 } });
space.createLabel(34.4,"课堂转写",      { unit: "小时", decimals: 1, screenOffset: { x: X, y: 288 } });
```

实测卡片可视盒（1920×1080 wide 构图）：`x 965..1205`，`y 270 / 462 / 654 / 846`（每张 234×165，192px 间距），整列落在画面右下 3/4 区域、与地球不重叠。

### `createSpaceLabel(main, sub, opts)` → `SpaceLabel`

DOM 叠加（**非** canvas 纹理）：大屏上数字绝对锐利。卡片屏幕尺寸恒定，锚点与引线跟随世界坐标。

| option | 默认 | 说明 |
| --- | --- | --- |
| `container` | `document.body` | 卡片插入的容器（会保证 `position: relative`） |
| `anchor` | — | `Object3D` 或世界坐标 `Vector3`，绘制细引线到该点（上海光点用 `space.earth.marker`） |
| `position` | = anchor | 卡片锚点的世界坐标 |
| `screenOffset` | `{ x: 128, y: -8 }` | 卡片相对投影点的像素偏移 |
| `side` | `right` | 卡片在锚点左侧/右侧 |
| `unit` / `decimals` | — | 数字后缀与小数位 |
| `duration` | `1.8` | countUp 时长 |
| `scale` | `1` | 卡片整体缩放（基准字号 21px） |
| `startHidden` / `autoCountUp` | `true` | 初始隐藏、首次 show 时开始滚动计数 |

方法：`show(delay?)` / `hide()` / `countUp(to?, duration?)` / `setValue(v)` / `setText(s)` / `update(dt, t, camera)` / `dispose()`。

样式：`.sk-space-label*` 类（`spaceLabel.ts` 内注入一次 CSS），唯一强调色 `#0B57D0`（渐变到 `#1A73E8`/`#4B8BF5`），数字 `#E8EBEE` tabular-nums，说明文字 `#9DAEC6`。字体栈 **CJK 优先**：`"HarmonyOS Sans SC","PingFang SC","Microsoft YaHei","Noto Sans CJK SC",…`，副标题字距 0.02em（无等宽/宽字距）。
> 卡片**不用 `backdrop-filter`**：1080p 下对 WebGL 画布的实时模糊在核显上开销明显（也让 headless 截图不稳定），改用不透明渐层 + 细边框，观感一致。

## 2. 地球的构成

| 层 | 实现 |
| --- | --- |
| 海洋球 | `SphereGeometry(1, 96, 64)` + 自定义 shader：昼夜明暗（`uLightDir`）、**30° 细经纬线**（更细：0.0005–0.0017 rad；更淡：0.05+0.10×day；朝边缘略亮 ×1.9→0.9）、菲涅尔边缘（rim `#6f97d8`），`uNight #070b13 / uDay #111f35` |
| 大陆点阵 | `landmask.png`（2048×1024 等距矩形掩膜）→ **Fibonacci 球面均匀候选** → 陆地像素保留，并对每个点加**切向随机抖动（0.45×局部间距）**打散点阵，避免经纬式摩尔纹；海岸线点不复制、只提高亮度（+0.30）与尺寸（×1.18）。instanced quad（NDC 尺寸，1.8–2.4px@wide，上限 0.010 NDC），颜色 `#dfe7f3 → #8fb3ff`，夜面压暗到 24%，缓慢闪烁 |
| 大气 | 两层 Fresnel 壳（FrontSide + 加法混合）：1.012R 紧致蓝边（`#6e9bff`）+ 1.18R 宽halo（`#2e5bd6`）；相机高度 < 0.55R 时自动淡出（近距离的 halo 会变成糊屏，故做高度衰减） |
| 上海光点 | 屏幕等尺寸 billboard（core 白芯 ≈7px + 柔光 + 两圈 0.30Hz 相位错开的脉冲环），加法混合、随地球自转一起走，被地球正确遮挡 |
| 星空 | 两层 `Points`（3.4k 稀疏 + 90 亮星，2.0/3.2px，冷白到浅蓝四种色温），缓慢自转 + 相机 1.5% 视差 |

方向约定：`lat/lon → (cos lat cos lon, sin lat, cos lat sin lon)`（本模块内部一致；lon 90°E 在 +Z，从 +Z 方向看亚洲正对镜头）。太阳方向默认 `(0.55, 0.62, 0.55)`（冷白侧光，wide 构图下晨昏线在左侧）。

## 3. 陆地掩膜数据管线

```bash
cd presentation && bun run scripts/gen-landmask.ts
```

- 下载 Natural Earth 110m land GeoJSON（公有领域）到 `scripts/data/`（已随仓库保留，重跑不需要联网）。
- 纯 JS 扫描线偶奇填充（跨 180° 经线的边做 unwrap + 周期复制），`node:zlib` 手写 8-bit 灰度 PNG 编码。
- 输出 `public/assets/space/landmask.png`（2048×1024，约 17 KB，陆地占比 33.2%）；脚本自带 12 个地标抽样自检 + ASCII 预览，**运行时绝不联网**。

## 4. 性能（实测）

测试机：Intel UHD Graphics 630，1920×1080，Chromium（ANGLE/OpenGL），`requestAnimationFrame` 间隔均值。

| 场景 | 帧时 | CPU `space.update` |
| --- | --- | --- |
| wide（60k 大陆点 + 3.4k 星 + 2 层大气，无卡片） | **17.1 ms**（58.5 fps） | 0.44 ms |
| wide（含 4 张卡片：DOM 投影 + 引线重绘 + 阴影） | **17.6 ms**（56.8 fps） | 0.42 – 1.2 ms |
| close（区域近景，含 4 张卡片） | **18.4 ms**（54.5 fps） | 0.42 ms |
| 纯 GPU（`readPixels` 同步，含卡片） | **10.8 – 12.9 ms** | — |
| 初始化（`createSpace` + 掩膜加载 + 60k 点生成） | 525 – 1179 ms（一次性，含 20 KB PNG 解码） | — |

> 4 张卡片的 DOM 合成成本实测 ≈0.5 ms/帧，`box-shadow` 大模糊再占 ≈0.55 ms；都在预算内。初始化建议在上一段镜头期间提前跑（`ready` 之后再切场景）。

预算建议：`landDots` 默认 60k（上限 110k）；核显上 >80k 点会在近景放大时增加填充压力。

## 5. 集成清单（给整合 worker）

1. `createSpace({ camera, container })` 一次；`scene.add(space.object3D)`。
2. 卡片数字是占位：`128 节`、`3.9 亿`——换成真实数字时用 `label.setValue()` 或重建卡片。
3. 相机归属：模块永不主动改相机（除 `flyIn/applyPreset`）；教室拉远 + 白闪结束后调用 `space.flyIn()`，`await` 完成后卡片自动浮现。
4. 每帧调用 `space.update(dt, t)`（或传相机覆盖），保证卡片投影正确。
5. 想统一到某个世界坐标时，把 `space.object3D.position` 设为目标点即可（锚点与引线全部跟随）。
6. 默认不自转（`earthRotation: 0`），保证卡片引线稳定；需要动感时可开 0.01 rad/s。

## 6. 文件

| 文件 | 说明 |
| --- | --- |
| `createSpace.ts` | 场景组装、相机预设、flyIn、卡片注册 |
| `earth.ts` | 海洋/大陆点阵/大气/上海光点 |
| `landDots.ts` | 掩膜 → 单位球点阵（Fibonacci + 海岸增强） |
| `starfield.ts` | 星空（两层 Points） |
| `spaceLabel.ts` | DOM 数据卡片（countUp、引线、漂移） |
| `index.ts` | 导出 |
| `dev/space.html` / `dev/space.ts` | 独立调试页 |
| `scripts/gen-landmask.ts` | 掩膜生成脚本（下载 → 光栅化 → PNG → 自检） |
