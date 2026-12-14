# 插件开发与 HTTP API

本文以 `src/core/plugin.py`、`src/core/scheduler/`、`src/api/server.py`、`src/api/schemas.py` 和前端 `pluginRegistry.ts` 为准．术语遵循 [术语表](terminology.md)．后端插件发布服务和注册任务，前端插件注册 Vue 页面；后端没有 `ctx.ui`、`ctx.streams` 或 Block 界面协议．

## 后端插件

插件继承 `Plugin`，实现 `setup(self, ctx: PluginContext) -> None`．可选清理方法为 `teardown(self) -> None`，**不接收 `ctx`**．

| 声明                                           | 契约                                                                                    |
| ---------------------------------------------- | --------------------------------------------------------------------------------------- |
| `id: str`                                      | 非空且唯一的插件 ID．                                                                   |
| `requires: tuple[str, ...]`                    | 必需插件 ID，不是服务名；缺失依赖或依赖成环时加载失败．                                 |
| `optional_requires: tuple[str, ...]`           | 可选插件 ID；存在时先加载，不存在时不阻止加载．                                         |
| `provides: tuple[str, ...]`                    | 插件发布的服务名称；服务对象应只暴露调用方需要的方法，不应直接发布插件实例．            |
| `permissions: tuple[PermissionSpec, ...] = ()` | 插件声明的账户权限．插件管理器在 `setup` 前登记，加载失败或卸载时撤销，重载时重新登记． |

`Runtime.add_plugin(plugin)` 和 `Runtime.load_plugin(plugin_or_spec)` 接受插件实例、插件类或字符串配置．`PluginManager` 按依赖顺序调用 `setup`．运行时动态卸载使用 `unload_plugin(plugin_id, cascade=False)`；仍有必需依赖方时，非级联卸载失败．`reload_plugin(plugin_id)` 需要可重新解析的原始配置，不能重载仅以实例注册的插件．

### 声明和检查账户权限

`PermissionSpec(name: str, label: str, user: Decision = Decision.INHERIT)` 指定完整权限名、中文功能名和账户角色 `user` 的初值．账户角色决定用户能执行哪些操作，与选择模型的 LLM 角色无关．

```python
from core.permissions import Decision, PermissionSpec
from core.plugin import Plugin, PluginContext


class ReportPlugin(Plugin):
    id = "daily-report"
    permissions = (
        PermissionSpec("daily_report.entry.read", "查看日报", Decision.ALLOW),
        PermissionSpec("daily_report.entry.publish", "发布日报"),
    )

    def setup(self, ctx: PluginContext) -> None:
        self.ctx = ctx

    def publish(self, entry: str) -> None:
        self.ctx.require_permission("daily_report.entry.publish")
        self.ctx.events.emit("daily-report.published", entry=entry)
```

权限名至少有两段，用句点分隔，每段须匹配 `[a-z][a-z0-9_]*`．首段是插件 ID，连字符改为下划线，例如 `manim-video` 对应 `manim_video`．中间各段表示资源，末段表示正向动作．内核保留 `account`、`scheduler` 和 `admin`．重名、跨命名空间或格式非法时，加载失败，错误信息列出插件 ID 和权限名．权限名须完全匹配，父子键不相互授权．

**普通用户默认不获授权时，选「不变」而非「禁止」．** 至少一个账户角色允许且没有角色禁止时，用户才获得权限．如果 `user` 禁止某项权限，即使用户同时具有允许该项的 `root` 角色，也无法执行该操作．只有必须覆盖其他角色的允许决定时，才选「禁止」．

在处理请求或任务时检查当前上下文中的账户，不要在 `setup` 时缓存判断结果，也不要用客户端提交的用户 ID 或权限列表授权．权限检查不能替代资源归属检查．

### PluginContext

