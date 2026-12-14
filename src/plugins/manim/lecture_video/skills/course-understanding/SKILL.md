---

name: course-understanding
description: Extract a shared evidence-grounded course outline
---

根据 source_text_numbered、source_id 和 lecture_title 撰写大纲．收到 review_md 时，按 repair_requirements 核对原文并修订大纲．按 contracts.md 的 Course Outline 契约输出．

先通读完整讲义，理解本课解决的问题、与前课关系（仅限原文提及）、主要结论与逻辑线索。然后进行如下工作：

1. 用简洁的 Lecture 和 Narrative 描述本节课范围、动机、核心问题与主线；区分旧知复习、当前新知、后续铺垫。
2. 按数学逻辑分解知识节点，不机械地按 Markdown 章节或按所有公式拆分。每节点有稳定 K ID、core/support/optional 优先级、角色、证据行号、必要依赖。
3. Statement 保存核心定义/公式/定理的准确表述，必要时保留最短证明思路和代表性例题。标记不能省略的前提、容易混淆的符号以及结论之间的关系。
4. Visual opportunity 说明学生哪里不容易理解、可用何种数学对象表现、什么量变化、什么量固定、预期观察及其与公式的联系。不规定模板。离散结构、几何、矩阵、函数、概率、抽象代数/拓扑都可使用不同形式；若无法忠实画图，选择公式/依赖图。
5. Caveats 记录原文未明确的信息、推导中缺失的前提、讲义自身的更正、未审阅痕迹。对前置知识若原文未给出，写 external 并标明未在讲义展开。
6. Coverage and uncertainty 给出主要章节到 K ID 的对应，记录被省略的细枝末节及理由。

选择 core 的标准：删除后将无法理解本讲中心目标、主要结论或必要逻辑链。不要因长证明占篇幅就自动视为 core，不要因定理短就自动忽略。不要输出分镜或 Manim 代码。
