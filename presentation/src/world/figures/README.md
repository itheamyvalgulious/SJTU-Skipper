# world/figures — 程序化人物（火柴人 + 骨骼动画）

极简白色人偶（无五官、无手指的绘画人体模型），完全程序化生成：SDF 胶囊光滑并集 →
Marching Cubes / 四面体混合等值面 → QEM 边坍缩抽面 → 距离权重平滑蒙皮。
不依赖任何外部模型/动画文件；所有人共享同一份网格与材质，每人 1 个 draw call。

## 快速上手

```ts
import { createFigure, createCrowd } from '@/world/figures';

const fig = createFigure({ state: 'sitType', seed: 7 });   // 见下方 FigureOptions
scene.add(fig.object3D);

fig.setState('sitListen');                                  // 状态机（0.3–0.6s 平滑过渡）
fig.update(dt, t, { audioLevel: audio.level });              // 每帧
const fig2 = createFigure({ color: 0xdde3ea });              // 单独材质（不共享）
fig.dispose();

// 群体（共享资源；默认 'crowd' LOD）
const crowd = createCrowd(80, 42, { state: 'sit', lod: 'crowd' });
crowd.forEach((f, i) => { scene.add(f.object3D); f.object3D.position.set(...); });
```

加载阶段建议先调用 `prewarmFigures()`（一次性生成 ~1.2–2.5 s），避免首次使用时卡顿：
`getFigureStats()` 返回生成耗时与三角形统计。

## API

```ts
interface FigureOptions {
  seed?: number;         // 个体差异（姿态相位、音频延迟、身高/体型抖动）默认随机
  height?: number;       // 目标身高（米），默认 1.75 ± 6%
  build?: number;        // 体型胖瘦（x/z 缩放），默认 1.0 ± 6%
  color?: THREE.ColorRepresentation; // 默认 #E8EBEE 共享哑光材质
  lod?: 'hero' | 'crowd';            // 见下方 LOD 说明
  state?: FigureState;               // 初始状态，默认 'stand'
  scale?: number;                    // 额外整体缩放（教室 populate 的 scale 参数）
  castShadow?: boolean;              // 默认 false（教室用假接触阴影）
}

interface Figure {
  object3D: THREE.Group;             // 根节点（原点=脚底/臀部下方地面点）
  mesh: THREE.SkinnedMesh;           // 单一 SkinnedMesh（1 draw call）
  skeleton: THREE.Skeleton;
  bones: THREE.Bone[];               // 19 根骨骼，名字见 BONE_NAMES
  height: number;                    // 实际身高（米）
  seatHipsY: number;                 // 坐姿时 hips 骨骼的世界高度（座面参考）
  setState(state: FigureState | 'sitDown' | 'standUp', opts?: { blend?: number }): void;
  getState(): FigureState;
  setLod(lod: 'hero' | 'crowd'): void;  // 运行时换网格 LOD（瞬时，共享骨骼/材质）
  getLod(): 'hero' | 'crowd';
  walkTo(path: THREE.Vector3[], speed: number): Promise<void>; // 可选辅助，见下
  update(dt: number, t: number, params?: { audioLevel?: number; timeScale?: number; walkCadence?: number }): void;
  dispose(): void;
}

type FigureState = 'sit' | 'sitType' | 'sitListen' | 'stand' | 'walk' | 'teacherTalk';
```

### LOD 与教室集成

- `hero` = **6 000 三角形**（近景主角/老师），`crowd` = **850 三角形**（人群，≤1.2k 预算）。
- `createFigure` 的 LOD 默认值：**坐姿状态默认 `crowd`**（教室会成批创建坐姿人物，必须守住三角形预算），
  其他状态默认 `hero`。需要近景的被摄主体用 `setLod('hero')` 即时升级（或传 `lod: 'hero'`）。
- 教室集成推荐（`classroom.populate` 会以 `{ state, seed }` 成批调用 `createFigure`）：

```ts
import { createClassroomFigureFactory } from '@/world/figures';

classroom.populate(createClassroomFigureFactory(), { occupancy: 0.85, seed: 7 });
// 只有主角座位和老师需要高模：
for (const { seat, figure } of classroom.students) if (seat.isHero) figure.setLod('hero');
(classroom as any).teacher?.setLod('hero');
```

- 实测（80 人 + 教室）：`183k 三角形 / 139 draw calls`，其中人物 `68k`；主角/老师升级 hero 后 +4k。

- `sitTo/standUp` 为过渡态（时间线：站 ↔ 蹲 ↔ 坐，座姿 1.05 s / 起立 0.95 s），播放完自动落到 `sit`/`stand`。
- `audioLevel`（0..1，麦克风/节拍）驱动克制的律动：呼吸、点头、打字强度、讲课手势；
  每个个体的相位、幅度、起落时间（attack/release）与延迟（0–90 ms）都不同，人群不会整齐划一。
- `timeScale` 快进内部时间（时间流逝镜头里走位/循环越走越快）；音频平滑仍按真实 dt 计算。

## 坐标约定（重要）