| 成员                                          | 用途与签名                                                                                                       |
| --------------------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| `plugin_id`, `data_dir`, `logger`             | 插件 ID、数据根目录、插件日志器．`data_dir` 不是某个阶段目录．                                                   |
| `class_dir(class_id) -> Path`                 | 创建并返回 `data_dir/classes/<class_id>/`．                                                                      |
| `phase_dir(class_id, phase) -> Path`          | 创建并返回课次下的 `phases/<phase>/`．                                                                           |
| `service(name) -> Any \| None`                | 获取可选服务；不存在时返回 `None`．                                                                              |
| `require(name) -> Any`                        | 获取必需服务；不存在时抛出 `ServiceNotFound`．                                                                   |
| `register_service(name, obj) -> None`         | 按当前插件归属发布服务．非空 `provides` 限制可发布的名称．                                                       |
| `services`                                    | 服务注册表；支持 `get(name)`、`require(name)`、`call(name, method, *args, **kwargs)`．跨插件访问受依赖声明限制． |
| `can(permission: str) -> bool`                | 检查当前账户的权限．没有用户上下文或权限未登记时返回 `False`．                                                   |
| `require_permission(permission: str) -> None` | 当前账户未获授权时抛出 `PermissionError`．                                                                       |
| `events`                                      | 当前插件所属的事件订阅入口．                                                                                     |
| `meta`                                        | 当前插件所属的元信息提供器注册入口．                                                                             |
| `llm`                                         | 延迟解析 `llm` 服务的 `LLMProxy`，不是模型实例．                                                                 |
| `scheduler`                                   | 共享 `SchedulerEngine`．                                                                                         |
| `log(level, message, **fields)`               | 输出带结构化字段文本的插件日志．                                                                                 |

调用其他插件的服务前，应在 `requires` 或 `optional_requires` 中声明服务所属插件．服务名与插件 ID 可以不同，例如插件 `llm` 发布服务 `llm`，插件 `notes` 发布服务 `notes`．不得从另一个插件的内部属性取得服务．

### 事件、设置与元信息

```python
subscription = ctx.events.on("example.changed", handler, priority=0)
ctx.events.once("example.changed", handler)
ctx.events.define("example.changed", "示例内容变更")
ctx.events.emit("example.changed", class_id=class_id)
subscription.cancel()
ctx.meta.register("example", lambda: {"enabled": True})
```

事件处理器接收 `Event(type, payload, ts, event_id)`，可用 `event.get(key, default)` 读取字段．订阅默认归属当前插件；高 `priority` 先处理，同优先级按注册顺序处理．`meta` 提供器无参数，返回映射或字符串．

设置通过 `ctx.require("settings")` 使用，不是 `PluginContext` 的独立字段：

```python
from core.settings_spec import SettingsSpec, SettingType

settings = ctx.require("settings")
settings.register(
    SettingsSpec(
        key="example.enabled",
        label="启用示例",
        type=SettingType.BOOL,
        default=True,
        group="示例",
    ),
    plugin_id=ctx.plugin_id,
)
enabled = settings.get("example.enabled")
settings.set("example.enabled", False)
```

`SettingsSpec` 还支持 `nullable`、`section`、`description`、`options`、`order`、`placeholder`、`env`、`visible_when`、`hidden`、`readonly`、`action` 和 `button_label`．`set_many(values)` 先校验全部值，再一次保存；变更事件为 `settings.changed`，字段为 `key`、`old`、`new`．前端刷新事件 `settings.updated` 不携带完整设置，需要重新请求设置接口．

### LLM 与 Agent

插件使用 LLM 前声明 `llm` 依赖．公开代理包括：

- `register_role(owner, role, title, *, input=("text",))`、`unregister_roles(owner)` 和 `list_roles()`．图像角色可声明 `input=("text", "image")`．
- `call(method: IpcMethod, **params) -> dict` 和 `stream(method: IpcMethod, **params)`．`IpcMethod` 来自 `core.agent_types`，参数遵循 `src/agent_runtime/schemas.ts`，不是任意 HTTP 模型参数．
- `cancel(session_id)` 和 `set_callback_handler(handler)`．

需要文件工具、笔记审阅或用户追加消息时，使用 `ctx.require("agent")` 创建和运行 Agent 会话．`FileWorkspace(files, readonly=())` 将逻辑文件名映射到授权路径，未登记文件不得读写，只读文件不得写入．角色和 Agent 扩展应使用当前插件 ID 记录归属．

