/**
 * textMask.ts — turn a title string into a point cloud (via 2D canvas raster).
 *
 * Two things matter here:
 *  1. metrics: the canvas is sized from `measureText().actualBoundingBox*`
 *     (with 15% padding) and the text is drawn with `textBaseline='alphabetic'`
 *     offset by the measured ascent — so no glyph ever gets clipped.
 *  2. sampling: samples come from a jittered grid over the glyph *ink* and over
 *     the glyph *outline* (blue-noise-like coverage, edges denser) instead of
 *     uniform random pixels — that is what makes a particle title look like
 *     condensed light dust rather than TV snow.
 */

export const DEFAULT_FONT_STACK =
  '"HarmonyOS Sans SC", "PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif';

export const DEFAULT_TITLE_WEIGHT = 900;

export interface TextSamplingOptions {
  /** CSS font stack. Defaults to the bold CJK stack used across the deck. */
  fontStack?: string;
  fontWeight?: number | string;
  /** Padding around the ink box, as a fraction of ink height (default 0.15). */
  padding?: number;
  /** Alpha threshold (0-255) above which a pixel counts as "on". Default 96. */
  threshold?: number;
  /** Fraction of samples reserved for the glyph outline (default 0.42). */
  edgeShare?: number;
  /** deterministic RNG in [0,1); defaults to Math.random */
  rng?: () => number;
  /** hard cap for the raster size (default 4096) */
  maxCanvas?: number;
}

export interface TextMaskMetrics {
  /** ink box (px) */
  inkWidth: number;
  inkHeight: number;
  ascent: number;
  descent: number;
  fontSize: number;
  canvasWidth: number;
  canvasHeight: number;
}

export interface TextMaskCanvas {
  canvas: HTMLCanvasElement;
  metrics: TextMaskMetrics;
  /** 1 = opaque pixel */
  ink: Uint8Array;
  /** 1 = opaque pixel touching a transparent one */
  edge: Uint8Array;
  /** number of opaque pixels */
  pixelCount: number;
  /** number of outline pixels */
  edgeCount: number;
}

export interface TextSampleResult {
  /**
   * Flat [x0,y0,x1,y1,...] in normalized ink-box units, centered on the ink:
   * x ∈ [-0.5, 0.5], y ∈ [-h/2, h/2] with h = inkHeight / inkWidth.
   */
  points: Float32Array;
  /** 1 = outline sample (gets the pale blue glow), 0 = body sample */
  edgeFlags: Uint8Array;
  /** inkHeight / inkWidth */
  blockAspect: number;
  pixelCount: number;
  edgeCount: number;
  metrics: TextMaskMetrics;
}

const EMPTY: TextSampleResult = {
  points: new Float32Array(0),
  edgeFlags: new Uint8Array(0),
  blockAspect: 0.5,
  pixelCount: 0,
  edgeCount: 0,
  metrics: {
    inkWidth: 1,
    inkHeight: 1,
    ascent: 1,
    descent: 0,
    fontSize: 1,
    canvasWidth: 1,
    canvasHeight: 1,
  },
};

