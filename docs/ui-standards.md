# 界面规范

## 按钮

按操作用途选择按钮外观，再按强调程度和风险选择配色．

| 用途           | 样式                        | 示例                                   |
| -------------- | --------------------------- | -------------------------------------- |
| 主要业务操作   | `btn-solid theme-primary`   | 保存、开始处理、生成笔记、发送         |
| 其他业务操作   | `btn-solid theme-secondary` | 停止、暂停、取消排队、编辑条目         |
| 删除数据或凭据 | `btn-solid theme-danger`    | 删除板书、删除笔记、删除模型、删除凭据 |
| 查看或导航     | `btn-outline`               | 打开课次、切换视图、刷新、查看日志     |
| 低强调辅助操作 | `btn-text theme-secondary`  | 折叠、关闭面板、取消表单               |

- 每个独立操作组最多有 1 个主操作．同组按钮使用同一尺寸．表格和重复列表操作使用 `btn-sm`．
- `btn-outline` 不限定配色．「打开课次」「打开完整笔记」等主要入口使用 `theme-primary`．普通刷新和辅助入口可用 `theme-secondary`．
- 不得按按钮文案或 action 名推断配色．声明式控件通过 `class` 或 `button_class` 显式指定例外．
- 通用业务操作默认使用 `btn-solid theme-secondary`．表单提交默认使用 `btn-solid theme-primary`．
- 停止、暂停和取消排队会保留已有结果，使用 `theme-secondary`．删除结果或凭据使用 `theme-danger`．两类操作都使用 `btn-solid`．
- 不可用的按钮必须设置原生 `disabled`．仅显示图标的按钮必须提供 `title` 或 `aria-label`．
