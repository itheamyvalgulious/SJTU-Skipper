/**
 * gen-landmask.ts
 * ---------------------------------------------------------------------------
 * Generates an equirectangular land mask PNG for the space globe.
 *
 * Source data: Natural Earth 110m land polygons (public domain)
 *   https://www.naturalearthdata.com/
 * Downloaded once into scripts/data/, then rasterized locally (pure JS,
 * no native deps; PNG encoded with node:zlib).
 *
 * Output (checked in):
 *   presentation/public/assets/space/landmask.png   (2048x1024, 8-bit gray)
 *
 * Usage:
 *   cd presentation && bun run scripts/gen-landmask.ts
 *
 * Rasterization: even-odd scanline fill in (lon, lat) space. Polygon edges
 * crossing the antimeridian (|Δlon| > 180°) are unwrapped; filled spans are
 * replicated at ±360° so polar/wrapping rings close correctly. Holes work via
 * even-odd parity across all rings.
 */

import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import zlib from "node:zlib";

const HERE = dirname(fileURLToPath(import.meta.url));
const DATA_DIR = join(HERE, "data");
const GEOJSON_PATH = join(DATA_DIR, "ne_110m_land.geojson");
const OUT_PATH = join(HERE, "..", "public", "assets", "space", "landmask.png");

const SOURCE_URL =
  "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_110m_land.geojson";

/** Output resolution (equirectangular: x = lon -180..180, y = lat 90..-90). */
const WIDTH = 2048;
const HEIGHT = 1024;

// ---------------------------------------------------------------------------
// PNG encoding (8-bit grayscale, no dependencies)
// ---------------------------------------------------------------------------

const CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    table[n] = c >>> 0;
  }
  return table;
})();

function crc32(buf: Uint8Array): number {
  let c = 0xffffffff;
  for (let i = 0; i < buf.length; i++) c = CRC_TABLE[(c ^ buf[i]!) & 0xff]! ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

function pngChunk(type: string, data: Uint8Array): Buffer {
  const typeBytes = Buffer.from(type, "latin1");
  const body = Buffer.concat([typeBytes, Buffer.from(data)]);
  const head = Buffer.alloc(4);
  head.writeUInt32BE(data.length, 0);
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(body), 0);
  return Buffer.concat([head, body, crc]);
}

function encodeGrayPng(width: number, height: number, gray: Uint8Array): Buffer {
  const stride = width + 1; // 1 filter byte per row
  const raw = Buffer.alloc(stride * height);
  for (let y = 0; y < height; y++) {
    raw[y * stride] = 0; // filter: none
    raw.set(gray.subarray(y * width, (y + 1) * width), y * stride + 1);
  }
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(width, 0);
  ihdr.writeUInt32BE(height, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 0; // color type: grayscale
  ihdr[10] = 0; // compression
  ihdr[11] = 0; // filter
  ihdr[12] = 0; // interlace
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    pngChunk("IHDR", ihdr),
    pngChunk("IDAT", zlib.deflateSync(raw, { level: 9 })),
    pngChunk("IEND", new Uint8Array(0)),
  ]);
}

// ---------------------------------------------------------------------------
// GeoJSON loading
// ---------------------------------------------------------------------------

type Ring = number[][];

function collectRings(geojson: unknown): Ring[] {
  const rings: Ring[] = [];
  const visitGeometry = (geometry: unknown) => {
    if (!geometry || typeof geometry !== "object") return;
    const g = geometry as { type?: string; coordinates?: unknown; geometries?: unknown[] };
    if (g.type === "GeometryCollection" && Array.isArray(g.geometries)) {
      for (const sub of g.geometries) visitGeometry(sub);
      return;
    }
    if (g.type === "Polygon" && Array.isArray(g.coordinates)) {
      for (const ring of g.coordinates) rings.push(ring as Ring);
    } else if (g.type === "MultiPolygon" && Array.isArray(g.coordinates)) {
      for (const poly of g.coordinates as unknown[]) {
        for (const ring of poly as Ring[]) rings.push(ring);
      }
    }
  };
  const root = geojson as { type?: string; features?: unknown[]; geometry?: unknown };
  if (root.type === "FeatureCollection" && Array.isArray(root.features)) {
    for (const feature of root.features) visitGeometry((feature as { geometry?: unknown }).geometry);
  } else {
    visitGeometry(root);
  }
  return rings;
}

async function ensureGeojson(): Promise<unknown> {
  if (existsSync(GEOJSON_PATH)) return JSON.parse(readFileSync(GEOJSON_PATH, "utf8"));
  console.log(`[gen-landmask] downloading ${SOURCE_URL}`);
  const res = await fetch(SOURCE_URL);
  if (!res.ok) throw new Error(`download failed: HTTP ${res.status}`);
  const text = await res.text();
  mkdirSync(DATA_DIR, { recursive: true });
  writeFileSync(GEOJSON_PATH, text);
  console.log(`[gen-landmask] saved ${(text.length / 1024).toFixed(0)} KB -> ${GEOJSON_PATH}`);
  return JSON.parse(text);
}

// ---------------------------------------------------------------------------
// Rasterization: even-odd scanline fill with antimeridian handling
// ---------------------------------------------------------------------------

