import { shallowRef } from "vue";
export interface TocEntry {
  id: string;
  title: string;
  level: number;
}
export const activeToc = shallowRef<{ pageId: string; title: string; items: TocEntry[] }>();
export function headingPrefix(pageId: string, key: string) {
  return `reader-${encodeURIComponent(pageId)}-${encodeURIComponent(key)}`;
}
