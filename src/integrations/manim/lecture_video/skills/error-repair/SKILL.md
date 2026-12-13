---

name: error-repair
description: Repair generated scene using renderer or visual audit feedback
---

输入：scene_md、original_code、stage、stderr、environment_info、可选 review_feedback。
输出完整可替换 Python 代码，保持 GeneratedScene、所有 beat ID 与核心数学内容。

定位实际错误，先修局部 API/语法/LaTeX/对象生命周期/布局问题；只在必要时重构场景。优先使用 CE 支持的 API 和已安装字体/依赖。保留已正确的部分，不盲目反复重写。

- 不通过删除必要公式、对象、动画或缩短阅读时间绕过错误。
- 不吞异常、不伪造输出、不把 render 逻辑放进生成代码。
- 若视觉反馈指出图形与公式不一致，修复数学表达；若字幕区冲突，重排元素。
- 保留稳定 cue 边界与合理时长。
- 禁止网络、shell、任意文件操作及动态执行。
  若原场景本身存在数学或契约错误，修复代码不能证明其正确，交由上游记录和修订。仅输出代码，不输出解释或围栏。

必须按布局协议导入所需对象、调用 setup 并使用指定的颜色常量．局部排版使用相对布局并检查箭头与标签避让；保留清晰字号。
