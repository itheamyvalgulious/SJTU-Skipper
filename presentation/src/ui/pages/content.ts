/* ==========================================================================
   ui-pages 组的全部文案与数字（改这里即可改演示内容）
   --------------------------------------------------------------------------
   数字来源见 presentation/docs/content.md：
   - 课堂构成：main.pdf 第 1 节（2 小时 = 120 min 的四段划分）；
   - STT：ppt/speed.png 表格；GPU 卡片数字由用户确认（4080S 沿用本机实测 43.69×，
     GTX 1650 为「实时 2 倍」）；
   - 使用数据：data/agent 统计（供地球步骤复用）。
   ========================================================================== */

export const BRAND = {
  name: 'SJTU-Skipper',
  tagline: '学习，不止课堂一种方式',
  members: ['孔德玮', '颜祖一', '张霁帆', '亓一臣'],
  org: '上海交通大学',
  year: '2026',
} as const;

/* --------------------------------------------------------------------------
   封面
   -------------------------------------------------------------------------- */
export const COVER = {
  eyebrow: 'SJTU · 学习智能体',
  title: BRAND.name,
  subtitle: BRAND.tagline,
  membersLabel: '成员',
  hint: '课堂录播 → 知识笔记 → 一个良性循环',
} as const;

/* --------------------------------------------------------------------------
   导言页：Skipper 词义解释（页面正中央只放词典释义卡 + 点睛句）
   -------------------------------------------------------------------------- */
export const INTRO = {
  word: 'Skipper',
  phonetic: '/ˈskɪpər/',
  pos: 'n.',
  senses: [
    { mark: '①', text: '船长 —— 掌握方向的人' },
    { mark: '②', text: '队长 —— 带领你学习的队长' },
  ],
  punch: '跳过课堂，直接吸收知识。',
} as const;

/* --------------------------------------------------------------------------
   需求页：世界需要一个 SJTU-Skipper
   -------------------------------------------------------------------------- */
export interface CompositionSegment {
  id: string;
  /** 轴上的短名 */
  label: string;
  /** 完整说明 */
  detail: string;
  /** 占比（0–1） */
  share: number;
  /** 折算分钟 */
  minutes: number;
  /** 信息密度档位 */
  density: 'low' | 'mid' | 'high';
}

export const CLASS_TOTAL_MINUTES = 120;

export const CLASS_COMPOSITION: CompositionSegment[] = [
  {
    id: 'chat',
    label: '闲聊',
    detail: '与课程主线无关的闲聊与个人经验分享',
    share: 0.15,
    minutes: 18,
    density: 'low',
  },
  {
    id: 'repeat',
    label: '教材复述',
    detail: '自主学习即可掌握的基础内容 / 教材原文直接复述',
    share: 0.4,
    minutes: 48,
    density: 'low',
  },
  {
    id: 'wait',
    label: '超前等待',
    detail: '学生理解进度超前于授课节奏的被动等待',
    share: 0.3,
    minutes: 36,
    density: 'mid',
  },
  {
    id: 'core',
    label: '核心信息',
    detail: '真正需要重点获取的核心考核通知 + 未掌握关键知识点',
    share: 0.15,
    minutes: 18,
    density: 'high',
  },
];

export const NEED = {
  badge: '背景',
  path: '笔记 · 总纲 / 第 2 页',
  title: '世界需要一个 SJTU-Skipper',
  lead: '一节 2 小时的理论课，时间并不是均匀地有价值。',
  chartTitle: '课堂时间构成',
  chartUnit: '2 小时 = 120 min',
  bracketLow: '低信息密度 · 102 min',
  bracketHigh: '核心信息 · 18 min',
  conclusion: '2 小时全程跟听，真正的核心收益约 18 分钟。',
  conclusionSource: '— 项目调研',
  voices: [
    { id: 'v1', text: '喜欢自学，自学比老师讲得快。', tag: '学生心声 · 01' },
    { id: 'v2', text: '不想自己记笔记。', tag: '学生心声 · 02' },
    { id: 'v3', text: '怎么早八又睡过了。', tag: '学生心声 · 03' },
  ],
  page: '02 — 03',
} as const;

