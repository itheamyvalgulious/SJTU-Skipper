# 阶梯大教室（`src/world/classroom/`）

演讲演示故事线里的主场馆：8 排 × 11 座的阶梯大教室，含主角座位、投影幕布、白板、讲桌、侧墙长条窗、前后门、天花长条灯与昼夜变化。

模块是**纯库**：导出工厂函数与类型，不创建自己的 `WebGLRenderer`（唯一 renderer 由 `src/core/stage.ts` 持有）。
调试页 `dev/classroom.html` 是唯一例外（自建 renderer + OrbitControls）。

## 快速上手

```ts
import { createClassroom } from '@/world/classroom';
import { createPlaceholderFactory } from '@/world/classroom'; // 人物未就绪时的占位

const classroom = createClassroom({ shadows: true, timeOfDay: 0.25 });
scene.add(classroom.object3D);
scene.fog = classroom.fog;                       // 线性雾(冷灰)
classroom.enableEnvironment(renderer, 0.26);     // 可选: 给金属/家具正确的反射(IBL)

classroom.populate(figureFactory, { occupancy: 0.78 });  // 注入 world/figures 的工厂

// 每帧
classroom.update(dt, t, { audioLevel: audio.level });
```

## 坐标与尺度约定

- 1 单位 = 1 米，Y 轴向上，右手系；
- **讲台/投影幕布在 −Z 侧**（幕布居中：`x = 0`，宽 5.0m、16:9，下沿 y≈2.01 高于讲台人头；幕布两侧各一块白板 `x = ±4.4`），学生席向 **+Z** 逐排抬高（第一排在 z≈−3.6，最后一排在 z≈+4.3）；
- 房间占地 `x ∈ [-6, 6]`、`z ∈ [-7, 6.4]`、天花 `y = 5.0`；
- 每排抬高 0.34 m、进深 1.05 m，座位横向间距 0.62 m；第 8 排地面高 2.38 m，后部通道与后门门槛同高；
- **主角座位**：`row = 4`、`col = 5`（第 5 排正中，世界坐标 ≈ `(0, 1.36, 1.42)`）；
- 人物默认朝向 `+Z`，坐姿 `yaw = π`（面向讲台）；老师朝 `+Z`（面向学生，`yaw = 0`）；
- 所有尺度来自 `layout.ts` 的 `LAYOUT`（含 `tierY(row)` / `tierFrontZ(row)` / `seatX(col)` / `seatPosition(row,col)` 等辅助函数）。

## API

`createClassroom(options)` 返回 `Classroom`：

