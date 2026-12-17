# world/laptop-internals — 笔记本内部世界（主板城市）

"本地算力"这一段用的 3D 场景：镜头从顶盖缝隙俯冲进笔记本内部，低空掠过电容森林与信号走线，
经过转动的涡轮风扇，最后停在 GPU 芯片前（芯片在画面左下、右上留白给数据卡片）。

纯库模块，不创建自身的 renderer；自带独立 `Scene`（含雾、环境反射贴图、冷色光照），
也提供 `object3D` 根节点以便挂进别的场景。

## 文件

| 文件 | 作用 |
| --- | --- |
| `index.ts` | `createLaptopInternals()` 工厂：场景装配、光照、GPU 负载、更新与释放 |
| `layout.ts` | 全部布局参数（单一事实来源）：芯片/显存/风扇/鳞片/热管/电容/SMD/电池/M.2/内存槽、走线、净空障碍 |
| `materials.ts` | 色板、程序化贴图（PCB 走线+丝印 4096×2458、拉丝铝、GPU 蓝色标记、风扇残影盘、电池标签）、环境贴图、全部材质 |
| `utils.ts` | 画布工具、走线带几何（miter 偏移 + `aU/aSide/aSeed` 属性） |
| `board.ts` | 主板（板体顶面剔除 + 走线贴图平面 + 发光信号走线 + 过孔 + 机内底板/铜柱） |
| `chips.ts` | GPU（基板/裸片/均热板/蓝色发光标记/封装去耦小件）、CPU（铝制 IHS + 激光刻印）、10 颗显存 |
| `parts.ts` | 电容森林、电感、DrMOS、SMD 矩阵与焊盘、电池仓、M.2、内存槽、连接器、螺丝 |
| `cooling.ts` | 热管、散热鳞片、两个流体动力风扇（后掠叶片 + 3 层运动残影 + 中心模糊盘） |
| `shell.ts` | 顶盖 C 面内侧（两块铝合金面板 + 缝隙 + 键帽背面矩阵 + 触控板 + 转轴 + 排线） |
| `dust.ts` | 空中漂浮尘埃（620 点，shader 漂移 + 闪烁） |
| `fly.ts` | 飞行镜头：位置曲线 + 朝向关键帧（PCHIP）、时间缓动、`FlyPlayer`、净空诊断 |
| `../../dev/laptop.html` `../../dev/laptop.ts` | 独立调试页（自建 renderer + OrbitControls + 播放/负载/机位按钮 + Playwright 探针） |

## API

```ts
import { createLaptopInternals } from '@/world/laptop-internals';

const laptop = createLaptopInternals();          // ({ seed?, envIntensity? })
stage.setScene(laptop.scene);                    // 或用 laptop.object3D 挂进自己的场景

laptop.setGpuLoad(0.8);                          // 风扇加速 / 脉冲变密 / GPU 发光增强（内部平滑）
laptop.update(dt, t, { gpuLoad });               // 每帧；params.gpuLoad 可选

laptop.playFly(camera, { duration: 3.9, onDone: () => {} });  // 内部由 update(dt) 推进
laptop.setFlyProgress(camera, p);                // 外部 timeline 逐帧驱动（p = 归一化时间 0..1）
const path = laptop.getFlyPath();                // { position, target, duration, endPose }
laptop.setShellVisible(false);                   // 顶盖显隐（入场/顶视用）
laptop.dispose();
```

- `laptop.scene`：自带 `FogExp2(#0a0d11, 0.0115)`、`background #070a0d`、程序化冷色环境贴图，
  以及半球光 + 3 盏方向光 + 风扇补光 + 2 盏 GPU 蓝色点光（全场景不开阴影）。
- `laptop.__debug`：`{ layout, path, sampleClearance(), setShellVisible() }`，仅调试/验证用。
- 约定：`object3D` / `update(dt, t, params?)` / `dispose()` 与其它 world 模块一致。

### 建议的宿主参数

- 渲染：ACES tone mapping、`outputColorSpace = SRGBColorSpace`、`toneMappingExposure = 1.0`（按此调的光）；
- 相机：`PerspectiveCamera(fov = 45, near ≥ 0.05)`（路径最近处离元件约 0.3 单位）；
- `getFlyPath().endPose` 给出终点机位与 fov，可直接用于对齐 DOM 卡片的屏幕位置。

