import { describe, expect, test } from "bun:test";
import { checkMarkdownRender } from "./markdown_check.ts";

describe("checkMarkdownRender", () => {
  test("accepts valid Markdown, math, supplements, tables, and footnotes", () => {
    const doc = [
      "# 课程知识总纲",
      "",
      "设函数 $f(x)$ 在区间 $[a, b]$ 上连续 [^cont]。",
      "",
      "$$",
      "f(x) = \\begin{cases} x^2, & x \\ge 0, \\\\ {[x]} + 1, & x < 0. \\end{cases}",
      "$$   ",
      "",
      "::: fill",
      "由定义可知该积分存在：",
      "",
      "$$",
      "\\int_a^b f(x)\\,dx = F(b) - F(a).",
      "$$",
      ":::",
      "",
      "此处保留 {+行内补充 $g(x) > 0$+} 的结论。",
      "",
      "| 记号 | 含义 |",
      "|---|---|",
      "| $a \\mid b$ | 整除关系 |",
      "| $a \\parallel b$ | 恰整除或平行关系 |",
      "",
      "```latex",
      "\\pause \\textbf{sample code fence} $$raw$$",
      "```",
      "",
      "正文可引用反引号指令 `\\pause` 与标记 `{+…+}`。",
      "",
      "[^cont]: 连续性定义详见第一章。",
      "",
    ].join("\n");

    const report = checkMarkdownRender(doc, "note.md");
    expect(report.file).toBe("note.md");
    expect(report.ok).toBe(true);
    expect(report.error_count).toBe(0);
    expect(report.issues).toEqual([]);
  });

  test("catches undefined custom LaTeX macros and KaTeX parse errors with line numbers", () => {
    const doc = [
      "# 标题",
      "",
      "定义自定义算子 $\\mycustomop_g(x)$ 满足：",
      "",
      "$$",
      "\\begin{cases}",
      "x, & x > 0,\\\\[x]+1, & x \\le 0",
      "\\end{cases}",
      "$$",
      "",
    ].join("\n");

    const report = checkMarkdownRender(doc, "note.md");
    expect(report.ok).toBe(false);
    expect(report.error_count).toBe(2);
    expect(report.issues[0]).toMatchObject({
      severity: "error",
      code: "katex_error",
      line: 3,
    });
    expect(report.issues[1]).toMatchObject({
      severity: "error",
      code: "katex_error",
      line: 5,
    });
  });

  test("rejects single-line display math and missing surrounding blank lines", () => {
    const doc = [
      "引言文本：",
      "$$x^2 + y^2 = z^2$$",
      "后续文本。",
      "",
      "段落：",
      "$$",
      "a = b",
      "",
      "c = d",
      "$$",
      "紧接正文。",
    ].join("\n");

    const report = checkMarkdownRender(doc);
    const codes = report.issues.map((item) => item.code);
    expect(report.ok).toBe(false);
    expect(codes.includes("display_math_format")).toBe(true);
    expect(report.issues.some((item) => item.line === 2 && item.code === "display_math_format")).toBe(
      true,
    );
    expect(report.issues.some((item) => item.line === 6 && item.code === "display_math_format")).toBe(
      true,
    );
    expect(report.issues.some((item) => item.line === 8 && item.code === "display_math_format")).toBe(
      true,
    );
    expect(
      report.issues.some((item) => item.line === 10 && item.code === "display_math_format"),
    ).toBe(true);
  });

  test("rejects forbidden delimiters, table pipe conflicts, raw LaTeX leaks, and unbalanced markers", () => {
    const doc = [
      "使用旧定界符 \\[a+b\\] 与 \\(c\\)。",
      "",
      "| 条件 | 说明 |",
      "|---|---|",
      "| $a \\| b$ | 表格管道冲突 |",
      "",
      "::: fill",
      "未闭合的补充块与 {+未闭合行内标记，以及未声明脚注 [^missing]。",
      "",
      "正文中出现 \\pause 和 \\textbf{粗体}。",
    ].join("\n");

    const report = checkMarkdownRender(doc);
    const codes = new Set(report.issues.map((item) => item.code));
    expect(report.ok).toBe(false);
    expect(codes.has("forbidden_math_delimiter")).toBe(true);
    expect(codes.has("table_math_pipe")).toBe(true);
    expect(codes.has("unbalanced_marker")).toBe(true);
    expect(codes.has("raw_latex_leak")).toBe(true);
  });
});
