/**
 * Generate PWA icons without an image dependency.
 *
 * Draws directly into an RGBA buffer and deflates it into a PNG. The mark is a
 * stylised alif with its madda — the first letter of the alphabet these lexica are
 * ordered by — on a madder ground.
 */
import { deflateSync } from "node:zlib";
import { mkdir, writeFile } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const OUT = resolve(dirname(fileURLToPath(import.meta.url)), "../public/icons");

const crcTable = Array.from({ length: 256 }, (_, n) => {
  let c = n;
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  return c >>> 0;
});
const crc32 = (buf) => {
  let c = 0xffffffff;
  for (const b of buf) c = crcTable[(c ^ b) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
};
const chunk = (type, data) => {
  const len = Buffer.alloc(4);
  len.writeUInt32BE(data.length);
  const body = Buffer.concat([Buffer.from(type, "ascii"), data]);
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(body));
  return Buffer.concat([len, body, crc]);
};

function png(size, { inset }) {
  const px = Buffer.alloc(size * size * 4);
  const bg = [0x8c, 0x2f, 0x1d];      // madder
  const fg = [0xfb, 0xf7, 0xef];      // paper
  const r = inset ? size * 0.5 : size * 0.18;  // maskable fills the whole square
  const cx = size / 2;

  const set = (x, y, [rr, gg, bb], a = 255) => {
    const i = (y * size + x) * 4;
    px[i] = rr; px[i + 1] = gg; px[i + 2] = bb; px[i + 3] = a;
  };

  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      // Rounded-square mask (skipped for maskable, which is cropped by the OS).
      const dx = Math.max(r - x, x - (size - r), 0);
      const dy = Math.max(r - y, y - (size - r), 0);
      if (!inset && Math.hypot(dx, dy) > r) { set(x, y, bg, 0); continue; }
      set(x, y, bg);
    }
  }

  const s = inset ? 0.62 : 0.54;          // glyph scale within the tile
  const stroke = Math.round(size * 0.085);
  const top = Math.round(size * (0.5 - s / 2));
  const bottom = Math.round(size * (0.5 + s / 2));

  // Alif: a vertical stroke.
  for (let y = top + Math.round(size * 0.13); y < bottom; y++)
    for (let x = Math.round(cx - stroke / 2); x < Math.round(cx + stroke / 2); x++)
      set(x, y, fg);

  // Madda: the tilde above it, drawn as a shallow sine band.
  const mw = Math.round(size * 0.30);
  const my = top + Math.round(size * 0.05);
  const mt = Math.max(2, Math.round(size * 0.045));
  for (let x = Math.round(cx - mw / 2); x < Math.round(cx + mw / 2); x++) {
    const t = (x - (cx - mw / 2)) / mw;
    const y0 = my + Math.round(Math.sin(t * Math.PI * 2) * size * 0.022);
    for (let y = y0; y < y0 + mt; y++) if (y >= 0 && y < size) set(x, y, fg);
  }

  const raw = Buffer.alloc((size * 4 + 1) * size);
  for (let y = 0; y < size; y++) {
    raw[y * (size * 4 + 1)] = 0;
    px.copy(raw, y * (size * 4 + 1) + 1, y * size * 4, (y + 1) * size * 4);
  }
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(size, 0); ihdr.writeUInt32BE(size, 4);
  ihdr[8] = 8; ihdr[9] = 6; // 8-bit RGBA
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk("IHDR", ihdr),
    chunk("IDAT", deflateSync(raw, { level: 9 })),
    chunk("IEND", Buffer.alloc(0)),
  ]);
}

await mkdir(OUT, { recursive: true });
for (const [name, size, opts] of [
  ["icon-192.png", 192, { inset: false }],
  ["icon-512.png", 512, { inset: false }],
  ["icon-maskable-512.png", 512, { inset: true }],
  // iOS ignores transparency and composites on BLACK, so the rounded corners of the
  // 192 showed as black notches. This one is full-bleed and fully opaque; iOS applies
  // its own mask.
  ["apple-touch-icon.png", 180, { inset: true }],
]) {
  const buf = png(size, opts);
  await writeFile(resolve(OUT, name), buf);
  console.log(`${name}  ${(buf.length / 1024).toFixed(1)} KB`);
}