若文件名在运行时确定，可用 `tikz-graphs/*.tex` 这类选择器映射到目录路径．选择器只匹配该目录下指定扩展名的直接子文件．可写选择器允许创建、改名和删除文件；固定文件只允许修改内容．回调收到的是已展开的文件清单．

## 调度、工作区与取消

阶段由 `(class_id, phase)` 定位，内置阶段为 `prepare`、`note`、`ask`．插件用 `register_phase_factory(phase, factory)` 注册恢复函数；`factory(record: PhaseRecord)` 返回步骤组序列，启动时据此恢复未完成阶段．恢复所需信息应放在阶段 `meta` 中．

```python
from core.plugin import Plugin, PluginContext
from core.scheduler import StepContext, StepGroupSpec, StepSpec


class ExampleService:
    def __init__(self, ctx: PluginContext):
        self.ctx = ctx

    def groups(self, record=None):
        return (StepGroupSpec(id="write", steps=(
            StepSpec(
                id="write-result",
                runner=self.write,
                writes=("result.txt",),
                quota_fn=lambda step: {"example": 1},
            ),
        )),)

    def start(self, class_id):
        return self.ctx.scheduler.create_phase(class_id, "example", self.groups())

    def write(self, step: StepContext):
        if step.is_cancelled():
            return
        step.workspace.path("result.txt").write_text("示例结果\n", encoding="utf-8")


class ExamplePlugin(Plugin):
    id = "example"
    requires = ("settings",)
    provides = ("example",)

    def setup(self, ctx: PluginContext) -> None:
        service = ExampleService(ctx)
        ctx.scheduler.register_pool(self.id, "example", "示例任务", default_limit=2)
        ctx.scheduler.register_phase_factory("example", service.groups)
        ctx.register_service("example", service)
```

示例通过 `runtime.add_plugin(ExamplePlugin)` 注册；运行时启动后，可调用 `runtime.services.require("example").start(class_id)`．前端插件和 HTTP 路由不会因后端服务注册而自动生成．

### 任务声明

- `register_pool(owner, pool_id, title, *, default_limit)` 的 `default_limit` 为必填关键字参数．注册后自动出现整数设置 `pool.<pool_id>`；有效资源池限制至少为 1．
- `StepSpec(id, runner, reads=(), writes=(), quota_fn=None, title="", meta={})` 定义一个步骤．`runner(step_context)` 同步运行；`quota_fn(step_context)` 返回 `{pool_id: amount}`．
- `StepGroupSpec(id, steps, depends_on=())` 定义步骤组．`depends_on` 引用同阶段内的步骤组 ID；组 ID 必须唯一，依赖必须存在且不能成环．
- `create_phase(scope_or_class_id, phase, groups=None, *, user_id=None, depends_on=(), meta=None, replace_completed=False)` 创建阶段．`groups=None` 在后台调用已登记的准备函数和阶段工厂，完整步骤图建立后才开始执行．阶段依赖用 `PhaseDep(key=record.key)` 表示，不能跨用户．默认模式 `hard` 要求前置阶段成功，取消前置阶段会同时取消等待中的后续阶段．模式 `await` 只等待前置阶段结束，前置阶段不存在时不等待．显式 `replace_completed=True` 才能替换已完成或已有失败信息的非活动阶段．
- 组内步骤的配额合计一次取得，步骤同时启动；组依赖完成后才能启动．一个步骤失败会通知组内其他步骤取消．
- 状态只有 `pending`、`running`、`completed`，对应「未开始」「进行中」「已完成」．失败单独保存在步骤 `error`，不会产生 `failed` 调度状态．无运行中步骤组且全部未完成阶段均无法推进时，调度器取消这些阶段并发送一次错误 toast，不自动重试．
- `register_phase_factory(phase, factory, *, prepare=None, on_initialized=None)` 登记步骤工厂、可取消的准备函数及初始化完成回调．准备函数接收阶段记录和 `PreparationContext`；完整步骤图安装后执行回调，再调度步骤组．
- `StepContext.report_progress(completed, total=None, unit=None)` 上报实际进度．更新写入 `step.meta.progress`，包含 `completed`、可选 `total` 和 `unit`，按 0.5 秒节流，完成值立即发送．准备上下文使用同一接口，并用 `set_stage(stage)` 设置准备阶段．

