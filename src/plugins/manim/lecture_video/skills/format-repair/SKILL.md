---

name: format-repair
description: Repair Markdown contract syntax without changing content
---

按 artifact_type 选择 contracts.md 中的契约．根据 contract_errors 只修复 original_md 的格式错误，例如编号错误、外层代码围栏和时长加总错误．保留原有数学内容、证据和教学设计．不得编造证据或知识节点．

若无法从原稿推导缺失信息，或必须修改语义，返回 `BLOCKED: <原因>`．否则只输出修复后的完整 Markdown．
