# Manim 视频

在「视图 → Manim 视频」中选择已发布的知识讲义，点击「生成精简视频」．在任务队列中查看进度或取消生成．中断后再次生成，可复用已完成的分镜和镜头．生成成功后，在同一页面播放视频和同步字幕．

在「个人设置 → LLM」中为「Manim 视频」选择模型．支持图像输入的模型可以审阅渲染截图．仅支持文本的模型会跳过截图审阅，页面会显示质量提示数量．

项目的 Nix 开发环境提供渲染依赖．在常规 Linux 系统上手动配置时，安装 Bubblewrap、util-linux、FFmpeg、fontconfig、Noto Sans CJK SC、TeX Live（含 Manim 默认模板所需的宏包和 dvisvgm）和 Manim CE．如果单独安装了 Manim 虚拟环境，启动应用前把该环境的 bin 目录加入 PATH．
