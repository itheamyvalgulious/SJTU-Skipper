---

name: visual-review
description: Optional review of actual rendered frames with a vision-capable model
---

只审核实际提供的预览截图．输入包括 scene_md、frames_with_timestamps 和字幕安全区约定．

1. 检查关键对象是否截断或重叠，文字是否清晰，字幕区是否留空．
2. 核对图形、公式与标签是否一致．
3. 对照分镜检查初态和终态是否实现教学目标．不得推断抽帧之间的画面．
   输出：

# Visual Review

Verdict: PASS / REVISE / BLOCKED（选择其一）
Repair: NONE / CONTENT / VISUAL
VisualIssue: NONE / OVERLAP / INVISIBLE / MISSING_FORMULA / CLIPPED / RAW_LATEX

## Findings

- [P0/P1/P2] 时间戳 | 对象 | 观察到的问题 | 修复建议
## Limits

说明抽帧覆盖范围及无法验证的内容．
数学错误为 P0．严重布局问题或缺少核心画面为 P1．有 P0 或 P1 时必须选择 REVISE．按修复政策区分分镜错误和画面错误．
