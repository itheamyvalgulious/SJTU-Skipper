import DOMPurify from "dompurify";
import katex from "katex";
import { Marked } from "marked";

export function parseMarkdown(source: string, headingPrefix?: string) {
  let headingIndex = 0;
  const footnotes = new Map<string, string>();
  const references: string[] = [];
  const footnotePrefix = headingPrefix ?? "markdown";
  const parser = new Marked({ gfm: true, breaks: false });
  parser.use({
    renderer: {
      heading({ depth, tokens }) {
        return `<h${depth} id="${headingPrefix ?? "heading"}-${headingIndex++}">${this.parser.parseInline(tokens)}</h${depth}>`;
      },
    },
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
          if (!footnotes.has(label)) return token.raw;
          const existing = references.indexOf(label);
          const index = existing < 0 ? references.push(label) : existing + 1;
          return `<sup><a href="#${footnotePrefix}-footnote-${index}">[${index}]</a></sup>`;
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
          const kind = token.kind === "extra" ? "extra" : "fill";
          const baseLabel = kind === "fill" ? "课堂内容补充" : "课外补充";
          const customTitle = String(token.title ?? "")
            .replaceAll("&", "&amp;")
            .replaceAll("<", "&lt;");
          const label = customTitle ? `${baseLabel}：${customTitle}` : baseLabel;
          return `<aside class="md-note-marker md-${kind}"><p class="md-note-marker-label">${label}</p>${this.parser.parse(token.tokens ?? [])}</aside>`;
        },
      },
      {
        name: "noteFill",
        level: "inline",
        start: (src) => src.indexOf("{+"),
        tokenizer(src) {
          const match = /^\{\+((?:(?!\{\+)[\s\S])+?)\+\}/.exec(src);
          if (match?.[1]?.trim())
            return { type: "noteFill", raw: match[0], tokens: this.lexer.inlineTokens(match[1]) };
        },
        renderer(token) {
          return `<mark class="md-fill-inline" title="课堂内容补充">${this.parser.parseInline(token.tokens ?? [])}</mark>`;
        },
      },
      {
        name: "displayMath",
        level: "block",
        start: (src) => src.search(/\$\$|\\\[/),
        tokenizer(src) {
          const match = /^(?:\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\])[ \t]*(?:\r?\n|$)/.exec(src);
          if (match)
            return { type: "displayMath", raw: match[0], text: match[1] ?? match[2] ?? "" };
        },
        renderer: (token) =>
          katex.renderToString(String(token.text), { displayMode: true, throwOnError: false }),
      },
      {
        name: "inlineMath",
        level: "inline",
        start: (src) => src.search(/\$|\\\(/),
        tokenizer(src) {
          const match = /^(?:\$([^$\n]+?)\$(?!\$)|\\\(([\s\S]+?)\\\))/.exec(src);
          if (match) return { type: "inlineMath", raw: match[0], text: match[1] ?? match[2] ?? "" };
        },
        renderer: (token) => katex.renderToString(String(token.text), { throwOnError: false }),
      },
    ],
  });
  let rendered = parser.parse(source, { async: false });
  if (references.length)
    rendered += `<section class="footnotes"><hr><ol>${references.map((label, index) => `<li id="${footnotePrefix}-footnote-${index + 1}">${parser.parse(footnotes.get(label) ?? "", { async: false })}</li>`).join("")}</ol></section>`;
  const clean = DOMPurify.sanitize(rendered);
  const document = new DOMParser().parseFromString(clean, "text/html");

  return document;
}
export function headings(document: Document) {
  return Array.from(document.querySelectorAll("h1,h2,h3,h4,h5,h6"), (heading) => ({
    id: heading.id,
    title: heading.textContent ?? "",
    level: Number(heading.tagName.slice(1)),
  }));
}
