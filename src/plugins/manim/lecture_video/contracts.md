# 精简教学视频契约

只输出当前阶段要求的完整文档或代码．不得添加外层代码围栏．Markdown 标题和字段名必须与示例一致．同一节内的字段和子标题必须唯一，内容不得为空．

讲义来自已发布的 `note_knowledge.md`．`source_text_numbered` 按原文从第 1 行开始编号．`Evidence` 只引用原文行号，可写单行 `L12` 或闭区间 `L12-L34`．多个引用用英文逗号分隔．行号有效不代表原文支持结论．

## Outline

输入 `source_text_numbered`、`source_id`、`lecture_title`．输出：

```
# Course Outline
## Lecture
...
## Narrative
...
## K01
Priority: core
Role: theorem
Evidence: L12-L34
Dependencies: none
### Statement
...
### Visual opportunity
...
### Caveats
...
## Coverage and uncertainty
...
```

- 知识节点从 `K01` 连续编号．`Priority` 选 `core`、`support` 或 `optional`．至少保留一个 `core` 节点．`Role` 用短语说明作用．
- 无依赖时写 `none`．否则用逗号列出已定义的节点编号或 `external: 前提`．不得循环依赖．

## Storyboard

输入讲义、`outline_md` 和 `target_seconds`．输出：

```
# Storyboard
Variant: concise
Title: ...
TargetSeconds: 240
## C01
Title: ...
Knowledge: K01
Evidence: L12-L34
Duration: 30
### Objective
...
### Math
...
### Visual
...
### Beats
#### B01
Seconds: 12
Screen: ...
Narration: ...
Action: ...
#### B02
Seconds: 18
Screen: ...
Narration: ...
Action: ...
### Preconditions and caveats
...
```

- 场景从 `C01` 连续编号．每个场景的节拍从 `B01` 重新连续编号．
- `Knowledge` 用英文逗号列出大纲中已有的知识节点编号．分镜必须覆盖所有 `core` 节点．确需省略时，必须在文末的 `## Coverage exceptions` 列出节点和理由，交内容审核判断．
- `Duration` 和 `Seconds` 必须为正整数．每个场景的 `Duration` 必须等于该场景各节拍的 `Seconds` 之和．
- `TargetSeconds` 范围为 180–300 秒，目标为 240 秒．总时长偏离目标超过 20% 时，必须在文末的 `## Timing rationale` 说明原因．不得为控制时长删除必要条件．
- `Screen` 写简短中文字幕．用 MathTex 在画面中展示长公式．`Narration` 写口语讲解．`Action` 写动画动作，可分多行．字段名从行首开始，首行必须有内容．

## Review

输入讲义、`outline_md`、`storyboard_md`、`coverage` 和 `previous_reviews`．输出：

```
# Review
Verdict: REVISE
## Findings
- [P1] C03/B02 | K04 | L21-L25 | 问题 | 修订要求
## Coverage
...
## Notes
...
```

`Verdict` 只能选 `PASS`、`REVISE` 或 `BLOCKED`．无问题时在 `Findings` 写「无」．收到 `review_md` 和 `repair_requirements` 时，大纲或分镜阶段必须输出完整修订稿．尽可能保留原编号．重排后必须重新检查引用．

## Manim scene

根据 `scene_md` 独立实现一个场景．`notation_context` 提供共用记号和依赖节点．`relevant_source` 提供场景引用的原文．按 `environment_info` 和布局协议生成代码．

只输出 Python 代码．定义一个 `GeneratedScene(Scene)` 类．不得依赖上一场景的对象．按分镜顺序，在每个节拍开始时调用一次 `self.next_section("B01")`，使用该节拍的实际编号字面量．每次 `self.play` 必须指定 `run_time`．每次 `self.wait` 必须指定时长．程序按实际渲染的分节视频时长同步 WebVTT 字幕．不得把字幕写入画面．

修复时输出完整的替换代码．保留数学目标、关键对象和节拍编号．