/* --------------------------------------------------------------------------
   循环页：一个良性循环的学习方式
   -------------------------------------------------------------------------- */
export const CYCLE = {
  badge: '方法',
  path: '笔记 · 总纲 / 第 3 页',
  title: '一个良性循环的学习方式',
  lead: '我们不仅要做一个 agent，更要给出一种可以持续运转的学习方式。',
  points: [
    {
      id: 'class',
      title: '用 Skipper 提高课堂利用率',
      text: '把课堂压缩成你真正需要的那部分，用 50% 的时间学习 100% 的内容。',
    },
    {
      id: 'explore',
      title: '剩下 50% 交给探索性任务',
      text: '超前学习、写作业、做项目——这些才是课堂替代不了的成长。',
    },
    {
      id: 'faster',
      title: '预习与超前，让吸收越来越快',
      text: '下一节课你更快理解老师的内容，循环自己转起来。',
    },
  ],
  keyNumber: '50%',
  keyNumberCaption: '的时间，学完 100% 的内容',
  ringCenter: '良性循环',
  ringCenterSub: '越转越快',
  nodes: [
    { id: 'n-class', title: '课堂 50%', sub: '利用率拉满' },
    { id: 'n-explore', title: '探索 50%', sub: '超前·作业·项目' },
    { id: 'n-prep', title: '预习与超前', sub: '下节课前先走一步' },
    { id: 'n-absorb', title: '吸收更快', sub: '同样的课更快懂' },
  ],
  footnote: '同样一节课，第二次走进教室时，你已经站在更前面。',
  page: '03 — 03',
} as const;

/* --------------------------------------------------------------------------
   老师的 PPT（3D 教室幕布 + DOM 版）
   -------------------------------------------------------------------------- */
export const TEACHER_SLIDE = {
  kicker: 'SJTU-Skipper · 讨论',
  pageNo: '07',
  pageTotal: '12',
  title: 'SJTU-Skipper 不是什么',
  items: [
    {
      no: '01',
      title: '不是取代老师',
      body: '经过长期探索，AI 在规划知识点、判断哪里难以理解等方面，仍有明显不足。',
    },
    {
      no: '02',
      title: '不是一条更正确的路',
      body: '这只是一条不同的路，只适合一部分人。',
    },
    {
      no: '03',
      title: '这条路存在',
      body: '所以我们要把它走出来',
    },
  ],
  footer: 'SJTU-Skipper · 学习，不止课堂一种方式',
} as const;

/* --------------------------------------------------------------------------
   Manim 视频页
   -------------------------------------------------------------------------- */
export interface ManimLecture {
  id: string;
  label: string;
  /** 已发布讲义选择器里的名字 */
  selectLabel: string;
  /** 右栏课程切换胶囊上的短名 */
  pillLabel: string;
  status: 'published';
  source: string;
  duration: string;
  statement: string;
}

export interface ManimClip {
  id: string;
  lecture: string;
  /** 高光片段标题 */
  title: string;
  /** 原视频中的时间段（用于字幕标注） */
  range: string;
  src: string;
  poster: string;
  /** 片段时长（秒） */
  seconds: number;
}

export const MANIM_INTRO = {
  title: 'Manim 视频',
  lead: '把抽象的概念变成会动的图。',
  lectureField: '已发布讲义',
  generateLabel: '生成精简视频',
  refreshLabel: '刷新',
  generatingStatus: '生成中',
  generatingElapsed: '已用 {n} 秒',
  progressLabel: '渲染进度',
  logTitle: '生成日志',
  previewTitle: '视频预览',
  previewLead: 'Manim 视频：把抽象的概念变成会动的图。',
  previewNote: '12 个镜头 · 约 4 分钟成片 · 中文字幕',
} as const;

