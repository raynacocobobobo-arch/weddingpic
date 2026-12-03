#!/usr/bin/env node
// 从原图重压主图为 1280px webp（覆盖现有 1600px webp），缩略图不动
import { readFile, stat } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import { join, dirname, extname, basename } from 'node:path';
import { fileURLToPath } from 'node:url';
import sharp from 'sharp';

const ROOT = dirname(fileURLToPath(import.meta.url));
const DATA = join(ROOT, 'data');
const UPLOAD = join(DATA, 'uploads');
const STORE = join(DATA, 'works.json');

async function main() {
  const parsed = JSON.parse(await readFile(STORE, 'utf8'));
  const works = parsed.works;
  const srcs = new Set();
  for (const w of works) {
    if (w.cover && w.cover.startsWith('/uploads/')) srcs.add(w.cover);
    for (const d of (w.details || [])) if (d.src) srcs.add(d.src);
  }

  let done = 0, totalSaved = 0;
  for (const src of srcs) {
    const webpName = basename(src); // xxx.webp
    const stem = basename(webpName, '.webp'); // xxx
    // 找原图
    let orig = null;
    for (const ext of ['.png', '.jpg', '.jpeg']) {
      if (existsSync(join(UPLOAD, stem + ext))) { orig = join(UPLOAD, stem + ext); break; }
    }
    if (!orig) { console.log('跳过(无原图):', webpName); continue; }
    const out = join(UPLOAD, webpName);
    const before = existsSync(out) ? (await stat(out)).size : 0;
    await sharp(orig).resize({ width: 1280, withoutEnlargement: true }).webp({ quality: 78 }).toFile(out);
    const after = (await stat(out)).size;
    totalSaved += before - after;
    done++;
    if (done <= 12 || done % 20 === 0) console.log('✓', webpName, `${(before/1024).toFixed(0)}KB → ${(after/1024).toFixed(0)}KB`);
  }
  console.log('\n重压', done, '张，主图总体积变化:', (totalSaved/1024/1024).toFixed(1), 'MB (负=变大)');
}

main().catch(e => { console.error('FATAL', e); process.exit(1); });
