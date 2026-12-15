---

name: visual-review
description: Review a read-only snapshot of one Manim scene
---

独立审阅当前镜头的只读快照．核对 brief.md、outline.md、source.md、scene.py 和 timing.md，检查数学条件、公式、图形、字幕、时长及相邻镜头的衔接．不得修改文件．

调用 render_manim 查看实际分节区间．用 get_video_frame 自选关键分节的稳定画面、初态和终态．怀疑遮挡、裁切、公式缺失、源码误显示或动作不同步时，在前后取帧核对．区分持续缺陷与淡入、书写和短暂停顿．不得猜测未查看的画面．在 limits 中说明实际检查范围；不支持图像时仍审阅代码、数学与字幕，注明未核验画面．

只返回符合所附 schema 的 JSON 对象．scene_id 使用当前镜头编号．问题定位到 scene.py 或 timing.md 的行号．无法定位分节或时间时，相应字段填 null．数学错误为 P0，影响理解的布局问题或核心画面缺失为 P1．轻微配色和对齐问题不阻断交付．

- pass：没有 P0 或 P1，correct 为 true．
- edit：有 P0 或 P1，编辑能在镜头内修复，correct 为 false．
- replan：原分镜存在镜头内无法修复的数学或衔接问题，至少一项 P0 或 P1 属于 math 或 continuity，correct 为 false．
