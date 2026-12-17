export { createSegNotes, segmentRangeLabel } from './seg-notes';
export type { SegNotesView, SegNotesOptions } from './seg-notes';

export { createFullNotes } from './full-notes';
export type { FullNotesView, FullNotesOptions, NoteCategory, NoteMode } from './full-notes';

export { createAsk } from './ask';
export type { AskView, AskMode, AskOptions } from './ask';

export { createSupplementSection } from './supplement';
export type { SupplementSection } from './supplement';

export { renderMarkdown, renderInlineMarkdown, mountMarkdown } from './markdown';
export type { RenderOptions } from './markdown';

export type {
  SegmentSpec,
  SupplementSpec,
  SupplementKind,
  OutlineBlock,
  RawSupplement,
} from './data';
export { CLASS_META, segments, curatedSupplements, outlineBlocks } from './data';

import './notes.css';