### 文件与草稿

`FileSpec(phase, path)` 声明输入文件或目录；`writes` 仅声明当前阶段内的相对输出路径．路径不能离开根目录．配额函数只读输入，不复制输入；整组获准启动后才准备隔离工作区．目录输出逐文件使用写时复制和原子替换发布．

| 文件范围     | 路径与行为                                                                                               |
| ------------ | -------------------------------------------------------------------------------------------------------- |
| 阶段工作区   | `data_dir/classes/<class_id>/phases/<phase>/`，保存已提交产出．                                          |
| 步骤工作区   | `data_dir/tmp/<class_id>/<phase>/<step_id>-<uuid>/`，运行前复制声明输入，结束后删除．                    |
| 同阶段输入   | 复制到步骤工作区的原相对路径．                                                                           |
| 跨阶段输入   | 复制到 `_deps/<phase>/<path>`，设为只读．用 `workspace.read_path(spec)` 访问．                           |
| 当前步骤输出 | 用 `workspace.path(path)` 定位；父目录需由运行器创建．成功且未取消时，仅提交 `writes` 中实际存在的文件． |
| Agent 日志   | 仅在内存中保存，会话关闭时释放，不作为步骤产出．                                                         |

步骤提交按文件原子替换，不是整个步骤组的一次事务；其他步骤失败或取消不会回滚已经提交的文件．重新生成完整笔记仍使用原阶段内的文稿路径，当前代码没有单独的修订目录、修订列表接口或修订 ID．Agent 文件变更用 `previous` 核对内容，防止覆盖会话外修改；不能据此推导出可读取的历史修订路径．

阅读器列出的草稿 `path` 含 `<step_id>-<uuid>/` 前缀，读取内容时应原样传回．`/api/files` 的草稿参数则使用逻辑文件相对路径和独立 `step_id`，不使用这个目录前缀．

### 取消与清理

`StepContext` 提供 `user_id`、`scope`、`class_id`、`phase`、`step_id`、`group_id`、`workspace`、`channel`、`cancel_event` 和 `runtime`．运行器应通过 `is_cancelled()` 检查取消，或用 `on_cancel(callback)` 注册终止操作；返回值是撤销回调的函数，使用后应在 `finally` 中调用．

`run_process(command: list[str])` 启动子进程，捕获标准输出和标准错误；成功返回 `subprocess.CompletedProcess`，非零退出抛出 `CalledProcessError`．取消会杀死该进程；方法不通过 shell 执行命令．

`channel.channel(name, maxsize=32)` 返回组内有界通道．`put(item, cancel_event)` 返回是否写入成功；`get(cancel_event)` 返回数据或 `EOF`，用 `is EOF` 判断结束．组结束、失败或取消时调度器关闭全部组内通道．

`step_context.resources.acquire(key, factory)` 在一次阶段运行中共享资源．`factory` 返回上下文管理器；相同键只进入一次．调度器在阶段成功前统一退出资源；取消、失败和服务停止时也退出资源．`resources.cancel_event` 用于中断资源操作．资源获取和退出不持有调度锁，不能用业务收尾步骤代替资源清理．

`cancel_phase(class_id, phase)` 通知活动步骤取消并等待退出，将该阶段及依赖该阶段的未开始阶段标记为已完成，在 `meta.cancelled` 中记录取消．取消保留已提交文件；`clear_phase_output(class_id, phase)` 才删除产出，并沿声明依赖递归清除下游产出和记录．目标或下游阶段未完成时，清空失败．

插件 `teardown()` 必须停止自建线程、媒体来源、Agent 会话和外部连接．管理器随后移除所属事件订阅、元信息提供器、服务、设置声明、资源池、角色和 Agent 扩展．阶段恢复函数按 `plugins.<owner>.` 模块前缀识别归属；外部模块的恢复函数不能假定会自动移除．卸载不等于取消已有任务，不能以卸载替代阶段取消和资源退出．

