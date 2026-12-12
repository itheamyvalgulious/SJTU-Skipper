<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { Marked } from "marked";
import DOMPurify from "dompurify";
import katex from "katex";
import "katex/dist/katex.min.css";

const props = defineProps<{
  source: string;
  baseUrl?: string | undefined;
  graphUrls?: Record<string, string> | undefined;
  headingPrefix?: string | undefined;
  anchors?: { id: string; anchor_quote?: string; before?: string; after?: string }[];
}>();
const emit = defineEmits<{ toc: [items: { id: string; title: string; level: number }[]] }>();
const root = ref<HTMLElement | null>(null);
const targets = ref<{ id: string; element: HTMLElement }[]>([]);
function placeAnchors(): void {
  const container = root.value;
  if (!container) return;
  for (const target of targets.value) target.element.remove();
  if (!props.anchors?.length) {
    targets.value = [];
    return;
  }
  const textNodes: Text[] = [];
  const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT);
  let text = "";
  while (walker.nextNode()) {
    const node = walker.currentNode as Text;
    textNodes.push(node);
    text += node.data;
  }
  const placed = new Map<Element, HTMLElement>();
  targets.value = props.anchors.map((anchor) => {
    const quote = anchor.anchor_quote?.trim() ?? "";
    let offset = quote ? text.indexOf(quote) : -1;
    if (quote && (anchor.before || anchor.after)) {
      let candidate = offset;
      while (candidate >= 0) {
        if (
          (!anchor.before || text.endsWith(anchor.before, candidate)) &&
          (!anchor.after || text.startsWith(anchor.after, candidate + quote.length))
        ) {
          offset = candidate;
          break;
        }
        candidate = text.indexOf(quote, candidate + 1);
      }
    }
    let block: Element | null = null;
    if (offset >= 0) {
      let end = offset + quote.length;
      for (const node of textNodes) {
        end -= node.length;
        if (end <= 0) {
          block =
            node.parentElement?.closest("p,li,pre,blockquote,h1,h2,h3,h4,h5,h6,table,aside") ??
            node.parentElement;
          break;
        }
      }
    }
    const element = document.createElement("div");
    if (block && container.contains(block)) {
      (placed.get(block) ?? block).after(element);
      placed.set(block, element);
    } else container.append(element);
    return { id: anchor.id, element };
  });
}
onMounted(placeAnchors);
const html = computed(() => {
  let headingIndex = 0;
  const footnotes = new Map<string, string>();
  const references: string[] = [];
  const footnotePrefix = props.headingPrefix ?? "markdown";
  const parser = new Marked({ gfm: true, breaks: false });
  parser.use({
    renderer: {
      heading({ depth, tokens }) {
        return `<h${depth} id="${props.headingPrefix ?? "heading"}-${headingIndex++}">${this.parser.parseInline(tokens)}</h${depth}>`;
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
        start: (src) => src.search(/^:::[ \t]*(?:fill|extra)[ \t]*$/m),
        tokenizer(src) {
          const opening = /^:::[ \t]*(fill|extra)[ \t]*\n/.exec(src);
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
                tokens: this.lexer.blockTokens(text),
              };
            }
            offset += line.length + 1;
          }
        },
        renderer(token) {
          const kind = token.kind === "extra" ? "extra" : "fill";
          return `<aside class="md-note-marker md-${kind}"><p class="md-note-marker-label">${kind === "fill" ? "课堂内容补充" : "课外补充"}</p>${this.parser.parse(token.tokens ?? [])}</aside>`;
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
          const match = /^(?:\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\])(?:\n|$)/.exec(src);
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
  let rendered = parser.parse(props.source, { async: false });
  if (references.length)
    rendered += `<section class="footnotes"><hr><ol>${references.map((label, index) => `<li id="${footnotePrefix}-footnote-${index + 1}">${parser.parse(footnotes.get(label) ?? "", { async: false })}</li>`).join("")}</ol></section>`;
  const clean = DOMPurify.sanitize(rendered);
  const document = new DOMParser().parseFromString(clean, "text/html");
  const base = props.baseUrl && new URL(props.baseUrl, location.href);
  for (const image of document.querySelectorAll("img")) {
    const src = image.getAttribute("src");
    if (!src) continue;
    const graph = /^(?:\.\/)?(tikz-graphs\/[^/?#]+\.svg)$/.exec(src)?.[1];
    if (props.graphUrls && graph) {
      let url = props.graphUrls[graph];
      if (!url && graph.includes("%")) {
        try {
          url = props.graphUrls[decodeURIComponent(graph)];
        } catch {
          // A malformed escape has no matching graph. Keep the original alt text.
        }
      }
      if (url) image.src = url;
      else image.removeAttribute("src");
    } else if (base) image.src = new URL(src, base).href;
  }
  return document.body.innerHTML;
});
watch(
  html,
  (value) => {
    const document = new DOMParser().parseFromString(value, "text/html");
    emit(
      "toc",
      Array.from(document.querySelectorAll("h1,h2,h3,h4,h5,h6"), (heading) => ({
        id: heading.id,
        title: heading.textContent ?? "",
        level: Number(heading.tagName.slice(1)),
      })),
    );
  },
  { immediate: true },
);
watch(
  [
    html,
    () =>
      JSON.stringify(
        props.anchors?.map(({ id, anchor_quote, before, after }) => [
          id,
          anchor_quote,
          before,
          after,
        ]),
      ),
  ],
  placeAnchors,
  { flush: "post" },
);
</script>

<template>
  <div class="markdown-view">
    <div ref="root" data-anchor-source v-html="html" />
    <Teleport v-for="target in targets" :key="target.id" :to="target.element">
      <slot name="anchor" :id="target.id" />
    </Teleport>
  </div>
</template>

<style scoped>
.markdown-view {
  line-height: 1.7;
  overflow-wrap: anywhere;
}
.markdown-view :deep(h1),
.markdown-view :deep(h2),
.markdown-view :deep(h3) {
  margin: 1.15em 0 0.55em;
}
.markdown-view :deep(p) {
  margin: 0.55em 0;
}
.markdown-view :deep(pre) {
  overflow-x: auto;
  padding: 0.8em;
  background: var(--surface-subtle, #f3f4f6);
  border-radius: 0.4em;
}
.markdown-view :deep(code) {
  font-family: var(--font-mono, monospace);
}
.markdown-view :deep(blockquote) {
  margin-left: 0;
  padding-left: 1em;
  border-left: 3px solid var(--border, #ccc);
}
.markdown-view :deep(.katex-display) {
  overflow-x: auto;
  overflow-y: hidden;
}
.markdown-view :deep(table) {
  border-collapse: collapse;
  display: block;
  max-width: 100%;
  overflow-x: auto;
  margin: 1rem 0;
}
.markdown-view :deep(th),
.markdown-view :deep(td) {
  border: 1px solid var(--border);
  padding: 0.5rem 0.75rem;
}
.markdown-view :deep(th) {
  background: var(--surface-subtle);
}
.markdown-view :deep(img) {
  max-width: 100%;
  height: auto;
}
.markdown-view :deep(a) {
  color: var(--accent);
}
.markdown-view :deep(h1),
.markdown-view :deep(h2),
.markdown-view :deep(h3),
.markdown-view :deep(h4) {
  scroll-margin-top: 1rem;
}
.markdown-view :deep(.md-note-marker) {
  padding: 0.8rem 1rem;
  margin-block: 1rem;
  border-left: 3px solid var(--accent);
  border-radius: 0.5rem;
  background: var(--accent-soft);
}
.markdown-view :deep(.md-extra) {
  border-left-color: var(--warning);
  background: var(--surface-subtle);
}
.markdown-view :deep(.md-note-marker-label) {
  color: var(--muted);
  font-size: 0.8rem;
  font-weight: 600;
}
.markdown-view :deep(.md-fill-inline) {
  background: var(--accent-soft);
  color: inherit;
  border-bottom: 1px dashed var(--accent);
}
</style>