## 尺度与坐标系

- **1 单位 ≈ 5mm 实物尺度**；主板 **60 × 36 单位**（约 30cm × 18cm），板顶面 **y = 0**，板厚 1.4 向下；
- 顶盖 C 面内表面 y ≈ 9.55，板体下方 y = −3.2 是机内底板；
- 元件是风格化放大：GPU 封装 9.6 单位（约 4.8cm）、电容直径 0.9~1.3 单位、风扇直径 9.2 单位；
- 关键坐标：GPU `(-4, 2)`、CPU `(13, -3.5)`、风扇 A `(-20.5, 11)`（左前）、风扇 B `(20.5, -10.5)`（右后）、
  电池仓 `(22, 10.5)`、M.2 `(-23, 14.4)`、内存槽沿 `z = -16.3`、入场上盖缝隙 `z = -13.6`（x 向整条）。

## 飞行镜头（约 3.9 s）

`fly.ts` 里的 27 个位置控制点 + 20 个朝向关键帧（方位角/俯仰角，PCHIP 单调三次插值，C1 连续、无甩头尖峰）：

1. `p=0.00` 顶盖上方，俯角 −42° 俯视铝面与缝隙；
2. `p≈0.07` 穿过缝隙（两条面板间 z=−13.6 的窄缝，缝隙处余量 ≈0.3 单位）进入机内；
3. `p≈0.15–0.25` 低空（y≈1.26）掠过电容森林与走线走廊（显存右列与电容列之间，两侧净空 ≈0.6 单位）；
4. `p≈0.35–0.60` 转场掠过前中部大森林、散热鳞片 A 上空，绕到风扇 A 上空（风扇进入画面中/右侧）；
5. `p≈0.60–0.90` 沿西侧边缘南下再折向东，控制点逐段变短、时间缓动收尾；
6. `p=1.00` 停在 GPU 左前方：`endPose.position = (-13.8, 2.5, -2.2)`，朝向目标 `≈(3.0, 0.6, 11.9)`，
   GPU 投影在 **NDC (−0.41, −0.27)**（芯片左下），右上区域基本为空（雾里的远板 + 顶盖暗面）供 DOM 卡片使用。

特性：

- `setFlyProgress(cam, p)`：p 是**归一化时间**，内部 `u = 1 − (1 − p)^1.55`（入场俯冲最快、结尾自然减速停稳）；
- 入场段有确定性轻微手持抖动（以 p 为函数，可复现截图），`playFly(..., { shake: false })` 可关；
- `playFly` 播放时会把 fov 在中段轻微拉宽（+5.5°，速度感），结束时还原；
- 起点上方就是顶盖铝面（`deck.png` 构图），便于与教室侧"推向键盘"的推进镜头用短白闪转场拼接；
  教室侧推向键盘/外壳 → 白闪 → 切到本场景 `playFly`（p=0 就是俯视铝面 + 缝隙）。

净空诊断：`laptop.__debug.sampleClearance()` 沿路径 900 采样取最小间距，
当前 **0.57 单位（风扇外壳）**，缝隙处 0.29；调试页 `window.__laptop.clearance()` 同源。

## GPU 负载映射（`setGpuLoad(x)` / `update(dt, t, { gpuLoad })`）

| 项 | 负载 0 | 负载 1 |
| --- | --- | --- |
| 风扇转速 | 430 rpm | 4300 rpm |
| 叶片残影不透明度 | 0.03 | 0.25 |
| 走线脉冲速度 / 密度 / 强度 | 0.75 / 0.85 / 0.45 | 1.60 / 1.8 / 1.4 |
| GPU 蓝色标记亮度 | 0.55 | 1.05 |
| GPU 辉光点光强度 | 2.6 / 1.4 | 11.1 / 5.0 |

内部以 `dt` 平滑（约 0.4 s 时间常数）；`update(..., { gpuLoad })` 等同于先 `setGpuLoad` 再 `update`。

## 性能（Intel UHD Graphics 630 核显 / 1920×1080 / MSAA on / ACES）