## 前端插件

前端插件位于 `src/frontend/src/plugins/<id>/`，默认导出 `FrontendPlugin`．`setup(context)` 同步注册 Vue 组件；没有后端渲染函数或前端 `teardown` 接口．

```typescript
interface FrontendPlugin {
  id: string;
  setup(context: FrontendPluginContext): void;
}

interface FrontendPluginContext {
  registerTab(tab: TabRegistration): void;
  registerPage(page: PageRegistration): void;
  registerCommand(command: CommandRegistration): void;
  registerSelectionAction(action: SelectionActionRegistration): void;
  registerSettingsSection(section: SettingsSectionRegistration): void;
}
```

| 注册对象                      | 字段                                                                         |
| ----------------------------- | ---------------------------------------------------------------------------- |
| `TabRegistration`             | `id`, `title`, `side: "left" \| "right"`；可选 `order`, `component`．        |
| `PageRegistration`            | `id`, `title`, `component`；可选 `menu: "course" \| "view" \| "debug"`．     |
| `CommandRegistration`         | `id`, `title`, `run: () => void \| Promise<void>`；可选 `description`．      |
| `SelectionActionRegistration` | `id`, `title`, `run: (context: SelectionContext) => void \| Promise<void>`． |
| `SettingsSectionRegistration` | `id`, `title`, `component`；可选 `order`．                                   |

`SelectionContext` 含 `text`、`before`、`after`、`classId`、`targetPath` 和可选 `parentQaId`．

`mountEnabledPlugins(enabledIds)` 清空已有注册，再按后端 `/api/bootstrap` 的启用插件列表加载．新插件需要加入 `pluginRegistry.ts` 的 `pluginLoaders`；没有前端加载器的后端插件会跳过，默认导出的 `id` 与加载器键不一致则报错．侧栏按 `order` 升序排列，设置分类按标题的 Unicode 字典序排列．

## HTTP JSON 接口

请求和响应使用 JSON，文件和媒体接口除外．请求字段以 `src/api/schemas.py` 为准；未特别说明时，下表的字段位于请求体中．这些接口没有统一的 `{data: ...}` 响应外壳，不应由客户端自行添加一层．

### 通用失败

| HTTP 状态 | 含义                                                                                           |
| --------- | ---------------------------------------------------------------------------------------------- |
| `400`     | 服务抛出 `ValueError` 或 `TypeError`，例如无媒体来源、无效设置、无效阶段排列、未知阅读器文档． |
| `404`     | 服务抛出 `KeyError`，或文件、课次、日志不存在；非法文件路径也返回此状态．                      |
| `409`     | 服务抛出 `RuntimeError`，例如重复调度、活动产出不能删除、Agent 不接受消息．                    |
| `422`     | FastAPI 请求模型校验失败，例如缺少必填字段或枚举值无效．                                       |
| `501`     | 已找到服务，但缺少路由要求的方法．                                                             |
| `503`     | 路由需要的服务未加载．                                                                         |

上述错误通常返回 `{"detail": ...}`；`422` 的 `detail` 为校验项列表．服务调用异常映射不是所有内部异常的兜底处理．

### 系统与调度

| 方法与路径                                                       | 请求及响应                                                                                                                              |
| ---------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| `GET /api/health`                                                | 返回 `{"ok": true, "started": bool}`．                                                                                                  |
| `GET /api/bootstrap`                                             | 返回 `plugins`、`classes`、`scheduler`．`classes` 含已知课次的 `class_id` 与 `title`；资源池位于 `scheduler.pools`．                    |
| `GET /api/scheduler/state`                                       | 返回 `SchedulerState`：`pools`、`phase_order`、`phases`．                                                                               |
| `POST /api/scheduler/phases/reorder`                             | `{"order": [{"scope": {"kind": "class", "id": "..."}, "phase": "prepare"}, ...]}`，必须为当前用户所有未完成阶段的严格排列；返回新状态． |
| `POST /api/scheduler/phases/{class_id}/{phase}/cancel`           | 无请求体，返回取消后的 `PhaseRecord`．不存在时 `404`．                                                                                  |
| `DELETE /api/scheduler/classes/{class_id}/phases/{phase}/output` | 无请求体，清空本阶段及依赖阶段，返回 `{"ok": true}`；活动阶段返回 `409`．                                                               |