| 成员 | 说明 |
| --- | --- |
| `object3D: THREE.Group` | 整个教室（含灯光对象）；直接 `scene.add()` |
| `materials` | 共享材质表（`laptopScreen` / `projector` / `heroScreen` 等可调） |
| `seats: SeatAnchor[]` | 88 个座位锚点（位置、朝向、排/列、是否 hero、是否有笔记本、笔记本屏幕中心） |
| `heroSeat` | 主角座位锚点（`isHero = true`，必坐人） |
| `heroScreen` / `frontScreen: THREE.Mesh` | 主角笔记本屏幕 / 投影幕布（mesh 原点即屏幕中心） |
| `heroLaptop: HeroLaptop` | 精细笔记本模型（`group` / `screen` / `frame`） |
| `lighting` | 灯光与昼夜（`hemi` / `key` / `fill` / `heroGlow` / `nightness`） |
| `fog: THREE.Fog` | 线性雾，交给 `scene.fog` |
| `cameras` | 机位工具（见下） |
| `students` | `{ seat, figure }[]`（`populate` 后可用） |
| `update(dt, t, { audioLevel, timeScale })` | 转发给所有人物，并推进时间流逝走位/灯光脉动 |
| `populate(factory, opts?)` | 依赖注入人物；`opts = { occupancy=0.78, seed, withTeacher=true, yawOffset=0, scale=1 }` |
| `setHeroScreen(texture \| null)` | 设置主角屏幕贴图（自发光、不受雾、`toneMapped=false`，UI 颜色准确）；传 `null` 回到占位图 |
| `setFrontScreen(texture \| null)` | 同上，投影幕布（另带亮度衰减叠加 + 幕布周围投射光晕） |
| `updateFigureShadows()` | 手动刷新人物接触阴影（外部改了人物位置后调用；时间流逝期间自动刷新） |
| `setTimeOfDay(t)` | `0..1` 循环昼夜：`0` 清晨 → `0.25` 白天 → `0.5` 傍晚（极轻微暖）→ `0.75` 夜晚亮灯 |
| `getExitPath(seat, door?)` / `getEnterPath(seat, door?)` | 座位 → 过道 → 门 的 `CatmullRomCurve3`（`door: 'auto' \| 'back' \| 'front'`；auto = 前 3 排走左前门，其余走后门） |
| `playTimelapse(opts?)` / `stopTimelapse()` / `timelapsePlaying` | 时间流逝走位（见下） |
| `createFlyPath(): FlyPath` | 推荐长镜头路径（见下） |
| `getCameraPreset(name, fov?, aspect?)` / `cameras.cameraPresets` | 预设机位 |
| `getSampleableMeshes(): THREE.Mesh[]` | 供粒子化采样（含 InstancedMesh） |
| `sampleSurfacePoints(n, { seed? }): { positions, colors, count }` | 按面积加权的表面采样（世界坐标 + 材质色） |
| `setWireframeTransition(progress)` | 线框转化：`0`（或 `<=0.001`）= 完整实体常态材质（零额外开销）；`>0.001` 将全部教室/人物/笔记本网格切换为半透明淡蓝线框（结构 #6ec0ff 峰值≈0.21、家具 #78c8ff≈0.33、人物/电脑 #90d4ff≈0.44）。分段：`0–0.25` 迅速显现，`0.25–0.85` 渐隐，`>=0.85` 完全淡隐。只复用 4 个共享线框材质，不增加 draw call，`dispose()` 自动清理 |
| `setDissolve(progress)` | 兼容旧名，等价于 `setWireframeTransition(progress)` |
| `setShadows(bool)` | 开关主光阴影（切换后会刷新材质） |
| `enableEnvironment(renderer, intensity?)` | 生成中性 IBL 并挂到本模块材质上，随昼夜自动衰减 |
| `dispose()` | 释放几何/材质/贴图/人物 |

### 人物工厂（`world/figures`）依赖

`populate(factory)` 接受以下任一形态：

```ts
type FigureFactoryLike =
  | { createFigure(opts?): FigureInstance }                    // 推荐: 直接传模块对象
  | ((opts?) => FigureInstance);                               // 裸函数
```

`FigureInstance` 至少要有 `object3D`；`setState` / `update` / `dispose` 可选（存在性均已检查）。
`createFigure` 收到的 `opts` 为 `{ state: 'sit'|'sitType'|'sitListen'|'teacherTalk', seed }`。

教室负责设置人物根节点的 `position`（台阶地面上）与 `rotation.y`（`yaw = π + yawOffset`），
并每帧调用 `figure.update(dt, t, { audioLevel, timeScale })`。
**约定**：人物自身动画请只作用于根节点的子节点（例如呼吸起伏），不要覆盖根节点的位置/朝向，
否则时间流逝走位会被覆盖（教室在人物 `update` 之后才写根节点，因此教室优先级更高，但会导致抖动）。

### 机位 / 无缝切换

```ts
const pose = classroom.cameras.getHeroScreenCameraPose(35, 16 / 9);
camera.position.copy(pose.position);
camera.quaternion.copy(pose.quaternion);
camera.fov = pose.fov;
camera.updateProjectionMatrix();
```

- `getHeroScreenCameraPose(fovDeg = 35, aspect = 16/9, backOff = 0)`：让 hero 屏幕**刚好铺满** 16:9 画面，
  相机姿态与屏幕平面完全对齐（滚动也为 0），用于「全屏 DOM 界面 → 3D」无缝切换；
- `getFrontScreenCameraPose(fovDeg = 40, aspect = 16/9, backOff = 0)`：投影幕布铺满画面；
- `cameraPresets`：`heroScreen` / `overShoulder`（主角肩后）/ `hallWide`（后上方俯瞰全场，能看到幕布）/
  `frontScreen` / `fromTeacher`（讲台朝学生），每项为 `{ position, quaternion, target, fov }`；
