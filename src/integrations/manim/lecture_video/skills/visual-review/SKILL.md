---

name: visual-review
description: Optional review of actual rendered frames with a vision-capable model
---

仅当运行环境配置了确实支持图像输入的审核模型且提供实际渲染帧时使用。否则记录 skipped，不得把纯文本模型的推测标为视觉审核。
输入：scene_md、frames_with_timestamps、字幕安全区约定、可选真实 cue metadata。
核查实际画面：元素截断/重叠、文字大小、字幕区占用、图形与公式一致性、标签对应、起终态是否实现教学目标。仅评价可见内容；抽帧不能保证全过程正确。不要评价未提供的画面。
输出：

# Visual Review

Verdict: PASS / REVISE / BLOCKED（选择其一）
Repair: NONE / CONTENT / VISUAL
VisualIssue: NONE / OVERLAP / INVISIBLE / MISSING_FORMULA / CLIPPED / RAW_LATEX

## Findings

- [P0/P1/P2] 时间戳 | 对象 | 观察到的问题 | 修复建议
## Limits

说明抽帧覆盖及无法验证之处。
数学错误为 P0，严重布局/缺核心画面为 P1；存在 P0/P1 则 REVISE。结果交 error-repair，最多按预算修复。