资源池项含 `id`、`title`、`default_limit`、`limit`、`used`．阶段项含 `user_id`、`scope`、`class_id`、`course_id`、`phase`、`state`、`depends_on`、`groups`、`meta`；步骤组含 `id`、`state`、`depends_on`、`steps`；步骤含 `id`、`state`、`error`、`quota`、`reads`、`writes`、`meta`，并可带 `agent_session_id`．

### 输入与媒体信息

| 方法与路径                                   | 请求及响应                                                                                                                        |
| -------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| `GET /api/input/tree`                        | 返回 `tree`、已知 `classes`、来源错误 `errors`．首次读取可触发课程列表加载．                                                      |
| `POST /api/input/refresh`                    | 无请求体，刷新课程列表并返回同一结构；部分来源错误可出现在 `errors` 中，不表示整个响应失败．                                      |
| `GET /api/input/classes/{class_id}`          | 返回课次元信息及解析后的 `sources`、`streams`、`stream_parts`、`mode`．`resolve_media=false` 只读已有元信息，不解析视频地址．     |
| `POST /api/prepare/classes/{class_id}/start` | `auto_note` 为布尔值．`false` 仅执行预处理，`true` 在预处理后自动生成笔记．                                                       |
| `POST /api/prepare/manual`                   | `title`、`source` 必填；`kind` 为 `live` 或 `recording`；`auto_note` 控制预处理后是否生成笔记．来源可为路径或 URL，立即调度处理． |

课程树父节点含 `id`、`label`、`children`；课次子节点含 `id`、`label`、`subtitle`、`live` 和 `action`．`action.action` 为 `input.open_class`，`action.value` 含 `id`、`kind`、`course`、`name`、`label`、`videos`、`live_id`．`stream_parts` 按节保存画面地址，`main` 为课堂画面，`screen` 为可选屏幕画面．手动本地来源返回本地媒体接口 URL．

准备或手动启动成功先返回 `ok`、`class_id` 和已登记的 `phase`，不等待视频授权或时长探测．`phase.meta.initialization` 包含初始化状态、`stage`、进度和可选错误．完整步骤图就绪后再创建自动笔记阶段；步骤与阶段进度通过 `scheduler.updated` 更新．同阶段已调度或笔记仍在运行等冲突返回 `409`．

### 阅读器、笔记与问答

| 方法与路径                                  | 请求及响应                                                                                                                                                                                                 |
| ------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `GET /api/reader/documents/{class_id}`      | 返回 `published`、`chunks`、`drafts` 三个文档数组．每项含 `key`、`title`、`path`、`phase`、`source_kind`，草稿另含 `step_id`．                                                                             |
| `GET /api/reader/content`                   | 查询参数为 `class_id`、`source_kind`、`phase`、`path`，草稿还需 `step_id`；沿用文档项字段．返回 `markdown`、`qa_items`、`readonly`；草稿只读．                                                             |
| `POST /api/notes/{class_id}/generate`       | 可传 `instruction: str \| null`；返回 `{"ok": true, "phase": ...}`．重复运行返回 `409`．                                                                                                                   |
| `POST /api/ask/{class_id}`                  | `question` 必填；另有 `target_path`、`anchor_quote`、`before`、`after`、可选 `parent_qa_id` 和 `intensity: "instant" \| "research"`．返回 `ok` 与问答项 `data`，标识符为 `data.id`，初始状态为 `pending`． |
| `POST /api/ask/{class_id}/{qa_id}/collapse` | `{"collapsed": bool}`，返回 `{"ok": true, "data": 问答项}`．                                                                                                                                               |
| `DELETE /api/ask/{class_id}/{qa_id}`        | 递归删除指定问答和追问，返回 `ok` 与被删的根问答 `data`．                                                                                                                                                  |
| `GET /api/stt/{class_id}`                   | 返回 `class_id`、`entries`、`items`；每条转写含 `start`、`end`、`text`．                                                                                                                                   |
| `GET /api/vlm/{class_id}`                   | 同上，每条板书识别记录可另带 `image_path`．                                                                                                                                                                |

