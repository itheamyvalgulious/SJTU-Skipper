# LectureBench

评测 SJTU-Skipper 的完整课堂笔记。算法设计与分析、复分析、大学物理各 4 节。见 [报告](doc/report.tex)、[评分协议](rubric.md) 与 [复算结果](doc/results.tex)。

| 模块 | 数据与范围 |
|---|---|
| [NoteBench](notebench/) | Skipper 归档正式笔记、课堂直出、大纲直出各 12 份，共 36 份 |
| [AgentBench](agentbench/) | 每科编号 01，五种原生配置，复用 6 份直出。另核查 11 对相邻快照 |
| [ImageBench](imagebench/) | 36 个预定语义任务，51 稿各 3 项。另列全部 54 张归档 SVG 独立核查 |

主表的 Skipper 只取原始归档中每课一份正式知识稿（`archive`）。以课程编号和原稿 SHA-256 锁定这 12 份笔记。原生完整 Agent、关闭审阅等五组另有 15 份，仅进入消融对比。两部分共 51 份笔记、2,040 处抽检。

## 复算与验证

在仓库根目录执行。Python 3.11+ 标准库即可离线复算，无需账号或模型调用。编译报告需要带 ctex 的 TeX Live。

```bash
python3 -m benchmarks.lecturebench
python3 -m unittest benchmarks.lecturebench.test_benchmark
(cd benchmarks/lecturebench/doc && xelatex -halt-on-error report.tex)
```

只解压本目录时，在其父目录运行 `python3 -m lecturebench` 和 `python3 -m unittest lecturebench.test_benchmark`。加 `--write` 重建表格，需另核对正文。加 `--verify /path/to/Full3` 使用私有导出验证指纹、24 份提示词、时间戳、普通和专项抽样、拓展块、审阅和插图。同时传入 `--frozen /path/to/frozen.zip` 可核验归档状态及正式正文。公开包可复算统计量，重新判分需要原文。协议、任务、抽样程序的指纹固定在 [评分器](notebench/__init__.py)。

## 实验设置

两组直出采用 DeepSeek Flash，温度 0，关闭思考，输出上限 26000 token。将完整转写或 [大纲](notebench/outlines.csv) 按 verify_prompts 拼入 [提示词](notebench/prompt.txt)。未专门要求绘图。原生组采用同模型与 NotesPipeline，分段 600 秒、重叠 60 秒、最多审阅 10 轮。仅大纲同时关闭分段。归档稿保留历史设置，2 节启用分段、7 节存在语音识别部分降级。单评委在已有样本上调整量表后重评，未独立校准。已有审阅、用量及归档插图记录直接复用。

## 复核索引

CSV 数字串按文本读取以保留前导零。行号从 1 起算，0 为未找到支持。按 lesson 和 method 关联。

- [课堂要求](notebench/anchors.csv) 每课 20 项。S 为语音，V 为板书转写，second 为记录起始秒，third 为时间段。full 指定满分细节。[逐稿评分](notebench/scores.csv) 中 core、example、board 依次为 12、4、4 项原分。locations 前 6 个行号各定位一对核心要求，后 8 个逐项定位，是检索起点。teaching 四位按组织、复现、自学、密度排列。
- [抽检](notebench/audit.csv) 每稿 10 层，每层 3 个普通窗口（random）和 1 个高风险窗口（risk）。line 为中心行，size 为本层候选数。grades 依次诊断准确、推理、条件和符号。severity 为 C 严重、M 重大、m 轻微、s 表达、OK 未见问题，区分大小写。每窗只按最高严重度计一次损失。普通组按层加权计 20 分，专项十处均无 C/M 再得 5 分。篇级规则为观察结果后的探索性修订，表中另列 0、2.5、5 分敏感性。均为单评委对抽取窗口的判断。
- [拓展](notebench/extensions.csv) 每行一个独立块，记录起始行和内容摘要指纹。已有判据成立时保留，教学价值根据新增内容复核。
- [任务](imagebench/tasks.csv) 按课内行序关联 [视觉判分](imagebench/evidence.csv) 中三个定位行及三组四位数。各组按覆盖、结构、正确、可读排列。另见 [插图](imagebench/scores.csv)，recognizable、aligned 独立判定，detail 从 2 到 0 为未见问题、局部疑点、明确错误。
- [审阅](agentbench/reviews.csv) 的 run 为前轮，finding 为意见序号，核查首条可定位的知识稿学科问题。before、after 定位问题，control 两列定位对照，修复包括局部记号补全。[用量](agentbench/usage.csv) 按每百万 token 缓存命中 0.04 元、未命中 2 元、输出 8 元估价，含返回用量的重试。