export const MANIM_LECTURES: ManimLecture[] = [
  {
    id: 'class:93330',
    label: '复分析 · Laurent 级数',
    selectLabel: '复分析 11-23 15:55-17:45 录播',
    pillLabel: '复分析',
    status: 'published',
    source: 'class:93330 · lecture:13',
    duration: '4:00',
    statement: '唯一性、主要部分与分域展开',
  },
  {
    id: 'class:93331',
    label: '泛函分析 · δ 函数',
    selectLabel: '泛函分析 12-09 07:55-09:45 录播',
    pillLabel: '泛函分析',
    status: 'published',
    source: 'class:93331 · lecture:09',
    duration: '4:57',
    statement: 'δ 函数的泛函观点与逼近列',
  },
];

/** 高光片段（时间点由主控从 docs/manim-contact/ 拼图挑选）。 */
export const MANIM_CLIPS: ManimClip[] = [
  {
    id: 'laurent-1',
    lecture: 'class:93330',
    title: '为什么需要 Laurent 级数',
    range: '00:07 – 00:17',
    src: 'assets/video/clips/laurent-1.mp4',
    poster: 'assets/video/clips/thumbs/laurent-1.jpg',
    seconds: 10,
  },
  {
    id: 'laurent-2',
    lecture: 'class:93330',
    title: '围道积分与系数公式',
    range: '00:35 – 00:45',
    src: 'assets/video/clips/laurent-2.mp4',
    poster: 'assets/video/clips/thumbs/laurent-2.jpg',
    seconds: 10,
  },
  {
    id: 'laurent-3',
    lecture: 'class:93330',
    title: '主要部分 / 正则部分',
    range: '01:08 – 01:18',
    src: 'assets/video/clips/laurent-3.mp4',
    poster: 'assets/video/clips/thumbs/laurent-3.jpg',
    seconds: 10,
  },
  {
    id: 'laurent-4',
    lecture: 'class:93330',
    title: 'Casorati–Weierstrass 定理',
    range: '03:00 – 03:08',
    src: 'assets/video/clips/laurent-4.mp4',
    poster: 'assets/video/clips/thumbs/laurent-4.jpg',
    seconds: 8,
  },
  {
    id: 'delta-1',
    lecture: 'class:93331',
    title: '从卷积到 δ 逼近',
    range: '00:03 – 00:12',
    src: 'assets/video/clips/delta-1.mp4',
    poster: 'assets/video/clips/thumbs/delta-1.jpg',
    seconds: 9,
  },
  {
    id: 'delta-2',
    lecture: 'class:93331',
    title: 'φ_ε 逼近 δ：尖峰变窄变高',
    range: '01:08 – 01:18',
    src: 'assets/video/clips/delta-2.mp4',
    poster: 'assets/video/clips/thumbs/delta-2.jpg',
    seconds: 10,
  },
  {
    id: 'delta-3',
    lecture: 'class:93331',
    title: '阶梯函数的磨光',
    range: '02:13 – 02:21',
    src: 'assets/video/clips/delta-3.mp4',
    poster: 'assets/video/clips/thumbs/delta-3.jpg',
    seconds: 8,
  },
  {
    id: 'delta-4',
    lecture: 'class:93331',
    title: '高维：球特征函数与径向核',
    range: '04:30 – 04:38',
    src: 'assets/video/clips/delta-4.mp4',
    poster: 'assets/video/clips/thumbs/delta-4.jpg',
    seconds: 8,
  },
];

/** 生成日志（阶段名取自真实 ManimLog.titles，时间线压缩到约 3 秒）。 */
export const MANIM_LOG_LINES = [
  { at: '00:02', stage: '梳理大纲', text: 'lecture:13 → 12 个知识块，4 个待讲主题' },
  { at: '00:07', stage: '规划分镜', text: '生成 12 个镜头脚本，预计成片 4:00' },
  { at: '00:19', stage: '生成代码', text: 'scene_01 … scene_12 · manim 代码就绪' },
  { at: '00:41', stage: '审阅画面', text: '逐镜头检查排版，修正 2 处公式重叠' },
  { at: '01:06', stage: '渲染预览', text: '720p · 12/12 镜头通过' },
  { at: '01:32', stage: '渲染成片', text: '1080p60 · 12/12 镜头完成' },
  { at: '01:44', stage: '合成视频', text: 'manim-laurent.mp4 · 240.05 s · 字幕对齐' },
  { at: '01:46', stage: '验收视频', text: '通过 · 已发布到 Manim 视频页' },
] as const;