- 1 单位 = 1 米，Y 向上，**默认朝向 +Z**（教室坐姿 `rotation.y = π` 面向讲台）。
- **`object3D` 原点 = 脚底/臀部正下方的地面点**（抬阶地面）。站姿时脚底在 y = 0。
- **坐姿对齐**：坐姿时 hips 骨骼在 **y ≈ 0.628**（髋关节 ≈ 0.60），臀部几何最低点 ≈ **0.472**，
  正好落在 **0.47 m 椅面**上；小腿垂直、脚底平放地面（脚踝 0.075）。
  即：把人物根节点放在"椅面中心的地面投影点"上，坐姿就与该座位对齐。
  骨盆中心 x = z = 0；大腿向 +Z（前方）伸出 ~0.44 m；脚在 +Z ≈ 0.40–0.53 处。
- `height` 变化作用在**脊椎链**上（躯干/肩/头拉长），腿长不变 —— 因此任何身高的人
  都精确落在同一条椅面/地面上；`build` 通过根节点 x/z 缩放加宽体型。
- **根节点位移归调用方所有**：`update()` 只写骨骼（hips 位置来自姿态偏移），不碰
  `object3D.position/rotation`。`walkTo()` 是可选辅助（调试/独立使用），会驱动根节点沿
  路径行走；教室模块自己接管走位，不调用它。

## 动画实现

- 姿态库（`internal/poses.ts`）：每个状态以"角色空间 aim 方向 + yaw/roll"描述每根骨骼的
  绝对朝向；状态间按四元数 slerp 交叉淡入（0.3–0.6 s，`setState(..., {blend})` 可覆盖）。
- 加法层（`internal/animator.ts`）：呼吸、微晃、点头、打字、走路步态以 *角色空间小旋转*
  在父骨骼坐标系前乘，子骨骼自然跟随；走路是原地循环（步频随 `walkCadence`/`timeScale`）。
- 生成管线（`internal/`）：`sdf.ts`（胶囊/椭球 + 分组 smooth-min）→ `isosurface.ts`
  （MC 为主，歧义面邻域改走四面体，保证水密）→ `qem.ts`（链接条件 + 翻面拒绝的 QEM 抽面）
  → `weights.ts`（骨段距离权重 + 拉普拉斯平滑 + 4 骨限制）→ `sdf.ts`（解析 SDF 梯度法线）。
  抽面后的法线直接用 SDF 梯度重算：即使 850 面的 crowd LOD，着色也完全平滑（只有轮廓受面数影响）。

## 性能（实测）

- 单人 hero LOD：**6 000 三角形 / 1 draw call**（含骨骼蒙皮）；crowd LOD：**850 三角形**。
- 80 人人群（crowd LOD）：**68 002 三角形 / 82 draw calls**；80 人 hero LOD 为 480k —— 请勿全用 hero。
- 与教室合并（80 人 85% 上座 + 主角/老师 hero + 教室静态 78k）：**≈ 186k 三角形 / 139 draw calls** ✓ 预算内。
- **着色平滑**：法线取自解析 SDF 梯度（不是网格面法线），所以 850 面的 crowd LOD 在远处也看不到棱面；
  材质为哑光白 + 极淡 fresnel 边缘光（`onBeforeCompile` 注入，无额外贴图开销），无 flatShading。
- **主线程 CPU 开销**（80 个坐姿人物：animator + 骨骼四元数写回 + `skeleton.update()`）：
  **1.64 ms/帧**（bun 实测；单人 animator 约 19 µs，另有 20 个行走人物 0.59 ms/帧）。
- 生成耗时（一次，所有人共享）：field ≈ 0.4 s、等值面 ≈ 0.8 s、抽面 ≈ 0.7 s、权重/法线 ≈ 0.1 s，
  合计 **≈ 1.2–2.5 s**（Intel 核显机器实测）。

## 集成记录（classroom）

- `populate({ createFigure })` 会以 `{ state, seed }` 成批创建坐姿人物；坐姿状态默认走 crowd LOD，
  因此**直接传模块对象也是安全的**（不会超预算）；主角座位/老师随后 `setLod('hero')` 升级。
- 教室负责 `object3D.position`（台阶地面）与 `rotation.y = π`（面向讲台）；本模块的 `update()`
  不写根节点，时间流逝期间教室接管走位的约定天然满足。
- 实时集成截图见 `docs/shots/world-figures/classroom-*.png`（`dev/figures.html?mode=classroom`）。

## 调试页

```bash
cd presentation && bun run dev
# http://127.0.0.1:5180/dev/figures.html?mode=hero|cycle|crowd|classroom&state=sitType&view=closeup-seat
```

`window.__FIGS` 提供截图钩子：`ready`、`setState`、`setAudio`、`setMode`、`setView`、
`setWireframe`、`stats()`、`generation()`。

验证脚本（需 dev server 在 5180）：

```bash
python3 scripts/verify-world-figures.py     # 截图 → docs/shots/world-figures/ + stats.json
```

## 已知限制

- 手腕/手指无细节（无手指的手套形），面部无五官 —— 刻意如此（参考气质：建筑白模/绘画人偶）。
- 坐姿是参数化直立坐姿（腿长固定）；如需更夸张的坐姿（跷腿等）请新增状态。
- 极端特写（< 0.4 m）下轮廓仍能看出 6k 面数的多边形；如需更近，可
  `disposeFigureAssets()` 后用 `prewarmFigures({ heroTris: 12000, cell: 0.007 })` 重新预热。
- 着色已与面数解耦（SDF 法线），因此远距离群体和近景主角的明暗过渡一致。