/** Deterministic default RNG so layouts are reproducible across reloads. */
export function mulberry32(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/**
 * Await the CJK weight actually used for titles (e.g. 900 for Noto Sans CJK
 * Black). Call this once before creating the morph; `createParticleMorph`
 * additionally re-samples automatically when the font arrives late.
 */
export async function prepareTitleFont(
  fontStack: string = DEFAULT_FONT_STACK,
  weight: number | string = DEFAULT_TITLE_WEIGHT,
  sample = "核心功能",
): Promise<void> {
  if (typeof document === "undefined" || !document.fonts) return;
  try {
    await document.fonts.load(`${weight} 200px ${fontStack}`, sample);
    await document.fonts.ready;
  } catch (err) {
    console.warn("[textMask] font preload failed", err);
  }
}

/**
 * Rasterize `text` into a padded canvas sized from real font metrics.
 * Synchronous: uses whatever font is currently resolvable.
 */
export function renderTextMask(text: string, opts: TextSamplingOptions = {}): TextMaskCanvas | null {
  if (typeof document === "undefined" || !text.trim()) return null;
  const fontStack = opts.fontStack ?? DEFAULT_FONT_STACK;
  const weight = opts.fontWeight ?? DEFAULT_TITLE_WEIGHT;
  const threshold = opts.threshold ?? 96;
  const paddingFrac = opts.padding ?? 0.15;
  const maxCanvas = opts.maxCanvas ?? 4096;

  const measureCtx = document.createElement("canvas").getContext("2d");
  if (!measureCtx) return null;

  let fontSize = 200;
  let ascent = 0;
  let descent = 0;
  let left = 0;
  let right = 0;
  let advance = 0;

  for (let attempt = 0; attempt < 10; attempt++) {
    measureCtx.font = `${weight} ${fontSize}px ${fontStack}`;
    const m = measureCtx.measureText(text);
    advance = m.width;
    left = Number.isFinite(m.actualBoundingBoxLeft) ? m.actualBoundingBoxLeft : 0;
    right = Number.isFinite(m.actualBoundingBoxRight) ? m.actualBoundingBoxRight : m.width;
    ascent = Number.isFinite(m.actualBoundingBoxAscent) ? m.actualBoundingBoxAscent : fontSize * 0.88;
    descent = Number.isFinite(m.actualBoundingBoxDescent) ? m.actualBoundingBoxDescent : fontSize * 0.22;
    const inkW = Math.max(1, left + right);
    const inkH = Math.max(1, ascent + descent);
    const padded = inkH * (1 + paddingFrac * 2);
    if (inkW * (1 + paddingFrac * 2) <= maxCanvas && padded <= 2048) break;
    fontSize = Math.max(24, Math.floor(fontSize * 0.75));
  }

  const inkWidth = Math.max(1, left + right);
  const inkHeight = Math.max(1, ascent + descent);
  const padW = Math.ceil(inkWidth * paddingFrac);
  const padH = Math.ceil(inkHeight * paddingFrac);
  const canvasWidth = Math.ceil(inkWidth) + padW * 2;
  const canvasHeight = Math.ceil(inkHeight) + padH * 2;

  const canvas = document.createElement("canvas");
  canvas.width = canvasWidth;
  canvas.height = canvasHeight;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  if (!ctx) return null;

  ctx.clearRect(0, 0, canvasWidth, canvasHeight);
  ctx.font = `${weight} ${fontSize}px ${fontStack}`;
  ctx.textAlign = "left";
  ctx.textBaseline = "alphabetic";
  ctx.fillStyle = "#fff";
  ctx.strokeStyle = "#fff";
  // a hair of stroke closes sub-pixel gaps so thin strokes stay solid
  ctx.lineWidth = Math.max(1, fontSize * 0.012);
  ctx.lineJoin = "round";
  // textAlign left aligns to the advance origin; the ink starts `left` px to the left of it
  const originX = padW + left;
  const baselineY = padH + ascent;
  ctx.fillText(text, originX, baselineY);
  ctx.strokeText(text, originX, baselineY);
  void advance;

  const data = ctx.getImageData(0, 0, canvasWidth, canvasHeight).data;
  const ink = new Uint8Array(canvasWidth * canvasHeight);
  let pixelCount = 0;
  for (let i = 0, p = 3; i < ink.length; i++, p += 4) {
    if (data[p]! > threshold) {
      ink[i] = 1;
      pixelCount++;
    }
  }

  const edge = new Uint8Array(ink.length);
  let edgeCount = 0;
  const on = (x: number, y: number) => (x < 0 || y < 0 || x >= canvasWidth || y >= canvasHeight ? 0 : ink[y * canvasWidth + x]!);
  for (let y = 0; y < canvasHeight; y++) {
    for (let x = 0; x < canvasWidth; x++) {
      const i = y * canvasWidth + x;
      if (!ink[i]) continue;
      if (!on(x - 1, y) || !on(x + 1, y) || !on(x, y - 1) || !on(x, y + 1)) {
        edge[i] = 1;
        edgeCount++;
      }
    }
  }

  return {
    canvas,
    ink,
    edge,
    pixelCount,
    edgeCount,
    metrics: { inkWidth, inkHeight, ascent, descent, fontSize, canvasWidth, canvasHeight },
  };
}

/**
 * Jittered-grid ("blue noise"-like) sampling of a binary mask:
 * one sample per grid cell that contains matching pixels, cell chosen from the
 * requested count so coverage is even. Falls back to random pixels if the grid
 * overshoots/undershoots.
 */
function sampleMaskClass(
  match: Uint8Array,
  width: number,
  height: number,
  count: number,
  rng: () => number,
  out: number[],
): number {
  if (count <= 0) return 0;
  let pixels = 0;
  for (let i = 0; i < match.length; i++) if (match[i]) pixels++;
  if (pixels === 0) return 0;

  const cell = Math.max(1.2, Math.sqrt(pixels / count));
  const cols = Math.ceil(width / cell);
  const rows = Math.ceil(height / cell);
  const picked: number[] = [];
  const pool: number[] = [];

  for (let cy = 0; cy < rows; cy++) {
    const y0 = Math.floor(cy * cell);
    const y1 = Math.min(height, Math.floor((cy + 1) * cell) + 1);
    for (let cx = 0; cx < cols; cx++) {
      const x0 = Math.floor(cx * cell);
      const x1 = Math.min(width, Math.floor((cx + 1) * cell) + 1);
      pool.length = 0;
      for (let y = y0; y < y1; y++) {
        for (let x = x0; x < x1; x++) {
          if (match[y * width + x]) pool.push(y * width + x);
        }
      }
      if (pool.length === 0) continue;
      picked.push(pool[Math.floor(rng() * pool.length)]!);
    }
  }

  // thin / refill so the class contributes exactly `count` samples
  if (picked.length > count) {
    for (let i = 0; i < count; i++) {
      const j = i + Math.floor(rng() * (picked.length - i));
      const tmp = picked[i]!;
      picked[i] = picked[j]!;
      picked[j] = tmp;
    }
    picked.length = count;
  } else if (picked.length < count) {
    const all: number[] = [];
    for (let i = 0; i < match.length; i++) if (match[i]) all.push(i);
    while (picked.length < count) picked.push(all[Math.floor(rng() * all.length)]!);
  }

  for (const idx of picked) out.push(idx);
  return picked.length;
}

/**
 * Rasterize `text` and return `n` samples distributed as blue noise over the
 * glyph body, with a denser set on the outline (edge glow).
 */
export function sampleTextPoints(text: string, n: number, opts: TextSamplingOptions = {}): TextSampleResult {
  if (n <= 0) return EMPTY;
  const mask = renderTextMask(text, opts);
  if (!mask) return EMPTY;
  const { metrics, ink, edge, pixelCount, edgeCount } = mask;
  if (pixelCount === 0) return EMPTY;

  const rng = opts.rng ?? Math.random;
  const edgeShare = Math.min(0.9, Math.max(0, opts.edgeShare ?? 0.42));
  const targetEdges = Math.min(n, Math.min(Math.round(n * edgeShare), edgeCount * 6));
  const targetBody = n - targetEdges;

  const bodyMask = new Uint8Array(ink.length);
  for (let i = 0; i < ink.length; i++) bodyMask[i] = ink[i] && !edge[i] ? 1 : 0;

  const body: number[] = [];
  const edges: number[] = [];
  sampleMaskClass(bodyMask, metrics.canvasWidth, metrics.canvasHeight, targetBody, rng, body);
  sampleMaskClass(edge, metrics.canvasWidth, metrics.canvasHeight, targetEdges, rng, edges);

  const total = body.length + edges.length;
  const points = new Float32Array(total * 2);
  const edgeFlags = new Uint8Array(total);

  const cx = metrics.canvasWidth / 2;
  const cy = metrics.canvasHeight / 2;
  const invW = 1 / metrics.inkWidth;
  let cursor = 0;

  const write = (idx: number, isEdge: 0 | 1) => {
    const px = idx % metrics.canvasWidth;
    const py = Math.floor(idx / metrics.canvasWidth);
    const jx = (rng() - 0.5) * 0.9;
    const jy = (rng() - 0.5) * 0.9;
    points[cursor * 2] = (px + 0.5 + jx - cx) * invW;
    points[cursor * 2 + 1] = (cy - (py + 0.5 + jy)) * invW;
    edgeFlags[cursor] = isEdge;
    cursor++;
  };

  // interleave body/edge so both classes start contributing immediately during the morph
  let bi = 0;
  let ei = 0;
  while (bi < body.length || ei < edges.length) {
    if (bi < body.length) write(body[bi++]!, 0);
    if (ei < edges.length) write(edges[ei++]!, 1);
  }

  return {
    points,
    edgeFlags,
    blockAspect: metrics.inkHeight / metrics.inkWidth,
    pixelCount,
    edgeCount,
    metrics,
  };
}