/* --------------------------------------------------------------------------
   本地算力 / STT
   -------------------------------------------------------------------------- */
export interface SttVariant {
  id: string;
  label: string;
  elapsed: number;
  inputSpeedup: number;
  effectiveSpeedup: number;
  vramMiB: number;
}

export const STT = {
  title: '利用本地算力',
  lead: '对高成本的 STT，用户可以选择本地部署，利用本地 GPU。',
  leadNote: '只统计 model.transcribe() 的实际耗时，不计模型冷启动。',
  variants: [
    { id: 'none', label: '第 1 次', elapsed: 37.086, inputSpeedup: 43.69, effectiveSpeedup: 34.53, vramMiB: 21234 },
    { id: 'lexicon', label: '第 2 次', elapsed: 37.189, inputSpeedup: 43.57, effectiveSpeedup: 34.43, vramMiB: 21234 },
    { id: 'topic', label: '第 3 次', elapsed: 37.004, inputSpeedup: 43.78, effectiveSpeedup: 34.61, vramMiB: 21234 },
  ] satisfies SttVariant[],
  tableTitle: '三次测量',
  tableHead: ['次数', '转写耗时', '输入处理速度', '有效语音速度', '显存峰值'],
  hero: {
    elapsedLabel: '实际耗时（三次均值）',
    elapsed: 37.093,
    inputLabel: '输入总长',
    input: 1620.136,
    effectiveLabel: '有效语音',
    effective: 1280.512,
    speedupLabel: '输入实时倍率（三次均值）',
    speedup: 43.68,
  },
  effectiveNote: '输入含重复的重叠语音与补入的静音；有效语音为扣除重复与静音后的原始片段。',
  gpus: [
    {
      id: '1650',
      name: 'GTX 1650',
      multiple: 2,
      caption: '1 秒处理 2 秒语音',
      note: '',
      tone: 'slow',
    },
    {
      id: '4080s',
      name: 'RTX 4080 SUPER',
      multiple: 43.68,
      caption: '1 秒处理 43.68 秒语音',
      note: '',
      tone: 'fast',
    },
  ],
  chart: {
    title: '实时倍率对比',
    referenceLabel: '1× 实时',
    axisLabel: '倍实时',
    max: 50,
  },
  compareTitle: 'GTX 1650 vs RTX 4080 SUPER',
} as const;

/* --------------------------------------------------------------------------
   学期总复习文稿（阅读器）
   -------------------------------------------------------------------------- */
export const REVIEW_DOC = {
  title: '初等数论 · 学期总复习',
  badge: '总纲',
  path: '课程 / 初等数论 / 学期复习',
  subtitle: '3.6 一次同余方程 · 3.7 中国剩余定理',
  meta: ['知识块 04', 'KaTeX 公式', '节选自 115 KB 总纲', '定理 → 证明 → 例题'],
  fullscreen: '全屏',
  close: '关闭',
  source: 'assets/content/review-section.md',
} as const;

/* --------------------------------------------------------------------------
   Thanks
   -------------------------------------------------------------------------- */
export const THANKS = {
  title: 'Thanks',
  sub: 'SJTU-Skipper · 学习，不止课堂一种方式',
  members: BRAND.members,
} as const;

/* --------------------------------------------------------------------------
   使用数据（后续“地球”步骤复用；来自 data/agent 统计，见 content.md §3/§4）
   -------------------------------------------------------------------------- */
export const USAGE = {
  fullNotes: 24,
  courses: 7,
  chunkNotes: 119,
  transcriptHours: 34.4,
  /** 口径 A：实际记录均值 1370 万 token/节 × 24 */
  tokens: 329_000_000,
  tokensLabel: '约 3.3 亿',
  tokenPerClass: 13_700_000,
} as const;
