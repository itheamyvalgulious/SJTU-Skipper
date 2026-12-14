先从 manim 显式导入 Scene 和所需对象，再从 lecture_layout 显式导入 setup 和所需布局工具、颜色常量．不得使用通配符导入．
construct 第一条语句调用 setup(self, font=实际环境字体)；不得覆盖背景或画幅。
使用固定语义色 PRIMARY/RESULT/FOCUS/ERROR/MUTED/FOREGROUND，不另设主题或十六进制颜色。
接口：title(中文标题)；row(*对象,width=12.8,gap=.28) 横排；stack(*对象,width=12.8,height=5.3,gap=.32) 纵排；labelled(文字对象,完整公式对象,width=6.1) 将说明放在公式上方；place(对象,region='body'/'left'/'right'/'title') 放入安全区；fit(对象,width,height) 只适度缩小，过密则报错，应换行/分步；clear_body(self,标题对象) 清理上一 beat 对象及 updater。
对标题、标签与公式使用这些工具；完整公式内部让 LaTeX 排版，不逐字符猜坐标。先排列再整体定位；随后移动/变换仍需保证间距。标签不可压住曲线、箭头或其他标签。底部 y<-2.72 留给字幕。复杂图形与有教学意义的动画仍自由实现。
修复仅局部修改问题对象，保留正确代码、数学内容、cue 和阅读时长。stage=VISUAL 时仅修复影响理解的严重视觉问题．不得删除数学前提．
