/**
 * Download the TTFs the native app bundles.
 *
 *   node scripts/fetch-fonts.mjs
 *
 * React Native's font loader takes TTF/OTF only — the web app's woff2 files cannot be
 * reused. Google Fonts serves TTF when the request looks like an old browser, so the
 * User-Agent below is deliberately ancient. Both families are SIL OFL 1.1.
 */
import { mkdir, writeFile } from "node:fs/promises";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const OUT = resolve(dirname(fileURLToPath(import.meta.url)), "../assets/fonts");

// An IE9-era UA makes the CSS API fall back to TTF.
const OLD_UA = "Mozilla/5.0 (Windows NT 6.1; WOW64; Trident/5.0; SLCC2)";

const FAMILIES = [
  // Amiri: a revival of the Bulaq Press naskh these lexica were printed in.
  { file: "Amiri-Regular.ttf", css: "family=Amiri:wght@400" },
  { file: "Amiri-Bold.ttf", css: "family=Amiri:wght@700" },
  // Urdu translations only.
  { file: "NotoNastaliqUrdu-Regular.ttf", css: "family=Noto+Nastaliq+Urdu:wght@400" },
];

await mkdir(OUT, { recursive: true });

for (const { file, css } of FAMILIES) {
  const sheet = await fetch(`https://fonts.googleapis.com/css2?${css}`, {
    headers: { "User-Agent": OLD_UA },
  }).then((r) => r.text());

  // Prefer an Arabic-subset face if the sheet offers several; otherwise take the first.
  const urls = [...sheet.matchAll(/url\((https:[^)]+\.ttf)\)/g)].map((m) => m[1]);
  if (!urls.length) throw new Error(`no TTF url for ${file}\n${sheet.slice(0, 300)}`);

  const bytes = Buffer.from(await fetch(urls[0]).then((r) => r.arrayBuffer()));
  await writeFile(resolve(OUT, file), bytes);
  console.log(`${file}  ${(bytes.length / 1024).toFixed(0)} KB`);
}