- 屏幕几何尺寸与画布宽高比一致时（16:9）才是精确铺满；比例如不同，取「不溢出」的距离。

### 推荐长镜头 `createFlyPath()`

`{ positionCurve, targetCurve, waypoints, getPoseAt(u) }`；`getPoseAt(u)` 返回 `{ position, quaternion, target, fov, u }`，
`u = 0` 与 `u = 1` 分别精确等于 `heroScreen` / `frontScreen` 铺满机位。路径关键点：

```
hero 屏幕铺满(0.00) → 沿法线拉远(0.10) → 肩后(0.26) → 升高俯瞰(0.38) → 后上方全景(0.56)
→ 越过头顶飞向前方(0.74) → 逼近幕布(0.88) → 幕布铺满(1.00)
```

### 时间流逝 `playTimelapse(opts)`

```ts
classroom.playTimelapse({
  cycles: 5,                 // 循环次数
  startCycleDuration: 1.5,   // 首圈时长(s) → 几何级数加速
  endCycleDuration: 0.42,    // 末圈时长(s); 5 圈共约 4.4s
  phaseJitter: 0.1,          // 学生之间的相位抖动
  onCycle(i, total) {}, onDone() {},
});
```

所有**非主角**学生沿 `getExitPath` 走出（走完即隐藏）、再沿 `getEnterPath` 走回坐下；
主角与老师全程不动。末圈结束后一切**瞬时归位**（位置/朝向/座位状态，实测漂移 = 0）。
播放期间学生根节点的位置/朝向由本模块接管，人物只需提供 `setState('walk')` 与原地行走动画。

### 粒子化支持

```ts
const meshes = classroom.getSampleableMeshes();          // 静态几何 + InstancedMesh(桌椅/笔记本)
const { positions, colors, count } = classroom.sampleSurfacePoints(60000);
// 或者用 src/world/fx-particles 的 sampleObject3D(classroom.object3D) 直接采样整棵树
```

`getSampleableMeshes()` 返回的都是 `THREE.Mesh`（`InstancedMesh` 也是 `Mesh`），
世界矩阵已就绪；`sampleSurfacePoints` 按世界面积加权（含每个实例），返回世界坐标与材质基色。

## 昼夜 `setTimeOfDay(t)`

| t | 阶段 | 表现 |
| --- | --- | --- |
| 0.00 | 清晨 | 低角度侧窗光、冷色，假体积光片最明显；整体已是明亮冷白（主光 1.0 / 半球 0.72） |
| 0.25 | 白天 | **明亮通透的日光阶梯教室**：主光 1.78 + 半球 0.74 + 补光 0.16，浅冷灰白墙面与浅灰地面，雾 0xdde6ef 且推远到 near 11 / far 56 |
| 0.40–0.52 | 傍晚 | 光转冷转弱（主光 0.62 / 半球 0.62），斜窗光变长，天花灯渐亮 |
| 0.62 | 夜幕 | 演示 timelapse 只走到 0.68，因此 0.62 起就进入深色（主光 0.1 / 半球 0.2 / 灯带 0.85） |
| 0.70 | 夜晚 | 深冷蓝灰夜色（主光 0.04 / 半球 0.1），窗近黑、灯带全亮、屏幕冷光最突出 |
| 0.85 | 深夜 | 与 0.70 同量级的稳定夜色，避免 0.7~0.85 区间反弹变亮 |

> 演示侧（`src/steps`）的 timelapse 把 tod 从 0.25 推到 0.68，并在 0.45 之后叠加 `setNightFill()` 半球补光以保证人物轮廓；本模块在 0.62 就压到夜色，配合该补光即为最终夜景。

`lighting.nightness`（0..1）可直接驱动额外效果；`lighting.exposureHint` 是建议曝光。
若使用了 `enableEnvironment()`，IBL 强度会随昼夜自动衰减（夜晚 0.07 倍）。

## 美术构成（冷灰白模型质感）

