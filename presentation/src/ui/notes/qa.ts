/* 真实划词问答示例。
 * 优先读取 recorder 产出的 qa-real.json；文件不存在时回落到 qa 替代品
 * （初等数论 12-07 的交互式教学对话，manifest 已标注为替代品）。
 */
import substituteRaw from '../../../public/assets/content/demo-class/qa-substitute-teaching-98447-20261207.jsonl?raw';

export type QaExampleMode = 'instant' | 'research';
export type QaExampleMap = Record<QaExampleMode, QaExample>;

export interface QaExample {
  mode: QaExampleMode;
  quote: string;
  question: string;
  answer: string;
  summary: string;
  source: string;
  duration: string;
  real: boolean;
}

interface SubstituteLine {
  role?: string;
  text?: string;
  data?: { question?: string };
}

function clean(text: string): string {
  return text
    .replace(/\s+/g, ' ')
    .replace(/^#+\s*/, '')
    .trim();
}

function excerpt(text: string, max = 240): string {
  const value = clean(text);
  return value.length > max ? `${value.slice(0, max).trimEnd()}…` : value;
}

function readableSummary(text: string, max = 190): string {
  const plain = text
    .replace(/\$\$[\s\S]*?\$\$/g, ' ')
    .replace(/\$[^$]*\$/g, ' ')
    .replace(/\*\*|__|[*_#>`]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
  return excerpt(plain, max);
}

function parseSubstitutes(): QaExampleMap {
  let lines: SubstituteLine[] = [];
  try {
    lines = substituteRaw
      .split('\n')
      .filter((line) => line.trim())
      .map((line) => JSON.parse(line) as SubstituteLine);
  } catch {
    lines = [];
  }
  const pairs = lines.filter(
    (line) => line.role === 'assistant' && Boolean(line.data?.question) && Boolean(line.text),
  );
  const fallbackQuestion = '要让反证法重新运转，我们需要一个什么样的辅助对象？';
  const fallbackAnswer =
    '取区间 $[0,1]$，先放下 $\\pi$，写一个在端点都等于 $0$ 的多项式 $x(1-x)$，再乘上随 $n$ 增大而变小的因子。';
  const make = (line: SubstituteLine | undefined, mode: QaExampleMode): QaExample => ({
    mode,
    quote:
      mode === 'instant'
        ? '辅助对象要在区间上既受控、又能被反复积分、还给出整数'
        : '指数函数的幂级数展开中，分母是阶乘，后一项分母整除前一项分母',
    question: clean(line?.data?.question ?? fallbackQuestion),
    answer: excerpt(line?.text ?? fallbackAnswer),
    summary: readableSummary(line?.text ?? fallbackAnswer),
    source: '初等数论 12-07 · 教学对话（替代示例）',
    duration: mode === 'instant' ? '8.4s' : '23.6s',
    real: false,
  });
  return {
    instant: make(pairs[0], 'instant'),
    research: make(pairs[1] ?? pairs[0], 'research'),
  };
}

const FALLBACK = parseSubstitutes();

export function fallbackQaExamples(): QaExampleMap {
  return FALLBACK;
}

type UnknownRecord = Record<string, unknown>;

function pickFirst(data: unknown): UnknownRecord | null {
  if (Array.isArray(data)) return (data[0] as UnknownRecord) ?? null;
  if (!data || typeof data !== 'object') return null;
  const record = data as UnknownRecord;
  for (const key of ['items', 'qa_items', 'answers', 'questions', 'threads']) {
    const value = record[key];
    if (Array.isArray(value) && value.length) return value[0] as UnknownRecord;
  }
  return record;
}

function stringField(record: UnknownRecord, keys: string[]): string {
  for (const key of keys) {
    const value = record[key];
    if (typeof value === 'string' && value.trim()) return value;
  }
  return '';
}

function normalizeReal(data: unknown): QaExample | null {
  const record = pickFirst(data);
  if (!record) return null;
  const question = stringField(record, ['question', 'prompt', 'q']);
  const answer = stringField(record, ['answer_markdown', 'answer', 'response', 'markdown', 'a']);
  if (!question || !answer) return null;
  const quote = stringField(record, [
    'anchor_quote',
    'quote',
    'selected_text',
    'selection',
    'context',
  ]);
  const intensity = stringField(record, ['intensity', 'mode', 'kind']);
  const mode: QaExampleMode = intensity.includes('research') || intensity.includes('deep')
    ? 'research'
    : 'instant';
  const durationMs = Number(record.duration_ms ?? record.elapsed_ms ?? record.latency_ms ?? 0);
  const durationSeconds = Number(record.elapsed_seconds ?? 0);
  return {
    mode,
    quote: clean(quote) || '（引用原文未提供）',
    question: clean(question),
    answer: excerpt(answer, 280),
    summary: readableSummary(answer, 210),
    source: '本课实测问答',
    duration:
      durationMs > 0
        ? `${(durationMs / 1000).toFixed(1)}s`
        : durationSeconds > 0
          ? `${durationSeconds}s`
          : '即时',
    real: true,
  };
}

export async function loadQaExamples(): Promise<QaExampleMap> {
  try {
    const url = `${import.meta.env.BASE_URL}assets/content/demo-class/qa-real.json`;
    const response = await fetch(url, { cache: 'no-store' });
    if (!response.ok) return FALLBACK;
    const data: unknown = await response.json();
    if (!data || typeof data !== 'object') return FALLBACK;
    const record = data as UnknownRecord;
    const items = Array.isArray(record.items) ? record.items : [];
    const result: QaExampleMap = { ...FALLBACK };
    for (const item of items) {
      const normalized = normalizeReal(item);
      if (normalized) result[normalized.mode] = normalized;
    }
    return result;
  } catch {
    return FALLBACK;
  }
}
