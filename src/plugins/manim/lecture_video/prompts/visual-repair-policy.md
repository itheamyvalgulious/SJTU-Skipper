每个场景最多修复 1 次视觉问题．VisualIssue 只能选一项．仅在画面能确认缺陷且缺陷影响理解时，选择 Verdict: REVISE 和 Repair: VISUAL．选择最严重的问题：

- OVERLAP：关键文字或公式受到遮挡，难以阅读．
- INVISIBLE：主体在分镜指定的阶段仍不可见．
- MISSING_FORMULA：分镜要求的核心公式在指定阶段缺失．
- CLIPPED：关键内容越界或受到裁切，影响阅读．
- RAW_LATEX：主画面直接显示本需排版的 LaTeX 源码．

写明场景、节拍、时间戳、对象和预期画面．对照后段抽帧和分镜节奏检查问题．正常淡入、书写过程、暂时留白和教学用源码不触发修复．配色和轻微对齐问题不触发修复．抽帧无法确认时不得猜测．

分镜本身有数学错误时，选择 Repair: CONTENT 和 Verdict: REVISE．不请求修复时，选择 Repair: NONE．若 Repair 不是 VISUAL，必须选择 VisualIssue: NONE．