| 机位 | draw call | 三角面 | fps（核显实测，桌面同时有录屏/其它浏览器时波动） |
| --- | --- | --- | --- |
| 终点 GPU 构图（`fly-1`） | 73 | 68.0k | 25 ~ 50 |
| 走廊低飞（`corridor`） | 41 | 62.5k | 38 ~ 56 |
| 风扇掠过（`fanpass`） | 41 | 61.1k | 50 ~ 60 |
| 穿缝入场（`entry`） | 80 | 74.6k | 23 ~ 35 |
| 机内俯瞰（`overview`） | 108 | 80.7k | 24 ~ 38 |
| 顶视（`top`，隐藏顶盖） | 98 | 70.4k | 20 ~ 37 |
| 顶盖上方（`fly-0` / `deck`） | 85 ~ 121 | 75 ~ 83k | 29 ~ 44 |

- 预算内：三角面 6.1~8.3 万（< 150k）、draw call 41~121（< 200）、贴图 10~11 张；
- 机内世界是**封闭**的（顶盖内表面 + 四周内壁 + 底板 + 深色雾），不会看到场景背景；
- fps 波动大是因为测量时桌面被其它 worker 的录屏（ffmpeg x11grab :10）和浏览器占用；
  同机对比：`world/classroom` 调试页同条件约 17~20 fps。演示整机若不够 60，先按下面的开关降负载；
- 重复元件全部走 `InstancedMesh`（电容、SMD、焊盘、过孔、键帽、鳞片、叶片、螺丝、胶圈）；
- 全场景无实时阴影；阴影感来自 PCB 贴图里烘焙的元件底面暗影（伪 AO）；
- 该场景是 fill-rate 瓶颈（MSAA + 大块贴图平面）：关掉顶盖 +10 fps，0.75 倍分辨率 +20 fps。

## 验证

```bash
cd presentation
bunx tsc --noEmit -p .                 # 本模块 0 错误（其它模块的在建错误请忽略）
bun run dev                            # http://127.0.0.1:5180/dev/laptop.html
```

调试页 URL 参数：`p`（飞行进度）、`load`（GPU 负载）、`view=overview|top|fans|gpu|corridor|entry|levels`、
`shell=0`（隐藏顶盖）、`dpr`、`hud=0`、`play=1`（自动播放）。
截图探针：`window.__laptop.{setP,setLoad,view,shell,frame,stats,clearance}`。

截图（1920×1080，真实核显渲染）在 `docs/shots/world-laptop/`：
`fly-0 / deck / entry / corridor / fly-03 / fanpass / fly-06 / fly-1 / fans-close / gpu-load-high / overview / top`,
逐张 draw call / 三角面 / 平均亮度记录在 `renderer-info.json`。

## 与教室衔接 / 集成注意

1. 教室侧：从主角笔记本屏幕拉出 → 迅速推向键盘/外壳（白闪）；
2. 切到本场景：`stage.setScene(laptop.scene)`，`playFly(camera, { duration: 3.9, onDone })`，
   或用自己的时间线逐帧 `setFlyProgress(camera, p)`；
3. 结束时用 `getFlyPath().endPose` 对齐 GPU/留白区，再叠 STT 数据卡片（DOM）；
4. 需要"机内静态取景"时可直接 `setFlyProgress(camera, 1)`，无需播放。

## 已知限制 / 可继续做

- 叶片运动模糊是"3 层残影 + 中心模糊盘"的近似，转速极高时仍能看到离散叶片；
- GPU 上的蓝色标记纹样是程序化绘制（非真实 Logo）；如需品牌标识可替换 `materials.ts` 里的 `paintGpuDecal`；
- 尘埃只在机内体积里漂移（170 点、极细、不闪烁），没有做镜头光斑；
- 走线脉冲是贴在板面上的薄带（双面渲染）：平视/掠射角时几乎不可见，机位贴近板面（p≈0.15~0.45）时最醒目；
- 若演示机实测 fps 不足，可优先：`setShellVisible(false)`（省 10 fps）、降低运行分辨率
  （`renderer.setPixelRatio(min(dpr,1))`）、或把 `materials.ts` 的 PCB 贴图降到 2048。