问答的 `target_path` 必须指向阅读器列出的非草稿文档；空问题、未知文档或不存在的父问答返回 `400`．问答保存到 `phases/ask/qa.json`，不会写回笔记原文．问答状态为 `pending`、`done`、`error`，与调度任务状态不是同一枚举．

每次生成创建独立的笔记写作 Agent 会话，已有笔记作为输入进入步骤工作区．会话记录不持久化，不支持恢复前一次会话．

### 设置与模型配置

| 方法与路径                                  | 请求及响应                                                                                                                                                                                       |
| ------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `GET /api/settings`                         | 返回 `groups: [{name, items}]` 与 `values`．表单项含 `key`、`label`、`type`、`default`、`nullable`、`group`、`section`、`description`、`options`、`order`、`placeholder`、`hidden`、`readonly`． |
| `PUT /api/settings`                         | `{"values": {"键": 值}}`，成功返回完整设置响应．校验失败不保存本批设置．                                                                                                                         |
| `GET /api/llm/catalog`                      | 返回提供方与模型目录、角色定义、选择器、已解析角色、角色错误和登录状态．                                                                                                                         |
| `PUT /api/llm/configuration`                | `{"models": {...}, "roles": {...}}`，整体校验并保存模型与角色定义，返回目录；校验失败保留原配置．                                                                                                |
| `POST /api/llm/providers`                   | `id` 必填；可传端点地址、协议、认证类型、模型及 SDK 定义字段，如 `headers`、`compat`、`modelOverrides`．返回目录．                                                                               |
| `DELETE /api/llm/providers/{provider_id}`   | 删除提供方后返回目录．                                                                                                                                                                           |
| `POST /api/llm/discover`                    | `{"provider": "..."}`，返回 `base_url` 和 `models`．                                                                                                                                             |
| `PUT /api/llm/models`                       | `{"provider": "...", "models": [...]}`，替换提供方模型定义后返回目录．                                                                                                                           |
| `PUT /api/llm/roles`                        | `{"role": "...", "selector": "..."}`，保存角色选择器后返回目录．                                                                                                                                 |
| `POST /api/llm/credentials`                 | `{"provider": "...", "api_key": "..."}`，保存凭据并返回服务结果．                                                                                                                                |
| `DELETE /api/llm/credentials/{provider_id}` | 删除指定提供方的凭据，返回服务结果．                                                                                                                                                             |
| `POST /api/llm/opencode/login`              | `{"provider": "...", "force": false}`，启动设备授权；`force: true` 重新开始授权．返回 `ok`、`message`、可选 `login`、`login_status`．                                                            |
| `DELETE /api/llm/opencode/login`            | 取消当前授权，返回同类登录响应．                                                                                                                                                                 |

目录字段包括 `providers`、`role_definitions`、`definitions`、`definition_schema`、`selectors`、`roles`、`role_errors`、`login`、`login_status`．提供方含 `id`、`api`、`auth`、`baseUrl`、`configured`、`source`、`models`．注意：保存请求用 `base_url`，目录提供方和模型定义用 `baseUrl`，不能互换．

模型 `id` 必填，可选字段有 `name`、`api`、`baseUrl`、`reasoning`、`input`、`contextWindow`、`maxContextWindow`、`maxTokens`、`cost`、`headers`、`compat`、`thinking`．已解析角色含 `provider`、`model` 和可选 `thinkingLevel`；失败角色在 `role_errors` 中给出 `selector`、`error`，不能仅凭请求成功推断每个角色都可调用．登录信息含 `provider`、`uri`、`code`、`valid_for`．

### 学情、偏好与 Agent 日志

