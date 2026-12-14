---

name: format-repair
description: Repair Markdown contract syntax without changing content
---

输入：artifact_type、original_md、contract_errors、contract_excerpt。
只修复列出的格式问题，例如缺失字段、ID 格式、非法 Markdown 包裹、时长加总错误。保留数学原文、证据与教学设计。不得编造缺失证据或知识节点，也不得任意调整数学内容；若缺失信息无法从原输出推导，返回 `BLOCKED: <原因>`，交上游重新生成。
输出修复后的完整 Markdown（无外层代码围栏），不附解释。若需要语义修改而非格式修补，明确 BLOCKED。
