# LectureBench

SJTU-Skipper 课堂笔记评测。算法设计与分析、复分析、大学物理各 4 节完整课，原生消融取每科编号 01。见 [报告源码](doc/report.tex) 和 [自动生成的表格](doc/results.tex)。

| 模块 | 评测材料 | 比较方式 |
| --- | --- | --- |
| [NoteBench](notebench/) | 12 节 × 3 组 | 归档正式稿、课堂直出、大纲直出，按课配对 |
| [AgentBench](agentbench/) | 3 节 × 5 种配置，复用同课直出 | 完整、关审阅、关分段、去板书、仅大纲，另核查 11 对版本 |
| [ImageBench](imagebench/) | 归档稿引用的 54 张 SVG | 主题识别、图文一致、可见细节 |

## 复算

在项目根目录执行，使用 Python 3.11+ 标准库。前两条命令离线复算并核对表格，最后一条使用带 ctex 的 TeX Live 编译 PDF。

```bash
python3 -m benchmarks.lecturebench
python3 -m unittest benchmarks.lecturebench.test_benchmark
(cd benchmarks/lecturebench/doc && xelatex -halt-on-error report.tex)
```

单独解压时，在 lecturebench 的父目录运行 `python3 -m lecturebench` 和 `python3 -m unittest lecturebench.test_benchmark`。加 `--write` 可重建报告表格，需另核对正文。持有私有导出时可用 `--verify /path/to/Full3` 核验稿件指纹、提示词、时间戳、抽样行、拓展、审阅配对和插图。提交包只含评分与定位信息，不能独立重新判分或生成稿件。

## 数据与评分

- 直出采用 DeepSeek Flash，温度 0，关闭思考，输出上限 26000 token。[共同提示词](notebench/prompt.txt) 按 [验证函数](notebench/__init__.py) 拼入完整转写或 [大纲](notebench/outlines.csv)。原生组采用同模型和 NotesPipeline，分段 600 秒、重叠 60 秒、最多审阅 10 轮。仅大纲同时关闭分段。归档稿保留历史配置，其中 2 节启用分段、7 节语音识别部分降级。
- [课堂要求](notebench/anchors.csv) 每课 20 项，S、V 表示讲授和板书转写，second、third 为起始秒和时段，visual 指定表达任务。转写可能有误，两种来源可以重叠。量表在初步分析后固定。Codex 单评委已见过部分材料，无独立盲评或人工校准。
- [逐稿评分](notebench/scores.csv) 包含全部 51 份稿件。数字串按文本读取。core、example、board 顺次对应 12、4、4 项，除以 2 得支持分。locations 前 6 个行号各定位相邻两条核心要求的相关段落，后 8 个逐项定位。行号从 1 开始，0 表示未找到支持。
- sample 为三处正文抽检行，结合邻近完整推导判断。audit 每两位为准确性、条件符号，除以 2 换算。flags 首位对应抽检序号，E/G/N/P/S 分别指错误、推导缺口、符号不清、缺前提、课堂归因缺依据。教学三项各 1–5 分，1 表示断裂、仅结论或严重重复，3 表示主线可循但有缺口，5 表示衔接清楚、推导完整或紧凑。visual 四位按覆盖、一致、正确、可读排列，除以 2 换算。
- [拓展](notebench/extensions.csv) 按独立块评准确、相关和教学价值。准确性按错误、局部问题、未见实质错误记 0/1/2，相关性按离题、间接、直接记 0/1/2。教学价值和权重见报告。无块记零，另报缺失数。
- [审阅](agentbench/reviews.csv) 以 run 为前一轮，finding 为选中意见的序号。取首条可定位的知识稿学科意见，跳过图源、排版与出处位置。before、after 为问题行号，control 两列定位对照，修复包括局部记号补全。[用量](agentbench/usage.csv) 按每百万 token 缓存命中 0.04 元、未命中 2 元、输出 8 元估价。
- [插图](imagebench/scores.csv) 中 recognizable、aligned 为两项独立的二元判断，detail 的 2、1、0 分别对应未见明显问题、局部疑点和明确错误。