| 方法与路径                                                  | 请求及响应                                                                                             |
| ----------------------------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| `GET /api/learning?q=...`                                   | `q` 为空时列出 `id`、`topic`、`level`、`evidence`；非空时返回检索结果．                                |
| `POST /api/learning`                                        | `topic` 必填，`level`、`evidence` 默认为空字符串；返回 `id`、`created`、`topic`、`level`、`evidence`． |
| `DELETE /api/learning/{record_id}`                          | 删除记录，成功响应为 JSON `null`．                                                                     |
| `POST /api/learning/rebuild`                                | 清除向量缓存，后续检索重建；成功响应为 JSON `null`．                                                   |
| `GET /api/preferences`                                      | 返回 `confirmed` 与 `pending`．已确认项含 `id`、`text`、`scopes`；待确认项含 `id`、`before`、`after`． |
| `POST /api/preferences`                                     | `{"scope": "ask" 或 "notes", "text": "..."}`，返回 `{"ok": true}`．                                    |
| `POST /api/preferences/{pref_id}/resolve`                   | `{"accept": bool}`，接受或拒绝建议，返回 `{"ok": true}`．                                              |
| `DELETE /api/preferences/{pref_id}`                         | 删除偏好，返回 `{"ok": true}`．                                                                        |
| `GET /api/agent/logs/{class_id}/{phase}/{step_id}`          | 返回 `step_id`、`state`、`agent_session_id`、`can_message`、`agents`；日志不存在返回 `404`．           |
| `POST /api/agent/logs/{class_id}/{phase}/{step_id}/message` | `{"message": "..."}`，返回消息接收结果；仅 `can_message=true` 时可发送，否则 `409`．                   |

`agents` 是以 Agent ID 为键的对象，各项含 `id`、`name`、`role`、`blocks`、`metrics`．执行记录项含 `id`、`kind`、`status`，可带 `text`、`name`、`arguments`、`result`、`seconds`．执行记录的状态不受三种调度任务状态限制．

## 文件、媒体与 WebSocket

| 方法与路径                                       | 行为与失败                                                                                                                                                |
| ------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `GET /api/input/classes/{class_id}/media?part=0` | 从课次 `meta.json` 的 `sources` 读取指定本地文件；`part` 从 0 开始．课次、节或文件不存在，以及该来源是 HTTP URL 时，返回 `404`．                          |
| `GET, HEAD /api/media?src=...`                   | 转发 SJTU 域名下的 HTTP/HTTPS 媒体；支持传递 `Range`、`If-Range` 和上游范围响应．协议或域名不允许时 `400`，连接上游失败时 `502`；上游 HTTP 状态原样返回． |
| `GET /api/files/{class_id}/{phase}/{subpath}`    | 读取阶段工作区文件．提供查询参数 `step_id` 时改读活动步骤草稿，响应为二进制流；找不到文件或路径非法时 `404`．                                             |
| `WS /ws`                                         | 连接后先发送一次调度状态，随后推送变更事件；客户端发送的文本不是命令协议．                                                                                |

WebSocket 消息只有事件信封，不是裸状态或裸执行记录：

```json
{"type":"scheduler.updated","payload":{"pools":[],"phase_order":[],"phases":[]}}
```

| `type`                       | `payload` 语义                                                             |
| ---------------------------- | -------------------------------------------------------------------------- |
| `scheduler.updated`          | 完整 `SchedulerState`，不再额外嵌套 `state`．                              |
| `agent.log.updated`          | 含 `class_id`、`phase`、`step_id` 的变更通知；收到通知后重新获取日志接口． |
| `reader.updated`             | 通常含 `class_id`，提示重新获取文档列表或内容．                            |
| `stt.updated`, `vlm.updated` | 含 `class_id`，提示重新获取对应识别记录．                                  |
| `settings.updated`           | 空对象，提示重新获取设置或模型目录．                                       |
| `toast`                      | 原样传递事件负载；由发布方提供提示字段，服务端不补全．                     |

WebSocket 不提供历史重放或确认游标．客户端应先取得 HTTP 初始数据，再根据通知刷新相关资源；断线重连后重新读取所需状态．
