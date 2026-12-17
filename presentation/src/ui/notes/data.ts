/* 演示课次数据（数学分析（荣誉）III · 12-09）。
 * 原始文件在 public/assets/content/demo-class/，这里只引入笔记视图需要的片段。
 */
import knowledgeRaw from '../../../public/assets/content/demo-class/note_knowledge.md?raw';
import gossipRaw from '../../../public/assets/content/demo-class/note_gossip.md?raw';
import noticeRaw from '../../../public/assets/content/demo-class/note_notice.md?raw';
import chunk0Raw from '../../../public/assets/content/demo-class/chunks/0000/note_knowledge.md?raw';
import chunk1Raw from '../../../public/assets/content/demo-class/chunks/0001/note_knowledge.md?raw';
import chunk2Raw from '../../../public/assets/content/demo-class/chunks/0002/note_knowledge.md?raw';
import outlineJson from '../../../public/assets/content/demo-class/outline.json';
import supplementsJson from '../../../public/assets/content/demo-class/supplements.json';

export const CLASS_META = {
  course: '数学分析（荣誉）III',
  label: '12-09 实时直播',
  classId: '93331-20261209-0755',
  durationSeconds: 6593.5,
  chunkSeconds: 600,
} as const;

export const knowledgeMarkdown = knowledgeRaw;
export const gossipMarkdown = gossipRaw;
export const noticeMarkdown = noticeRaw;

export interface OutlineBlock {
  block_id: string;
  kind: 'theorem' | 'example' | 'remark' | 'proof' | string;
  section: string;
  title: string;
  span: string;
  summary: string;
}

export const outlineBlocks = (outlineJson as { blocks: OutlineBlock[] }).blocks;
export const outlineBySection = groupBy(outlineBlocks, (block) => block.section);

function groupBy<T>(items: T[], key: (item: T) => string): Map<string, T[]> {
  const map = new Map<string, T[]>();
  for (const item of items) {
    const k = key(item);
    const list = map.get(k);
    if (list) list.push(item);
    else map.set(k, [item]);
  }
  return map;
}

export interface RawSupplement {
  item_id: string;
  block_id: string;
  mode: string;
  anchor: string;
  rendered: string;
  empty: boolean;
}

export const rawSupplements = supplementsJson as RawSupplement[];

export type SupplementKind = 'method' | 'counterexample' | 'connection';

export interface SupplementSpec {
  id: string;
  kind: SupplementKind;
  kindLabel: string;
  title: string;
  intro: string;
  markdown: string;
  sourceBlock: string;
}

export const SUPPLEMENT_KIND_LABEL: Record<SupplementKind, string> = {
  method: '更易理解的方法',
  counterexample: '反例 / 正例',
  connection: '与前序课的联系',
};

function supplementById(id: string): RawSupplement {
  const item = rawSupplements.find((entry) => entry.item_id === id);
  if (!item) throw new Error(`[notes] supplements.json 缺少 ${id}`);
  return item;
}

function unwrapFill(rendered: string): string {
  return rendered
    .replace(/^\s*:::[ \t]*fill[^\n]*\n?/, '')
    .replace(/\n?:::[ \t]*\s*$/, '')
    .trim();
}

function supplement(
  id: string,
  kind: SupplementKind,
  title: string,
  intro: string,
): SupplementSpec {
  const raw = supplementById(id);
  return {
    id,
    kind,
    kindLabel: SUPPLEMENT_KIND_LABEL[kind],
    title,
    intro,
    markdown: unwrapFill(raw.rendered),
    sourceBlock: raw.block_id,
  };
}

/** 课堂上“主动补充”的三类代表：方法 / 反例正例 / 与前序课的联系。 */
export const curatedSupplements: SupplementSpec[] = [
  supplement(
    'sup_01',
    'method',
    '反方向三角不等式：拆成两步就清楚了',
    '从三角不等式出发，交换 $x,y$ 再加一次——不用背结论。',
  ),
  supplement(
    'sup_02',
    'connection',
    'Cauchy–Schwarz：前序课就有的工具',
    '欧氏范数的三角不等式不必重证，平方展开后回到前一阶段学过的 Cauchy–Schwarz。',
  ),
  supplement(
    'sup_03',
    'counterexample',
    '单射 ⇔ 列满秩：方阵与非方阵要分开',
    '把“值域等于 $\\mathbb{R}^m$”当条件时，先看 $n$ 与 $m$ 是否相等——这正是容易写反的地方。',
  ),
];

export interface SegmentSpec {
  /** 1-based，与界面上的“第 n 段”一致，也是 data-anchor="seg-n" 的 n */
  no: number;
  start: number;
  end: number;
  title: string;
  status: 'published' | 'generating' | 'queued';
  markdown?: string;
}

/** 分段列表：第 2 段对应 chunk 0001（10:00–20:00，含真实笔记与 ::: fill）。 */
export const segments: SegmentSpec[] = [
  {
    no: 1,
    start: 0,
    end: 600,
    title: '上一章回顾与本章目标',
    status: 'published',
    markdown: chunk0Raw,
  },
  {
    no: 2,
    start: 600,
    end: 1200,
    title: '赋范空间与线性映射',
    status: 'published',
    markdown: chunk1Raw,
  },
  {
    no: 3,
    start: 1200,
    end: 1800,
    title: '线性映射与算子范数',
    status: 'generating',
    markdown: chunk2Raw,
  },
  {
    no: 4,
    start: 1800,
    end: 2400,
    title: '单射、满秩与反例',
    status: 'queued',
  },
  {
    no: 5,
    start: 2400,
    end: 3000,
    title: '算子范数的计算',
    status: 'queued',
  },
];

export function segmentByNo(no: number): SegmentSpec | undefined {
  return segments.find((segment) => segment.no === no);
}

export const NOTICE_SUMMARY = [
  {
    key: 'homework',
    title: '作业',
    icon: 'file' as const,
    body: '课后自行验证非线性算子 $\\overline{T}x=\\int_a^t x^2(s)\\,ds$ 的 Fréchet 可微性，重点算清线性主部的有界性与余项估计。',
    meta: '1 条 · 老师要求“大家自己回去算一算”',
  },
  {
    key: 'exam',
    title: '考试',
    icon: 'book' as const,
    body: '本节未提及考试安排。',
    meta: '0 条 · 继续留意后续课次',
  },
  {
    key: 'schedule',
    title: '课程安排',
    icon: 'clock' as const,
    body: '讲完 Fréchet 可微性例题后下课。',
    meta: '1 条变动 · 无调课',
  },
];

export const GOSSIP_SUMMARY = [
  {
    key: 'position',
    title: '课程定位与对比',
    body: '把连续、可微移植到一般赋范空间，以应用为主线；泛函分析走公理化体系，两条路不同但概念相通。',
    quote: '“把驻点思想推广到函数空间，就是欧拉–拉格朗日方程。”',
  },
  {
    key: 'pace',
    title: '讲课节奏与板书处理',
    body: '上界放缩不难就不逐条抄；矩阵与线性映射的对应属于常识，跳过。时间留给难点。',
    quote: '“这下面我就不写了，不去浪费大家时间。”',
  },
  {
    key: 'interaction',
    title: '课堂互动',
    body: '用追问逼学生动手检验定义；下课前也诚实地说累了。',
    quote: '“你累了吗？我累了。”“那怎么办？下课呗。”',
  },
];

export const KNOWLEDGE_STATS = [
  { value: '15', label: '个知识块' },
  { value: '110 min', label: '课堂时长' },
  { value: '7', label: '项主动补充' },
  { value: '3 类', label: '知识 / 通知 / 闲话' },
] as const;
