<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { headings, parseMarkdown } from "./markdown";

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
    const before = anchor.before?.replace(/\n::: (?:fill|extra)\n$/, "");
    let offset = quote ? text.indexOf(quote) : -1;
    if (quote && (before || anchor.after)) {
      let candidate = offset;
      while (candidate >= 0) {
        if (
          (!before || text.endsWith(before, candidate)) &&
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
onMounted(() => {
  if (!document.getElementById("katex-stylesheet")) {
    const link = document.createElement("link");
    link.id = "katex-stylesheet";
    link.rel = "stylesheet";
    link.href = "/static/katex/katex.min.css";
    document.head.append(link);
  }
  placeAnchors();
});
const rendered = computed(() => {
  const document = parseMarkdown(props.source, props.headingPrefix);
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
    } else if (base) {
      const url = new URL(src, base);
      if (
        base.searchParams.get("scope_kind") === "course" &&
        url.origin === base.origin &&
        url.pathname.startsWith("/api/files/")
      )
        url.searchParams.set("scope_kind", "course");
      image.src = url.href;
    }
  }
  return { html: document.body.innerHTML, toc: headings(document) };
});
watch(rendered, (value) => emit("toc", value.toc), { immediate: true });
const html = computed(() => rendered.value.html);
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
