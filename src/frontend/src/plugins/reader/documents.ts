import { requestJson } from "../../api/client";
import type { ClassDocumentsResponse, DocEntry, DocumentContentResponse } from "../../api/schemas";
import { appStore } from "../../stores/app";

export async function fetchDocuments(classId: string) {
  const result = await requestJson<ClassDocumentsResponse>(
    "GET",
    `/api/reader/documents/${encodeURIComponent(classId)}`,
  );
  return [...result.published, ...result.chunks, ...result.drafts];
}
export function fetchContent(classId: string, doc: DocEntry) {
  const params = new URLSearchParams({
    class_id: classId,
    source_kind: doc.source_kind,
    phase: doc.phase,
    path: doc.path,
  });
  if (doc.step_id) params.set("step_id", doc.step_id);
  return requestJson<DocumentContentResponse>("GET", `/api/reader/content?${params}`);
}
export function openDocument(classId: string, doc: DocEntry) {
  appStore.openPage({
    id: `reader:${classId}:${documentGroupKey(doc)}`,
    title: documentTitle(doc),
    kind: "reader",
    props: { classId: classId, activeKey: doc.key },
  });
}

export function preferredDocument(groups: ReturnType<typeof groupDocuments>) {
  return groups[0]?.documents[0];
}

const CATEGORIES = [
  ["note_knowledge.md", "知识"],
  ["note_gossip.md", "闲话"],
  ["note_notice.md", "通知"],
] as const;

export function documentCategory(doc: DocEntry): string {
  return doc.path.split("/").at(-1) ?? "";
}

export function categoryTitle(doc: DocEntry): string {
  const category = documentCategory(doc);
  return CATEGORIES.find(([filename]) => filename === category)?.[1] ?? doc.title;
}

export function documentGroupKey(doc: DocEntry): string {
  return `${doc.source_kind}:${doc.phase}:${doc.path.slice(0, doc.path.lastIndexOf("/") + 1)}`;
}

function clock(seconds: number): string {
  const value = Math.max(0, Math.floor(seconds));
  return [Math.floor(value / 3600), Math.floor(value / 60) % 60, value % 60]
    .map((part) => String(part).padStart(2, "0"))
    .join(":");
}

function groupDetails(doc: DocEntry) {
  const chunk = doc.source_kind === "chunk" || doc.phase === "prepare";
  const draft = doc.source_kind === "draft";
  const index = Number(
    doc.path.match(/(?:^|\/)chunks\/(\d+)\//)?.[1] ?? doc.step_id?.match(/_(\d+)$/)?.[1] ?? -1,
  );
  const stepId =
    doc.step_id ?? (chunk && index >= 0 ? `chunk_note_${String(index).padStart(4, "0")}` : "write");
  const ranges = doc.video_ranges
    .map((range) => `${range.video_number}，${clock(range.start)}-${clock(range.end)}`)
    .join("；");
  const title = chunk
    ? draft
      ? `分段笔记草稿（${stepId}）`
      : `分段笔记（${ranges || stepId}）`
    : draft
      ? `笔记草稿（${stepId}）`
      : "完整笔记";
  return {
    title,
    chunk,
    priority: chunk ? (draft ? 3 : 2) : draft ? 1 : 0,
    start: doc.start ?? index,
    index,
  };
}

export function documentTitle(doc: DocEntry): string {
  return `${groupDetails(doc).title} - ${categoryTitle(doc)}`;
}

export function groupDocuments(documents: readonly DocEntry[]) {
  const groups = new Map<
    string,
    {
      key: string;
      title: string;
      chunk: boolean;
      priority: number;
      start: number;
      index: number;
      documents: [DocEntry, ...DocEntry[]];
    }
  >();
  for (const doc of documents) {
    const key = documentGroupKey(doc);
    let group = groups.get(key);
    if (!group) {
      group = { key, ...groupDetails(doc), documents: [doc] };
      groups.set(key, group);
    } else group.documents.push(doc);
  }
  function rank(doc: DocEntry): number {
    const category = documentCategory(doc);
    return CATEGORIES.findIndex(([filename]) => filename === category);
  }
  for (const group of groups.values()) {
    group.documents.sort((left, right) => rank(left) - rank(right));
  }
  return [...groups.values()].sort(
    (left, right) =>
      left.priority - right.priority || right.start - left.start || right.index - left.index,
  );
}
