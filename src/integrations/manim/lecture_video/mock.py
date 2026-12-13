"""Synthetic fixtures only. No semantic extraction and no claim of teaching quality."""


def reply(stage, data):
    if stage == "course-understanding":
        return """# Course Outline
## Lecture
MOCK：离线契约夹具，不是讲义分析。
## Narrative
验证数据流，不能用于教学。
## K01
Priority: core
Role: fixture
Evidence: L1-L1
Dependencies: none
### Statement
MOCK，仅验证字段；不表示来源支持教学内容。
### Visual opportunity
未设计真实动画。
### Caveats
语义、数学及覆盖均未审核。
## Coverage and uncertainty
未分析课程内容。
"""
    if stage.endswith("-director"):
        variant = data["variant"]
        prefix = "C" if variant == "concise" else "D"
        count, target = (6, 240) if variant == "concise" else (12, 600)
        duration = target // count
        text = f"# Storyboard\nVariant: {variant}\nTitle: MOCK 契约夹具\nTargetSeconds: {target}\n"
        for i in range(1, count + 1):
            text += f"""## {prefix}{i:02d}
Title: MOCK {i}
Knowledge: K01
Evidence: L1-L1
Duration: {duration}
### Objective
仅检查流程。
### Math
未验证。
### Visual
未生成教学设计。
### Beats
#### B01
Seconds: {duration}
Screen: MOCK 不可作为教学成果
Narration: 离线测试数据。
Action: 仅验证契约。
### Preconditions and caveats
真实内容需在线规划、数学审核与人工抽查。
"""
        return text
    if stage == "content-review":
        return "# Review\nVerdict: PASS\n## Findings\n无测试错误（MOCK）。\n## Coverage\n仅结构覆盖。\n## Notes\nMOCK，不是数学审核；不可进入渲染。\n"
    raise RuntimeError("Mock does not implement code generation or repair")
