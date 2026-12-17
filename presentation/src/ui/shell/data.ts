/* 演示数据：课程树与 demo 课次（来源 data/agent 真实 meta + content.md §5）。 */

export type ClassStatus = 'running' | 'done' | 'idle' | 'live';

export interface CourseClassNode {
  id: string;
  /** 课次标签，如 12-09 07:55-09:45 直播 */
  label: string;
  /** 副标题，如 2 节, 东中院2-106 */
  subtitle: string;
  status?: ClassStatus;
}

export interface CourseNode {
  id: string;
  name: string;
  /** 如 2026-2027 Fall, 崔振 */
  subtitle: string;
  classes: CourseClassNode[];
  defaultOpen?: boolean;
}

export const DEFENSE_COURSE_ID = 'defense';
export const DEMO_COURSE_ID = '93331';

export const DEFENSE_CLASS = {
  id: 'defense-main',
  courseId: DEFENSE_COURSE_ID,
  courseName: 'SJTU-Skipper 答辩',
  label: '答辩主线 · 正在进行',
  subtitle: '2026 · 演示',
} as const;

export const DEMO_CLASS = {
  id: '93331-20261209-0755',
  courseId: DEMO_COURSE_ID,
  courseName: '数学分析（荣誉）III',
  label: '12-09 07:55-09:45 直播',
  title: '数学分析（荣誉）III 12-09 07:55-09:45 直播',
  durationSeconds: 6593.522,
  durationLabel: '1:49:53',
  chunks: 12,
  mediaSize: '1.5GB',
} as const;

export const COURSES: CourseNode[] = [
  {
    id: DEFENSE_COURSE_ID,
    name: 'SJTU-Skipper 答辩',
    subtitle: '2026 · 演示',
    defaultOpen: true,
    classes: [
      {
        id: DEFENSE_CLASS.id,
        label: DEFENSE_CLASS.label,
        subtitle: DEFENSE_CLASS.subtitle,
        status: 'live',
      },
    ],
  },
  {
    id: DEMO_COURSE_ID,
    name: '数学分析（荣誉）III',
    subtitle: '2026-2027 Fall',
    classes: [
      { id: DEMO_CLASS.id, label: DEMO_CLASS.label, subtitle: '2 节, 东中院2-106', status: 'live' },
      { id: '93331-20261207-0755', label: '12-07 07:55-09:45 录播', subtitle: '2 节, 东中院2-106', status: 'done' },
      { id: '93331-20261202-0755', label: '12-02 07:55-09:45 录播', subtitle: '2 节, 东中院2-106', status: 'done' },
      { id: '93331-20261130-0755', label: '11-30 07:55-09:45 录播', subtitle: '2 节, 东中院2-106', status: 'done' },
      { id: '93331-20261125-0755', label: '11-25 07:55-09:45 录播', subtitle: '2 节, 东中院2-106', status: 'done' },
      { id: '93331-20261123-0755', label: '11-23 07:55-09:45 录播', subtitle: '2 节, 东中院2-106', status: 'done' },
    ],
  },
  {
    id: '98447',
    name: '初等数论',
    subtitle: '2026-2027 Fall, 崔振',
    classes: [
      { id: '98447-20261209-0955', label: '12-09 09:55-11:50 录播', subtitle: '2 节, 东中院3-101', status: 'done' },
      { id: '98447-20261207-0755', label: '12-07 07:55-09:45 录播', subtitle: '2 节, 东中院3-101', status: 'done' },
    ],
  },
  {
    id: '93330',
    name: '复分析',
    subtitle: '2026-2027 Fall, 谢春景',
    classes: [
      { id: '93330-20261123-1555', label: '11-23 15:55-17:45 录播', subtitle: '2 节, 东中院2-106', status: 'done' },
      { id: '93330-20261116-1555', label: '11-16 15:55-17:45 录播', subtitle: '2 节, 东中院2-106', status: 'done' },
    ],
  },
  {
    id: '92001',
    name: '大学物理（荣誉）(2)',
    subtitle: '2026-2027 Fall, 刘当波',
    classes: [
      { id: '92001-20261208-1355', label: '12-08 13:55-15:45 录播', subtitle: '2 节, 上院213', status: 'done' },
    ],
  },
  {
    id: '92002',
    name: '动手学深度学习（Python）',
    subtitle: '2026-2027 Fall, 马征',
    classes: [
      { id: '92002-20261205-1555', label: '12-05 15:55-17:45 录播', subtitle: '2 节, 东中院1-204', status: 'done' },
    ],
  },
  {
    id: '92003',
    name: '多元统计',
    subtitle: '2026-2027 Fall, 任好洁',
    classes: [
      { id: '92003-20261203-0955', label: '12-03 09:55-11:50 录播', subtitle: '2 节, 下院105', status: 'done' },
    ],
  },
];

export function findCourseByClass(classId: string): CourseNode | undefined {
  return COURSES.find((course) => course.classes.some((c) => c.id === classId));
}

export const CLASS_STATUS_LABEL: Record<ClassStatus, string> = {
  running: '处理中',
  done: '已完成',
  idle: '未开始',
  live: '直播中',
};
