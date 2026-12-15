import katex from "katex";
import { Marked } from "marked";

export interface RenderIssue {
  severity: "error" | "warning";
  code: string;
  line: number;
  message: string;
  snippet?: string;
}

export interface MarkdownRenderReport {
  file: string;
  ok: boolean;
  error_count: number;
  warning_count: number;
  truncated?: number;
  issues: RenderIssue[];
}

const MAX_ISSUES = 60;
const RAW_LATEX_LEAK_RE =
  /\\(?:pause|textbf\{|emph\{|begin\{|end\{|documentclass(?:\[|\{)|usepackage(?:\[|\{)|section\*?\{|subsection\*?\{|frame(?:\[|\{))/;

function lineNumberAt(text: string, offset: number): number {
  let line = 1;
  const limit = Math.max(0, Math.min(offset, text.length));
  for (let i = 0; i < limit; i += 1) {
    if (text[i] === "\n") line += 1;
  }
  return line;
}

function makeSnippet(text: string): string {
  const oneLine = text.replace(/\s+/g, " ").trim();
  return oneLine.length > 100 ? `${oneLine.slice(0, 97)}...` : oneLine;
}

function stripInlineCode(line: string): string {
  return line.replace(/`+[^`]*?`+/g, (match) => " ".repeat(match.length));
}

function stripCodeAndMath(line: string): string {
  const withoutCode = stripInlineCode(line);
  return withoutCode.replace(/(?<!\\)\$(?:\\.|[^$\\])*?\$/g, (match) => " ".repeat(match.length));
}

function extractInlineMathSpans(line: string): string[] {
  const cleaned = stripInlineCode(line);
  const spans: string[] = [];
  const re = /(?<!\\)\$([^$\n]+?)\$(?!\$)/g;
  for (const match of cleaned.matchAll(re)) {
    if (match[1]) spans.push(match[1]);
  }
  return spans;
}

function isTableSeparatorRow(trimmed: string): boolean {
  if (!trimmed.startsWith("|")) return false;
  const cells = trimmed.slice(1, trimmed.endsWith("|") ? -1 : undefined).split("|");
  return cells.length > 0 && cells.every((cell) => /^:?-{2,}:?$/.test(cell.trim()));
}

function runRenderPass(normalized: string, issues: RenderIssue[]): void {
  const footnotes = new Map<string, string>();
  let searchCursor = 0;

  const locateLine = (raw: string): number => {
    const idx = normalized.indexOf(raw, searchCursor);
    if (idx >= 0) {
      searchCursor = idx + Math.max(1, raw.length);
      return lineNumberAt(normalized, idx);
    }
    const fallback = normalized.indexOf(raw);
    return fallback >= 0 ? lineNumberAt(normalized, fallback) : 1;
  };

  const parser = new Marked({ gfm: true, breaks: false });
  parser.use({
    extensions: [
      {
        name: "footnoteDefinition",
        level: "block",
        start: (src) => src.search(/^\[\^[^\]]+\]:/m),
        tokenizer(src) {
          const match = /^\[\^([^\]]+)\]:[ \t]*(.*(?:\n(?:[ \t]{4}|\t).*)*)(?:\n|$)/.exec(src);
          if (!match) return;
          footnotes.set(match[1] ?? "", (match[2] ?? "").replace(/\n(?: {4}|\t)/g, "\n"));
          return { type: "footnoteDefinition", raw: match[0] };
        },
        renderer: () => "",
      },
      {
        name: "footnoteReference",
        level: "inline",
        start: (src) => src.indexOf("[^"),
        tokenizer(src) {
          const match = /^\[\^([^\]]+)\]/.exec(src);
          if (match) return { type: "footnoteReference", raw: match[0], label: match[1] };
        },
        renderer(token) {
          const label = String(token.label);
          return footnotes.has(label) ? `<sup>[${label}]</sup>` : token.raw;
        },
      },
      {
        name: "noteSupplement",
        level: "block",
        start: (src) => src.search(/^:::[ \t]*(?:fill|extra)(?:[ \t]+[^\n]*)?$/m),
        tokenizer(src) {
          const opening = /^:::[ \t]*(fill|extra)(?:[ \t]+([^\n]*?))?[ \t]*\n/.exec(src);
          if (!opening) return;
          let offset = opening[0].length;
          let fence = "";
          for (const line of src.slice(offset).split("\n")) {
            const marker = /^\s*(`{3,}|~{3,})/.exec(line)?.[1];
            if (marker) {
              if (!fence) fence = marker;
              else if (marker[0] === fence[0] && marker.length >= fence.length) fence = "";
            }
            if (!fence && /^:::[ \t]*$/.test(line)) {
              const text = src.slice(opening[0].length, offset);
              return {
                type: "noteSupplement",
                raw: src.slice(0, offset + line.length),
                kind: opening[1],
                title: (opening[2] ?? "").trim(),
                tokens: this.lexer.blockTokens(text),
              };
            }
            offset += line.length + 1;
          }
        },
        renderer(token) {
          return `<aside>${this.parser.parse(token.tokens ?? [])}</aside>`;
        },
      },
      {
        name: "noteFill",
        level: "inline",
        start: (src) => src.indexOf("{+"),
        tokenizer(src) {
          const match = /^\{\+((?:(?!\{\+)[\s\S])+?)\+\}/.exec(src);
          if (match?.[1]?.trim()) {
            return { type: "noteFill", raw: match[0], tokens: this.lexer.inlineTokens(match[1]) };
          }
        },
        renderer(token) {
          return `<mark>${this.parser.parseInline(token.tokens ?? [])}</mark>`;
        },
      },
      {
        name: "displayMath",
        level: "block",
        start: (src) => src.search(/\$\$|\\\[/),
        tokenizer(src) {
          const match = /^(?:\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\])[ \t]*(?:\r?\n|$)/.exec(src);
          if (match) {
            return { type: "displayMath", raw: match[0], text: match[1] ?? match[2] ?? "" };
          }
        },
        renderer(token) {
          const line = locateLine(String(token.raw ?? ""));
          const text = String(token.text ?? "");
          try {
            katex.renderToString(text, { displayMode: true, throwOnError: true, strict: "ignore" });
            return "<span data-math-ok></span>";
          } catch (error) {
            issues.push({
              severity: "error",
              code: "katex_error",
              line,
              message: error instanceof Error ? error.message : String(error),
              snippet: makeSnippet(text),
            });
            return "<span data-math-err></span>";
          }
        },
      },
      {
        name: "inlineMath",
        level: "inline",
        start: (src) => src.search(/\$|\\\(/),
        tokenizer(src) {
          const match = /^(?:\$([^$\n]+?)\$(?!\$)|\\\(([\s\S]+?)\\\))/.exec(src);
          if (match) {
            return { type: "inlineMath", raw: match[0], text: match[1] ?? match[2] ?? "" };
          }
        },
        renderer(token) {
          const line = locateLine(String(token.raw ?? ""));
          const text = String(token.text ?? "");
          try {
            katex.renderToString(text, { throwOnError: true, strict: "ignore" });
            return "<span data-math-ok></span>";
          } catch (error) {
            issues.push({
              severity: "error",
              code: "katex_error",
              line,
              message: error instanceof Error ? error.message : String(error),
              snippet: makeSnippet(text),
            });
            return "<span data-math-err></span>";
          }
        },
      },
    ],
  });

  let rendered = parser.parse(normalized, { async: false });
  if (footnotes.size > 0) {
    rendered += [...footnotes.values()]
      .map((content) => parser.parse(content, { async: false }))
      .join("\n");
  }
  const textHtml = rendered
    .replace(/<pre\b[\s\S]*?<\/pre>/gi, "\n")
    .replace(/<code\b[\s\S]*?<\/code>/gi, "");

  const leakedPatterns: Array<[RegExp, string]> = [
    [/\*\*[^<\n]{1,120}\*\*/g, "渲染结果残留未解析的加粗标记 **...**"],
    [/\$\$/g, "渲染结果残留未解析的行间公式定界符 $$"],
    [/\\\[|\\\]|\\\(|\\\)/g, "渲染结果残留 \\[/\\]/\\(/\\) 定界符"],
    [/\{\+|\+\}/g, "渲染结果残留未配对的课堂补充标记 {+ / +}"],
  ];
  for (const [pattern, desc] of leakedPatterns) {
    for (const match of textHtml.matchAll(pattern)) {
      const idx = match.index ?? 0;
      const snippet = makeSnippet(match[0]);
      const lineIdx = snippet ? Math.max(1, normalized.split("\n").findIndex((ln) => ln.includes(snippet)) + 1) : 1;
      if (idx >= 0) {
        issues.push({
          severity: "error",
          code: "unrendered_markdown",
          line: lineIdx,
          message: desc,
          snippet,
        });
      }
    }
  }

  for (const tableMatch of textHtml.matchAll(/<table\b[\s\S]*?<\/table>/gi)) {
    const tableHtml = tableMatch[0];
    const rowCounts: number[] = [];
    for (const rowMatch of tableHtml.matchAll(/<tr\b[\s\S]*?<\/tr>/gi)) {
      const cellMatches = rowMatch[0].match(/<(?:th|td)\b/gi);
      rowCounts.push(cellMatches ? cellMatches.length : 0);
    }
    const uniqueCounts = new Set(rowCounts);
    if (uniqueCounts.size > 1) {
      issues.push({
        severity: "error",
        code: "broken_table",
        line: 1,
        message: `Markdown 表格列数不一致（检测到每行单元格数：${[...uniqueCounts].join(" / ")}）`,
      });
    }
  }
}

function runHygienePass(normalized: string, issues: RenderIssue[]): void {
  const lines = normalized.split("\n");
  let fenceMarker = "";
  let fenceLine = 0;
  let inDisplayMath = false;
  let displayOpenLine = 0;
  let supplementOpenLine = 0;
  let inlineFillOpenLine = 0;
  const definedFootnotes = new Set<string>();
  const referencedFootnotes: Array<{ id: string; line: number }> = [];

  for (let i = 0; i < lines.length; i += 1) {
    const lineNum = i + 1;
    const rawLine = lines[i] ?? "";
    const trimmed = rawLine.trim();

    const fenceMatch = /^[ \t]*(`{3,}|~{3,})/.exec(rawLine);
    if (fenceMatch?.[1]) {
      const marker = fenceMatch[1];
      if (!fenceMarker) {
        fenceMarker = marker;
        fenceLine = lineNum;
        continue;
      }
      if (marker[0] === fenceMarker[0] && marker.length >= fenceMarker.length && trimmed === marker) {
        fenceMarker = "";
        fenceLine = 0;
        continue;
      }
    }
    if (fenceMarker) continue;

    // Track supplement blocks ::: fill / ::: extra and closing :::
    const supplementOpen = /^:::[ \t]*(?:fill|extra)(?:[ \t]+[^\n]*)?$/.exec(trimmed);
    if (supplementOpen) {
      if (inDisplayMath) {
        issues.push({
          severity: "error",
          code: "unbalanced_marker",
          line: lineNum,
          message: "行间公式 $$ 尚未闭合，不能开启 ::: 补充块",
          snippet: trimmed,
        });
      }
      if (supplementOpenLine > 0) {
        issues.push({
          severity: "error",
          code: "unbalanced_marker",
          line: lineNum,
          message: `存在嵌套的 ::: 补充块（外层开启于第 ${supplementOpenLine} 行）`,
          snippet: trimmed,
        });
      } else {
        supplementOpenLine = lineNum;
      }
      continue;
    }
    if (/^:::[ \t]*$/.test(trimmed)) {
      if (supplementOpenLine === 0) {
        issues.push({
          severity: "error",
          code: "unbalanced_marker",
          line: lineNum,
          message: "发现多余的闭合标记 :::，缺少对应的 ::: fill 或 ::: extra 开头",
          snippet: trimmed,
        });
      } else {
        supplementOpenLine = 0;
      }
      continue;
    }

    const lineNoCode = stripInlineCode(rawLine);
    const quoteStripped = lineNoCode.replace(/^(?:[ \t]*>[ \t]?)+/, "").trim();

    if (quoteStripped === "$$") {
      if (!inDisplayMath) {
        inDisplayMath = true;
        displayOpenLine = lineNum;
        const prev = i > 0 ? (lines[i - 1] ?? "").trim() : "";
        const prevClean = prev.replace(/^(?:[ \t]*>[ \t]?)+/, "").trim();
        const prevIsAllowed =
          i === 0 ||
          prevClean === "" ||
          /^:::[ \t]*(?:fill|extra)(?:[ \t]+[^\n]*)?$/.test(prevClean);
        if (!prevIsAllowed) {
          issues.push({
            severity: "error",
            code: "display_math_format",
            line: lineNum,
            message: "行间公式 $$ 前后须保留空行",
            snippet: makeSnippet(prev),
          });
        }
      } else {
        inDisplayMath = false;
        displayOpenLine = 0;
        const next = i + 1 < lines.length ? (lines[i + 1] ?? "").trim() : "";
        const nextClean = next.replace(/^(?:[ \t]*>[ \t]?)+/, "").trim();
        const nextIsAllowed =
          i === lines.length - 1 ||
          nextClean === "" ||
          /^:::[ \t]*$/.test(nextClean) ||
          /^---+$/.test(nextClean);
        if (!nextIsAllowed) {
          issues.push({
            severity: "error",
            code: "display_math_format",
            line: lineNum,
            message: "行间公式 $$ 前后须保留空行",
            snippet: makeSnippet(next),
          });
        }
      }
      continue;
    }

    if (inDisplayMath) {
      if (quoteStripped === "") {
        issues.push({
          severity: "error",
          code: "display_math_format",
          line: lineNum,
          message: "行间公式内部不得包含空行",
        });
      }
      if (lineNoCode.includes("$$")) {
        issues.push({
          severity: "error",
          code: "display_math_format",
          line: lineNum,
          message: "行间公式定界符 $$ 必须单独成行",
          snippet: makeSnippet(rawLine),
        });
      }
      continue;
    }

    if (lineNoCode.includes("$$")) {
      issues.push({
        severity: "error",
        code: "display_math_format",
        line: lineNum,
        message: "行间公式定界符 $$ 必须单独成行",
        snippet: makeSnippet(rawLine),
      });
    }

    const noCodeOrMath = stripCodeAndMath(rawLine);

    if (/\\\[|\\\]|\\\(|\\\)/.test(noCodeOrMath)) {
      issues.push({
        severity: "error",
        code: "forbidden_math_delimiter",
        line: lineNum,
        message: "请统一使用 $...$ 与独立成行的 $$，不要使用 \\[ \\] \\( \\)",
        snippet: makeSnippet(rawLine),
      });
    }

    if (trimmed.startsWith("|") && !isTableSeparatorRow(trimmed)) {
      for (const expr of extractInlineMathSpans(rawLine)) {
        if (expr.includes("\\|")) {
          issues.push({
            severity: "error",
            code: "table_math_pipe",
            line: lineNum,
            message: "Markdown 表格单元格内公式中的 \\| 会被解析器转为单竖线，请改用 \\parallel 或 \\Vert",
            snippet: makeSnippet(expr),
          });
        }
      }
    }

    // Track inline {+ ... +} balance on non-math/non-code portions
    for (const tokenMatch of noCodeOrMath.matchAll(/\{\+|\+\}/g)) {
      if (tokenMatch[0] === "{+") {
        if (inlineFillOpenLine > 0) {
          issues.push({
            severity: "error",
            code: "unbalanced_marker",
            line: lineNum,
            message: `存在嵌套的 {+ 补充标记（外层开启于第 ${inlineFillOpenLine} 行）`,
            snippet: makeSnippet(rawLine),
          });
        } else {
          inlineFillOpenLine = lineNum;
        }
      } else if (inlineFillOpenLine === 0) {
        issues.push({
          severity: "error",
          code: "unbalanced_marker",
          line: lineNum,
          message: "发现多余的闭合标记 +}，缺少对应的 {+",
          snippet: makeSnippet(rawLine),
        });
      } else {
        inlineFillOpenLine = 0;
      }
    }

    // Raw LaTeX/slide layout commands outside math and inline code
    const leakMatch = RAW_LATEX_LEAK_RE.exec(noCodeOrMath);
    if (leakMatch) {
      issues.push({
        severity: "error",
        code: "raw_latex_leak",
        line: lineNum,
        message: `正文遗留原始 LaTeX/排版命令 ${leakMatch[0]}`,
        snippet: makeSnippet(rawLine),
      });
    }

    // Track footnotes
    const defMatch = /^\[\^([^\]]+)\]:/.exec(trimmed);
    if (defMatch?.[1]) {
      definedFootnotes.add(defMatch[1]);
    } else {
      for (const refMatch of noCodeOrMath.matchAll(/\[\^([^\]]+)\](?!:)/g)) {
        if (refMatch[1]) referencedFootnotes.push({ id: refMatch[1], line: lineNum });
      }
    }
  }

  if (fenceMarker) {
    issues.push({
      severity: "error",
      code: "unbalanced_marker",
      line: fenceLine,
      message: "代码块围栏未闭合",
    });
  }
  if (inDisplayMath) {
    issues.push({
      severity: "error",
      code: "display_math_format",
      line: displayOpenLine,
      message: "行间公式定界符 $$ 未闭合",
    });
  }
  if (supplementOpenLine > 0) {
    issues.push({
      severity: "error",
      code: "unbalanced_marker",
      line: supplementOpenLine,
      message: "::: fill / ::: extra 补充块未闭合（缺少结束行 :::）",
    });
  }
  if (inlineFillOpenLine > 0) {
    issues.push({
      severity: "error",
      code: "unbalanced_marker",
      line: inlineFillOpenLine,
      message: "行内补充标记 {+ 未闭合（缺少 +}）",
    });
  }
  for (const ref of referencedFootnotes) {
    if (!definedFootnotes.has(ref.id)) {
      issues.push({
        severity: "error",
        code: "unbalanced_marker",
        line: ref.line,
        message: `脚注引用 [^${ref.id}] 缺少文末定义 [^${ref.id}]:`,
      });
    }
  }
}

export function checkMarkdownRender(
  source: string,
  fileName = "document.md",
): MarkdownRenderReport {
  const normalized = source.replace(/\r\n/g, "\n");
  const rawIssues: RenderIssue[] = [];

  runRenderPass(normalized, rawIssues);
  runHygienePass(normalized, rawIssues);

  const seen = new Set<string>();
  const deduped: RenderIssue[] = [];
  for (const issue of rawIssues) {
    const key = `${issue.code}:${issue.line}:${issue.message}`;
    if (seen.has(key)) continue;
    seen.add(key);
    deduped.push(issue);
  }
  deduped.sort((a, b) => a.line - b.line || a.code.localeCompare(b.code));

  let errorCount = 0;
  let warningCount = 0;
  for (const issue of deduped) {
    if (issue.severity === "error") errorCount += 1;
    else warningCount += 1;
  }

  const truncated = deduped.length > MAX_ISSUES ? deduped.length - MAX_ISSUES : 0;
  const issues = truncated > 0 ? deduped.slice(0, MAX_ISSUES) : deduped;

  return {
    file: fileName,
    ok: errorCount === 0,
    error_count: errorCount,
    warning_count: warningCount,
    ...(truncated > 0 ? { truncated } : {}),
    issues,
  };
}

if (import.meta.main) {
  const filePath = Bun.argv[2];
  if (!filePath) {
    console.error("Usage: bun markdown_check.ts <filePath> [logicalName]");
    process.exit(2);
  }
  const logicalName = Bun.argv[3] || filePath;
  const text = await Bun.file(filePath).text();
  const report = checkMarkdownRender(text, logicalName);
  process.stdout.write(`${JSON.stringify(report)}\n`);
}
