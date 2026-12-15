---

name: manim-generation
description: Edit one Manim Community scene in the workspace
---

当前任务是制作一个镜头．先读 brief.md 中的原分镜、相邻镜头、运行环境和布局接口．用 outline.md 核对记号，用 source.md 核对原文．只编辑 scene.py 和 timing.md．保留知识目标、数学前提、证据范围和镜头衔接．可拆分、合并或重排分节，调整字幕、动作和时长．

- 用 edit 或 write 保存文件．优先保留正确部分，按错误位置修改语法、CE 接口、LaTeX、对象生命周期或布局．不得删除关键公式、对象或阅读停顿来绕过错误．
- 只从 manim、math、numpy 和 lecture_layout 显式导入所需名称．construct 的首条语句必须调用 setup(self, font=...)．使用环境提供的字体．不得访问外部文件、网络、命令行或动态执行代码．
- 用 Text 显示中文，用原始字符串和 MathTex 排版公式．按包围盒排列标签、箭头和公式．图形必须符合数学关系，示意对象注明范围．用 tracker.animate.set_value(...) 保持图形同步，结束后清理 updater．
- 帧率和分辨率由渲染器设置，不得修改．分节时长偏差不超过 0.2 秒或计划时长的 5% 时，无需为对齐时间反复调整动画．审阅通过后，若未发现具体错误，直接结束．
- 调用 render_manim 查看实际分节时间．用 get_video_frame 抽查关键画面、初态和终态．若怀疑遮挡、裁切、转场或书写不同步，在该时刻前后取帧，对比修改效果．模型不支持图像时，核对代码和时间数据，说明未检查画面．
- 预览成功后调用 request_review．依据结构化报告修订并重新审阅．原分镜有误时提交审阅，由全片规划处理．审阅轮数用尽后可继续修订，重新渲染后结束．交付工作区文件，不在回复中复述代码．