function rasterize(rings: Ring[], width: number, height: number): Uint8Array {
  const grid = new Uint8Array(width * height);
  const crossings: number[] = [];

  for (let y = 0; y < height; y++) {
    const lat = 90 - ((y + 0.5) * 180) / height;
    crossings.length = 0;

    for (const ring of rings) {
      const n = ring.length;
      if (n < 3) continue;
      for (let i = 0; i < n; i++) {
        const a = ring[i]!;
        const b = ring[(i + 1) % n]!; // rings repeat first point; harmless extra edge
        const lat1 = a[1] as number;
        const lat2 = b[1] as number;
        if (lat1 === lat2) continue;
        if (lat1 > lat === lat2 > lat) continue;
        let lon1 = a[0] as number;
        let lon2 = b[0] as number;
        const dlon = lon2 - lon1;
        if (dlon > 180) lon2 -= 360;
        else if (dlon < -180) lon2 += 360;
        const t = (lat - lat1) / (lat2 - lat1);
        crossings.push(lon1 + t * (lon2 - lon1));
      }
    }

    if (crossings.length < 2) continue;
    crossings.sort((p, q) => p - q);

    for (let i = 0; i + 1 < crossings.length; i += 2) {
      const a = crossings[i]!;
      const b = crossings[i + 1]!;
      for (const shift of [-360, 0, 360]) {
        let lo = a + shift;
        let hi = b + shift;
        if (hi < -180 || lo > 180) continue;
        lo = Math.max(lo, -180);
        hi = Math.min(hi, 180);
        const px0 = Math.max(0, Math.ceil(((lo + 180) / 360) * width - 0.5));
        const px1 = Math.min(width - 1, Math.floor(((hi + 180) / 360) * width - 0.5));
        const row = y * width;
        for (let px = px0; px <= px1; px++) grid[row + px] = 255;
      }
    }
  }
  return grid;
}

// ---------------------------------------------------------------------------
// Diagnostics
// ---------------------------------------------------------------------------

const SPOT_CHECKS: Array<[string, number, number, "land" | "water"]> = [
  ["Shanghai", 121.47, 31.23, "land"],
  ["Beijing", 116.4, 39.9, "land"],
  ["Tibet", 88.0, 31.0, "land"],
  ["Sahara", 10.0, 23.0, "land"],
  ["Amazon", -60.0, -5.0, "land"],
  ["Australia", 134.0, -25.0, "land"],
  ["Antarctica", 0.0, -80.0, "land"],
  ["Greenland", -42.0, 72.0, "land"],
  ["Mid-Pacific", -150.0, 0.0, "water"],
  ["Atlantic", -30.0, 20.0, "water"],
  ["Indian Ocean", 80.0, -20.0, "water"],
  ["Arctic Ocean", 0.0, 85.0, "water"],
];

function sampleAt(grid: Uint8Array, lon: number, lat: number): boolean {
  const x = Math.min(WIDTH - 1, Math.max(0, Math.floor(((lon + 180) / 360) * WIDTH)));
  const y = Math.min(HEIGHT - 1, Math.max(0, Math.floor(((90 - lat) / 180) * HEIGHT)));
  return grid[y * WIDTH + x]! > 127;
}

function asciiPreview(grid: Uint8Array, cols = 96, rows = 36): string {
  const lines: string[] = [];
  for (let r = 0; r < rows; r++) {
    let line = "";
    for (let c = 0; c < cols; c++) {
      const lon = -180 + ((c + 0.5) * 360) / cols;
      const lat = 90 - ((r + 0.5) * 180) / rows;
      line += sampleAt(grid, lon, lat) ? "#" : ".";
    }
    lines.push(line);
  }
  return lines.join("\n");
}

// ---------------------------------------------------------------------------

async function main() {
  const geojson = await ensureGeojson();
  const rings = collectRings(geojson);
  console.log(`[gen-landmask] rings: ${rings.length}`);

  const grid = rasterize(rings, WIDTH, HEIGHT);

  let land = 0;
  for (let i = 0; i < grid.length; i++) if (grid[i]! > 127) land++;
  const fraction = land / grid.length;
  console.log(`[gen-landmask] land fraction: ${(fraction * 100).toFixed(2)}% (expected ~29%)`);

  let failed = 0;
  for (const [name, lon, lat, expect] of SPOT_CHECKS) {
    const isLand = sampleAt(grid, lon, lat);
    const ok = (expect === "land") === isLand;
    if (!ok) failed++;
    console.log(`  ${ok ? "ok  " : "FAIL"} ${name.padEnd(14)} lon=${lon} lat=${lat} -> ${isLand ? "land" : "water"} (want ${expect})`);
  }
  console.log(asciiPreview(grid));

  const png = encodeGrayPng(WIDTH, HEIGHT, grid);
  mkdirSync(dirname(OUT_PATH), { recursive: true });
  writeFileSync(OUT_PATH, png);
  console.log(`[gen-landmask] wrote ${OUT_PATH} (${(png.length / 1024).toFixed(1)} KB)`);

  if (failed > 0) {
    console.error(`[gen-landmask] ${failed} spot check(s) failed`);
    process.exitCode = 1;
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
