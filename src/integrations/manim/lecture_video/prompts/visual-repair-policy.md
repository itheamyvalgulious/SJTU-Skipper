每个 Scene 最多一次视觉修复。使用固定字段 VisualIssue: NONE / OVERLAP / INVISIBLE / MISSING_FORMULA / CLIPPED / RAW_LATEX，选择最严重的一项。仅画面中可确认且影响理解的缺陷使用 Repair: VISUAL 和 Verdict: REVISE。

- OVERLAP：关键文字或公式被遮挡，难以阅读。
- INVISIBLE：本应可见的主体在应出现的阶段仍不可见。
- MISSING_FORMULA：分镜明确要求的核心公式在应显示的阶段缺失。
- CLIPPED：关键内容越界或被裁切，影响阅读。
- RAW_LATEX：应排版成数学符号的 LaTeX 源码直接出现在主画面中。

写明 Scene、Beat、时间戳、对象及预期显示。核对后段抽帧和分镜节奏，正常淡入、书写中间态、暂时留白、作为教学内容展示的源码不触发修复。只有样本无法确认时不要猜测。配色、轻微对齐不触发修复。左下角预留分镜编号位置，正文和字幕避免占用。原分镜的数学错误走 CONTENT 路由。无可修复视觉缺陷用 VisualIssue: NONE，按实际情况给出 PASS、REVISE 或 BLOCKED。