- **墙面明暗层级**：墙/天花/吸音板/踢脚线用接近建筑白的浅冷灰（0xd2~0xe8 区间），
  阶梯地台/桌面/前挡板/椅子保持中浅灰（0x68~0x93），纯白火柴人（#E8EBEE）始终最亮，
  幕布身后另有一块略深的衬托墙（0xbcc5cf）保证白底 PPT 边界清晰。
- **程序化屏幕内容**：4 种低对比度界面贴图（3 浅色 Skipper 风格 + 1 深色代码风）由 canvas 生成，
  分别驱动 4 组 `InstancedMesh` 笔记本屏幕（`map` + `emissiveMap`，夜里变亮）；
  桌面另有加色的冷色反光贴片；主角屏幕仍由 `setHeroScreen()` 控制。
- **假 AO**：墙/台阶/天花/讲台的顶点色烘了阴角、墙脚、踢面、台阶前缘的压暗渐变（`bakeAO()`）；
  桌椅下方与人物脚下各有接触阴影贴片（人物阴影随走位更新）。
- **白天**：侧窗光斑按真实投影几何落到各层台阶上（每扇窗格一个平行四边形并按台阶裁剪，`buildSunPatches()`），
  配合假体积光片与线性雾拉开前后层次。
- **夜晚**：天花灯带自发光 + 每层台阶上的柔光池（`lightPool`），窗外转暗，屏幕冷蓝微光更明显。
- 墙面细节：竖向吸音板分格、讲台与后墙踢脚线、讲台前沿细线、幕布顶部卷帘盒、台阶前缘压条（加深阶梯层次）。

## 性能

- 静态几何 **≈ 82.3k 三角形 / 59 draw call**（含阴影 pass；`figures=none` 实测）；
- 8 连排长桌（桌面/挡板两组）、88 椅、4 组笔记本屏幕、桌面反光 75 片、接触阴影（桌/椅/人物）全部 `InstancedMesh`，
  墙/台阶/天花/吸音板/窗框/门框按材质合并；
- 唯一开阴影的灯是主光（默认 1024 贴图，`shadows: false` 可完全关闭）；
- 人物由 world/figures 提供：**注意总预算 < 200k 三角形**（教室静态 82.3k）。

## 调试页

```bash
cd presentation && bun run dev       # http://127.0.0.1:5180/dev/classroom.html
```

URL 参数：`preset=heroScreen|overShoulder|hallWide|frontScreen|fromTeacher|fly|orbit`、`u=0..1`（fly 位置）、`ui=0`（隐藏 HUD 与面板）、
`tod=0..1`、`hud=0`、`figures=none|placeholder`、`env=0`、`envi=0.26`、`exp=1.02`、`dpr=1`、`capture=1`（允许 `readPixels` 回读）。
面板可切机位 / 拉昼夜 / 播时间流逝 / 开关阴影。窗口暴露 `__classroom`、`__camera`、`__renderer`、`__stats`、`__ready`。

## 目录

```
classroom/
├─ index.ts        createClassroom(): 装配、populate、update、api
├─ layout.ts       全部尺度常量与坐标辅助
├─ types.ts        SeatAnchor / FigureInstance / CameraPose / Classroom 参数类型
├─ materials.ts    冷灰白色板 + 材质表
├─ textures.ts     canvas 生成的贴图(体积光片/幕布衰减/键盘/占位屏幕)
├─ geom.ts         几何工具(圆角盒、带洞墙板、合并)
├─ lighting.ts     半球光 + 主光 + 室内补光 + 昼夜关键帧
├─ cameras.ts      铺满机位与预设机位
├─ flypath.ts      长镜头曲线
├─ paths.ts        出入场路径(座位→过道→门)
├─ timelapse.ts    时间流逝状态机
├─ sampling.ts     表面采样器
├─ placeholder.ts  胶囊占位人物(工厂)
├─ environment.ts  IBL 环境贴图工具
├─ demo.ts         调试页逻辑
└─ build/          shell(墙/台阶/窗/门/天花灯) · seating(桌椅/笔记本/主角笔记本) · fixtures(幕布/白板/讲桌)
```
